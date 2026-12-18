"""Optional fixed-universe end-of-day extension for an owner-authorized Massive account.

Each private batch can request one additional trading session. Never silently mix
different underlying universe snapshots, admit new issuers or refresh a partial day.
"""

import http.client
import json
import os
import re
from datetime import datetime, time
from hashlib import sha256
from math import isfinite
from pathlib import Path
from tempfile import NamedTemporaryFile

import numpy as np

from .calendar import NY, latest_close, next_session
from .market import DeskMarket
from .store import encode


def download(day):
    key = os.getenv("TRADEDESK_MASSIVE_KEY", "").strip()
    if not re.fullmatch(r"[A-Za-z0-9_-]+", key):
        raise ValueError("Configure TRADEDESK_MASSIVE_KEY privately before opting in")

    # http.client does not follow redirects. Credentials never enter a URL or receipt.
    def request(path):
        conn = http.client.HTTPSConnection("api.massive.com", timeout=45)
        try:
            conn.request(
                "GET", path, headers={"Authorization": "Bearer " + key, "Accept": "application/json"}
            )
            r = conn.getresponse()
            if r.status != 200:
                raise ValueError(f"End-of-day source unavailable (HTTP {r.status})")
            block = r.read(24_000_001)
            if len(block) > 24_000_000:
                raise ValueError("Unexpectedly large market response")
            return json.loads(block)
        finally:
            conn.close()

    return (
        request(f"/v2/aggs/grouped/locale/us/market/stocks/{day}?adjusted=false&include_otc=false"),
        request(f"/stocks/v1/dividends?ex_dividend_date={day}&limit=5000"),
        request(f"/stocks/v1/splits?execution_date={day}&limit=5000"),
    )


def validate(day, members, prices, dividends, splits):
    for response in (prices, dividends, splits):
        if (
            response.get("status") != "OK"
            or response.get("next_url")
            or not isinstance(response.get("results"), list)
        ):
            raise ValueError("Provider returned incomplete prices or actions")
    if prices.get("adjusted") is not False or prices.get("resultsCount") != len(prices["results"]):
        raise ValueError("Need the full unadjusted daily group")
    bars = {}
    for row in prices["results"]:
        symbol = row["T"].replace(".", "-")
        if symbol not in members:
            continue
        values = [float(row[k]) for k in ("o", "h", "l", "c", "v")]
        op, hi, lo, close, vol = values
        if (
            symbol in bars
            or row.get("otc")
            or datetime.fromtimestamp(row["t"] / 1000, NY).date() != day
            or not all(isfinite(v) and v > 0 for v in values)
            or hi <= lo
            or not lo <= op <= hi
            or not lo <= close <= hi
        ):
            raise ValueError(f"Invalid unadjusted bar for {symbol} on {day}")
        bars[symbol] = dict(opening=op, close=close, high=hi, volume=vol, split=1.0, dividend=0.0)
    if members != bars.keys():
        raise ValueError(f"Incomplete fixed universe on {day}. No partial supplement")
    seen = set()
    for row in dividends["results"]:
        ticker = row["ticker"].replace(".", "-")
        if ticker not in members:
            continue
        amount = float(row["cash_amount"])
        if (
            row["ex_dividend_date"] != str(day)
            or row["currency"] != "USD"
            or row["id"] in seen
            or not isfinite(amount)
            or amount <= 0
        ):
            raise ValueError(f"Unresolved distribution for {ticker}")
        seen.add(row["id"])
        bars[ticker]["dividend"] += amount
    for row in splits["results"]:
        ticker = row["ticker"].replace(".", "-")
        if ticker not in members:
            continue
        old, new = float(row["split_from"]), float(row["split_to"])
        if (
            row["execution_date"] != str(day)
            or bars[ticker]["split"] != 1
            or ticker == "VTI"
            or min(old, new) <= 0
            or not isfinite(old + new)
            or old == new
            or bars[ticker]["dividend"]
        ):
            raise ValueError(f"Unresolved split for {ticker}")
        bars[ticker]["split"] = new / old
    return bars


def _append(h, row, benchmark=False):
    if hasattr(h, "volume"):
        turnover = np.median(h.close[-20:] * h.volume[-20:]) if row else np.nan
        h.high = np.append(h.high, row["high"] if row else np.nan)
        h.volume = np.append(h.volume, row["volume"] if row else np.nan)
    h.turnover = np.append(h.turnover, 0.0 if benchmark else turnover)
    for key, default in (("opening", np.nan), ("close", np.nan), ("split", 1.0), ("dividend", 0.0)):
        setattr(h, key, np.append(getattr(h, key), row[key] if row else default))


def _save(path, payload):
    with NamedTemporaryFile(mode="w", dir=path.parent, encoding="utf8", delete=False) as file:
        file.write(encode(payload))
    temporary = Path(file.name)
    try:
        # Publish atomically without replacing a file a rival worker just sealed.
        os.link(temporary, path)
    except FileExistsError:
        if json.loads(path.read_text()) != payload:
            raise ValueError("Competing supplemental prices differ")
    finally:
        temporary.unlink(missing_ok=True)


def extend(market, root, now, fetch=False):
    """Append verified local cache, then request at most one new day if opted in."""
    root = Path(root)
    if not root.exists() and not fetch:
        return market
    if fetch:
        root.mkdir(parents=True, exist_ok=True)
    base = market.dates[-1]
    members = {sym for sym in market.stocks if market.labels[sym][-1]} | {"VTI"}
    previous = market.fingerprint(len(market.dates) - 1)
    local = now.astimezone(NY)
    day = next_session(base)
    while day <= latest_close(now):
        path = root / f"{day}.json"
        if path.exists():
            payload = json.loads(path.read_text())
            if (
                payload.get("previous") != previous
                or payload.get("day") != str(day)
                or members != payload["bars"].keys()
                or payload.get("digest") != sha256(encode(payload["bars"]).encode()).hexdigest()
            ):
                raise ValueError("Supplemental prices or seed changed. Retain the original source")
        elif fetch and (day < local.date() or local.time() >= time(20, 15)):
            validated = validate(day, members, *download(day))
            payload = dict(
                day=str(day),
                previous=previous,
                bars=validated,
                digest=sha256(encode(validated).encode()).hexdigest(),
            )
            _save(path, payload)
            fetch = False
        else:
            break
        for symbol, h in market.stocks.items():
            _append(h, payload["bars"].get(symbol))
            market.labels[symbol].append(market.labels[symbol][-1])
        _append(market.vti, payload["bars"]["VTI"], True)
        previous = payload["digest"]
        market.dates.append(day)
        day = next_session(day)
    if market.dates[-1] == base:
        return market
    return DeskMarket(
        market.dates,
        market.stocks,
        market.labels,
        market.vti,
        f"Fixed universe from {base} · Massive daily bars",
        market.mode,
    )
