"""Offline interview proof with the same TradeDesk account, constraints and store."""

import json
import platform
from datetime import datetime, timedelta
from decimal import Decimal
from hashlib import sha256
from math import isclose
from tempfile import TemporaryDirectory
from time import perf_counter

import numpy as np

from tradedesk.book import build, view
from tradedesk.calendar import NY
from tradedesk.market import FIRST_REPORT, demo
from tradedesk.store import Store, encode


def _fixture(price):
    m = demo()
    t = m.dates.index(FIRST_REPORT)
    sym = "NVLE"
    m.stocks = {sym: m.stocks[sym]}
    m.labels = {sym: m.labels[sym]}
    h = m.stocks[sym]
    factor = 100 / h.close[t]
    h.close[: t + 1] *= factor
    h.opening[: t + 1] *= factor
    h.close[t] = 100.0
    h.close[t + 1 :] = np.minimum(102.0, np.arange(1, len(m.dates) - t) * 0.1 + 100)
    h.opening[t + 1 :] = h.close[t:-1]
    h.opening[t + 1] = price
    h.high[:] = np.maximum(h.opening, h.close) * 1.003
    return m, t, sym


def _path(price):
    m, t, sym = _fixture(price)
    with TemporaryDirectory() as root:
        store = Store(root)
        build(store, m, end=FIRST_REPORT)
        decision = view(store, "demo")["days"][0]
        sealed = sha256(encode(decision).encode()).hexdigest()
        (order,) = decision["orders"]
        # Fault injection at the delivery boundary. Both writers use real SQLite.
        try:
            build(store, m, end=m.dates[t + 1])
            cash = view(store, "demo")["days"][-1]["cash"]
            raise ConnectionError("Acknowledgement lost after commit")
        except ConnectionError:
            reopened = Store(root)
            build(reopened, m, end=m.dates[t + 1])
        retried = view(reopened, "demo")["days"][-1]
        fills = retried["fills"]
        build(reopened, m, end=m.dates[t + 20])
        sold = view(reopened, "demo")["days"][-1]
        if (
            retried["cash"] != cash
            or len(fills) != 1
            or len(sold["fills"]) != 1
            or sold["fills"][0]["kind"] != "time"
            or sold["positions"]
        ):
            raise AssertionError("Execution replay did not reconcile")
        late = datetime.combine(m.dates[t + 1] + timedelta(days=1), datetime.min.time(), NY)
        m.mode = "paper"
        build(store, m, now=late, end=FIRST_REPORT)
        prior = view(store, "paper", now=late)
    return order, dict(
        sealed=sealed,
        opening=price,
        cash=cash,
        retried=retried["cash"],
        pnl=sold["nav"] - 10000,
        entryCount=len(fills),
        entry=fills[0]["price"] * 1.001,
        exit=sold["fills"][0]["price"] * 0.999,
        date=retried["date"],
        eventId=f"demo/{retried['date']}/{sym}/buy",
        stale=prior["stale"] and not prior["days"][0]["orders"],
    )


def verify_demo():
    order, a = _path(102.0)
    other, b = _path(100.0)
    if (
        order != other
        or order["qty"] != 9
        or order["limit"] != 103
        or a["sealed"] != b["sealed"]
        or not isclose(a["pnl"], -1.836, abs_tol=1e-8)
        or not isclose(b["pnl"], 16.182, abs_tol=1e-8)
        or not (a["stale"] and b["stale"])
    ):
        raise AssertionError("A sealed input, cash flow or expiry check failed")
    return dict(
        a=a,
        b=b,
        shares=order["qty"],
        limit=order["limit"],
        holding=20,
        staleBlocked=True,
        close=100.0,
        signal=str(FIRST_REPORT),
        symbol=order["symbol"],
    )


def verify_matrix():
    """Compare canonical decision and next-close fields to a separate Decimal model."""
    # (open, close, split, expected shares, expected stop, late, retry count)
    cases = [
        ("100", "100", 1, 9, False, False, 0),
        ("100", "103", 1, 9, False, False, 1),
        ("102", "100", 1, 9, False, False, 2),
        ("102.89", "104", 1, 9, False, False, 0),
        ("102.90", "104", 1, 0, False, False, 0),
        ("103", "101", 1, 0, False, False, 1),
        ("109", "110", 1, 0, False, False, 2),
        ("98", "95", 1, 9, False, False, 0),
        ("100", "95", 1, 9, True, False, 1),
        ("100", "95.10", 1, 9, False, False, 0),
        ("100", "90", 1, 9, True, False, 2),
        ("99", "92", 1, 9, True, False, 0),
        ("50", "50", 2, 18, False, False, 1),
        ("51", "52", 2, 18, False, False, 2),
        ("51.45", "52", 2, 0, False, False, 0),
        ("50", "45", 2, 18, True, False, 1),
        ("25", "24", 4, 36, False, False, 2),
        ("25", "20", 4, 36, True, False, 1),
        ("99", "104", 1, 0, False, True, 0),
        ("50", "55", 2, 0, False, True, 2),
    ]
    start = perf_counter()
    hashes = []
    for opening, closing, split, qty, stop, late, retries in cases:
        m, t, symbol = _fixture(float(opening))
        stock = m.stocks[symbol]
        stock.close[t + 1], stock.split[t + 1] = float(closing), split
        stock.high[t + 1] = max(float(opening), float(closing)) + 1
        if late:
            m.mode = "paper"
        now = datetime(2026, 10, 2, 9, tzinfo=NY)
        with TemporaryDirectory() as root:
            for _ in range(retries + 1):
                build(Store(root), m, now=now, end=m.dates[t + 1])
            first, day = view(Store(root), m.mode, now=now)["days"]
        actual = dict(
            orders=len(first["orders"]),
            fills=len(day["fills"]),
            quantity=sum(p["qty"] for p in day["positions"]),
            cash=format(day["cash"], ".5f"),
            equity=format(day["nav"], ".5f"),
            stop=any(p["exiting"] for p in day["positions"]),
        )
        cash = Decimal("10000") - qty * Decimal(opening) * Decimal("1.001")
        expected = dict(
            orders=int(not late),
            fills=int(qty > 0),
            quantity=qty,
            cash=format(cash, ".5f"),
            equity=format(cash + qty * Decimal(closing), ".5f"),
            stop=stop,
        )
        if encode(actual).encode() != encode(expected).encode():
            raise AssertionError(f"Fixture {len(hashes) + 1} differs: {actual} vs {expected}")
        hashes.append(sha256(encode(actual).encode()).hexdigest())
    return dict(
        passed=len(hashes),
        total=len(cases),
        machine=platform.system() + " " + platform.machine(),
        seconds=round(perf_counter() - start, 3),
        digest=sha256(encode(hashes).encode()).hexdigest(),
    )


if __name__ == "__main__":
    print(json.dumps(verify_demo() | {"matrix": verify_matrix()}, indent=2))
