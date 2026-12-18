"""Independent, read-only reconciliation. The trading engine is never called."""

import json
import sqlite3
from contextlib import closing
from decimal import Decimal
from hashlib import sha256

from .calendar import next_session
from .market import FIRST_REPORT
from .results import summarize
from .store import encode

ZERO = Decimal("0")
SEED = Decimal("10000")
EPSILON = Decimal("0.000001")


def _d(value):
    out = Decimal(str(value))
    if not out.is_finite():
        raise ValueError("Non-finite value in the ledger")
    return out


def _assert(ok, field, day):
    if not ok:
        raise ValueError(f"Unreconciled {field} on {day}")


def _equal(actual, expected, field, day):
    _assert(abs(_d(actual) - _d(expected)) <= EPSILON, field, day)


def _reconcile(rows):
    cash = peak = nav = SEED
    incoming = income = total_cost = ZERO
    holdings, pending = {}, {}
    expected = FIRST_REPORT
    fills = orders = 0
    digest = sha256()
    final = None
    for day, raw, state, watch in rows:
        _assert(day == str(expected), "session calendar", day)
        expected = next_session(expected)
        _assert(watch is not None, "setup coverage", day)
        d, saved = json.loads(raw), json.loads(state)
        _assert(d["date"] == day and d["next"] == str(expected), "decision date", day)
        account = saved["account"]
        cash += incoming
        cost = incoming = ZERO
        splits = d["splits"]
        for sym in holdings:
            holdings[sym] *= _d(splits.get(sym, 1))
        cancellations = set(d["cancelled"])
        _assert(
            len(cancellations) == len(d["cancelled"]) and cancellations <= pending.keys(),
            "cancellation",
            day,
        )
        for sym in cancellations:
            del pending[sym]
        for f in d["fills"]:
            sym = f["symbol"]
            qty, price, friction = map(_d, (f["qty"], f["price"], f["cost"]))
            _assert(qty > 0 and price > 0 and friction >= 0, "fill terms", day)
            _assert(final and f["decision"] == final["date"], "fill decision", day)
            fills += 1
            cost += friction
            if f["kind"] != "acquisition":
                _equal(friction, qty * price * Decimal("0.001"), "fill cost", day)
            if f["kind"] == "buy":
                order = pending.pop(sym, None)
                _assert(order and sym not in holdings, "fill without a unique reservation", day)
                split = _d(splits.get(sym, 1))
                _equal(qty, int(_d(order["qty"]) * split + Decimal("1e-9")), "fill quantity", day)
                _equal(f["limit"], _d(order["limit"]) / split, "fill limit", day)
                debit = qty * price + friction
                _assert(debit <= qty * _d(f["limit"]) + EPSILON, "fill over limit", day)
                cash -= debit
                holdings[sym] = qty
            else:
                _assert(f["kind"] in {"stop", "time", "pause", "acquisition"}, "fill type", day)
                _assert(holdings.get(sym, ZERO) + EPSILON >= qty, "fill exceeding holdings", day)
                holdings[sym] -= qty
                if holdings[sym] <= EPSILON:
                    del holdings[sym]
                incoming += qty * price - friction
        _assert(not pending, "unresolved order", day)
        total_cost += cost
        income += _d(d["earned"])
        held = ZERO
        _assert(
            len(d["positions"]) == len(holdings) and holdings.keys() == account["positions"].keys(),
            "holdings",
            day,
        )
        for p in d["positions"]:
            sym = p["symbol"]
            _assert(sym in holdings, "unknown holding", day)
            _equal(p["qty"], holdings[sym], "shares", day)
            _equal(account["positions"][sym]["quantity"], holdings[sym], "stored shares", day)
            value = holdings[sym] * _d(p["price"])
            _equal(p["value"], value, "position value", day)
            held += value
        for key, value in (
            ("cash", cash),
            ("income", income),
            ("unsettled", incoming),
            ("held", held),
            ("costs", cost),
        ):
            _equal(d[key], value, key, day)
        balance = cash + held + incoming + income
        _equal(d["change"], balance - nav, "daily change", day)
        nav = balance
        peak = max(nav, peak)
        _equal(d["nav"], nav, "NAV", day)
        _equal(saved["peak"], peak, "high water mark", day)
        _equal(d["drawdown"], 1 - nav / peak, "drawdown", day)
        for key, value in (("cash", cash), ("nav", nav), ("income", income), ("proceeds", incoming)):
            _equal(account[key], value, "stored " + key, day)
        pending = {o["symbol"]: o for o in d["orders"]}
        _assert(len(pending) == len(d["orders"]) == len(saved["orders"]), "order count", day)
        if pending:
            _assert(
                d["timely"]
                and d["trend"]
                and d["review"] == day
                and not d["paused"]
                and not d["missing"],
                "order gate",
                day,
            )
            _assert(len(pending) <= 5 and len(pending) + len(holdings) <= 10, "order count limits", day)
            reserved = sum(_d(o["qty"]) * _d(o["limit"]) for o in pending.values())
            _assert(
                reserved <= cash + EPSILON and reserved + held <= nav * Decimal(".6") + EPSILON,
                "order budget",
                day,
            )
        for o in saved["orders"]:
            order = pending.get(o["signal"]["symbol"])
            _assert(
                order and order["qty"] == o["quantity"] and order["limit"] == o["limit"],
                "order reservation",
                day,
            )
        orders += len(pending)
        digest.update(encode([day, raw, state, watch]).encode())
        final = d
    if final is None:
        raise ValueError("No paper book to audit")
    return final, dict(
        orders=orders, fills=fills, fees=float(total_cost), nav=final["nav"], digest=digest.hexdigest()
    )


def _research(db, root):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='trials'").fetchone():
        return 0
    count = 0
    for row in db.execute("SELECT token,idea,day,spec,fingerprint,result FROM trials"):
        day = row["day"]
        code = row["token"]
        _assert(len(code) == 32 and all(c in "0123456789abcdef" for c in code), "trial ID", day)
        _assert(sha256(row["spec"].encode()).hexdigest() == row["fingerprint"], "registration", day)
        result = json.loads(row["result"] or "null")
        if not result:
            continue
        folder = root / "trials" / code
        _assert((folder / "protocol.json").read_text() == row["spec"], "protocol", day)
        raw = (folder / "results.json").read_bytes()
        _assert(sha256(raw).hexdigest() == result["digest"], "trial artifact", day)
        record = summarize(json.loads(raw), row["idea"])
        _assert(
            all(result.get(k) == v for k, v in record.items() if k != "gaps" or k in result),
            "trial summary",
            day,
        )
        count += 1
    return count


def audit(cfg):
    path = cfg.root / "lab.sqlite3"
    if not path.is_file():
        raise ValueError("No local book to audit")
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN")
        if db.execute("PRAGMA quick_check").fetchone()[0] != "ok":
            raise ValueError("SQLite integrity check failed")
        rows = db.execute(
            """SELECT b.day,b.payload,b.state,w.payload FROM days b
                      LEFT JOIN watches w USING(mode,day) WHERE mode=? ORDER BY b.day""",
            (cfg.mode,),
        )
        final, metrics = _reconcile(rows)
        sessions = db.execute("SELECT count(*) FROM days WHERE mode=?", (cfg.mode,)).fetchone()[0]
        trials = _research(db, cfg.root) if cfg.mode == "paper" else 0
        report = json.loads((cfg.output / "summary.json").read_text())
        latest = report["latest"]
        _assert(
            report["mode"] == cfg.mode
            and all(latest.get(k) == v for k, v in final.items() if k not in ("orders", "ranks")),
            "published report",
            final["date"],
        )
        if report["stale"] or report.get("hold") or final["missing"]:
            _assert(
                not latest["orders"]
                and not any(r["action"] in {"Buy", "Sell", "Hold"} for r in latest["ranks"]),
                "expired report",
                final["date"],
            )
        else:
            _assert(latest["orders"] == final["orders"], "report orders", final["date"])
    return dict(
        mode=cfg.mode, through=final["date"], sessions=sessions, trialArtifacts=trials, **metrics
    )
