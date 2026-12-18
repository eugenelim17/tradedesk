"""Prepare point-in-time research screens from the private December 2026 snapshot."""

import csv
import hashlib
import json
from bisect import bisect_left
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from pathlib import Path

import duckdb
import numpy as np
from numpy.lib.stride_tricks import sliding_window_view

from .snapshot import SESSIONS

DATA = Path("data/screen-2026-12")
DIGESTS = {
    "vti-earlier.csv": "bd0394972ed2ab210199d53b845121bd114be6a1eecb3de5d9c9b3c024f26f57",
    "azn.json": "595f91670d17ae0b334364c104da2ef9ff831c949ac9f86f4e22c97e92a2a7d6",
    "ovv.json": "82ecf2953c2b75bcb55fc7c42d8b0763b49fe0122ac2227ba7f4057c81d0a720",
    "events.csv": "5801093b9606c67a5beb32a993e78cae053ae0c2ab6e084fc604dc6470cfa4ab",
    "prices.parquet": "d078a56d7b1c36ebe5119023adc65dbce778eabf29304529607d8be417e6b395",
    "membership_intervals.parquet": "c6397dfba383aa5eee97caaf6bed2f4a84d6f94224c1988915651086fbe8dd9a",
    "components_history.csv": "36d167bbd100499a28ebbac5febbfd5571fdfd94b1f9c3adbf5be0c9f2a46bf8",
    "vti-reference.json": "c99f1a7619f6d6fa96f942867370b132599ded483ee223404d0342264277bd3e",
    "vti-payments.csv": "79e59d210dffa53c341b0e6db231cd424349f5ab9a84f53a0ec94855b0d3f220",
}


def verify_files():
    for name, digest in DIGESTS.items():
        with (DATA / name).open("rb") as source:
            if hashlib.file_digest(source, "sha256").hexdigest() != digest:
                raise ValueError(f"Snapshot differs for {name}")


@dataclass(frozen=True, slots=True)
class Signal:
    symbol: str
    issuer: str
    sector: str
    score: float
    strong_volume: bool
    weight_limit: float = .10


@dataclass
class History:
    opening: np.ndarray
    close: np.ndarray
    split: np.ndarray
    dividend: np.ndarray
    turnover: np.ndarray


@dataclass
class Market:
    dates: list[date]
    stocks: dict[str, History]
    signals: dict[str, list[list[Signal]]]
    vti: History
    payments: dict[date, date]
    coverage: Counter
    events: dict = field(default_factory=dict)


def benchmark(db, first_year, last_year):
    start = date(first_year - 2, 11, 1)
    end = date(last_year, 12, 31)
    rows = db.execute("""
        SELECT date::DATE, open, close, dividends FROM prices
        WHERE ticker='VTI' AND date BETWEEN ? AND ?
        ORDER BY date
    """, [start, end]).fetchall()
    dates = [r[0] for r in rows]
    if first_year == 2015 and [d for d in dates if d >= SESSIONS["decade"][0]] != list(SESSIONS["decade"]):
        raise ValueError("Market calendar mismatch")
    spy_dates = db.execute("SELECT date::DATE FROM prices WHERE ticker='SPY' AND date BETWEEN ? AND ? ORDER BY date",
                           [start, end]).fetchall()
    if dates != [r[0] for r in spy_dates] or len(set(dates)) != len(dates):
        raise ValueError("VTI/SPY calendar mismatch")
    op, cl, div = np.array([r[1:] for r in rows]).T
    if not (np.isfinite(op + cl + div) & (op > 0) & (cl > 0) & (div >= 0)).all():
        raise ValueError("Bad VTI bar")
    with (DATA / ("vti-earlier.csv" if first_year == 2010 else "vti-payments.csv")).open() as f:
        payments = {date.fromisoformat(r["ex_date"]): date.fromisoformat(r["pay_date"])
                    for r in csv.DictReader(f)}
    if {d for d, amount in zip(dates, div) if amount and d.year >= first_year} != payments.keys():
        raise ValueError("VTI dividend calendar mismatch")
    raw = json.loads((DATA / "vti-reference.json").read_text())["chart"]["result"][0]
    quote = raw["indicators"]["quote"][0]
    def day(t):
        return datetime.fromtimestamp(t, timezone.utc).date()
    prices = {day(t): (o, c) for t, o, c in zip(raw["timestamp"], quote["open"], quote["close"], strict=True)}
    amounts = {day(e["date"]): e["amount"] for e in raw["events"]["dividends"].values()}
    for d, o, c, cash in rows:
        if d.year < 2015:
            continue
        ref_o, ref_c = prices[d]
        if max(abs(o - ref_o), abs(c - ref_c)) > .011 or abs(cash - amounts.get(d, 0)) > .0011:
            raise ValueError(f"VTI cross-check failed on {d}")
    return dates, History(op, cl, np.ones_like(op), div, np.zeros_like(op)), payments


def identifiers():
    """Allow a rename only through an unambiguous CIK with an active dated record."""
    symbols, by_cik = defaultdict(list), defaultdict(list)
    with (DATA / "components_history.csv").open() as f:
        for r in csv.DictReader(f):
            start = max(r["date_added"].strip("*"), r["created_at"])
            end = r["date_removed"].strip("*") or "9999-12-31"
            item = (date.fromisoformat(start), date.fromisoformat(end), r["cik"], r["sector"])
            symbols[r["symbol"].replace(".", "-")].append(item)
            by_cik[r["cik"]].append(item)
    return symbols, by_cik


def membership(ticker, spans, dates, identifiers_by_name):
    symbols, by_cik = identifiers_by_name
    name = ticker.rsplit("-", 1)[0] if ticker[-6:].isdigit() else ticker
    rows = symbols[name]
    ids = {r[2] for r in rows}
    if len(ids) == 1:
        rows = by_cik[next(iter(ids))]
    mapping = [None] * len(dates)
    member = np.zeros(len(dates), dtype=bool)
    for start, end in spans:
        left, right = bisect_left(dates, start), bisect_left(dates, end)
        member[left:right] = True
        for added, removed, issuer, sector in rows:
            for t in range(max(left, bisect_left(dates, added)), min(right, bisect_left(dates, removed))):
                if mapping[t] is None or mapping[t] == (issuer, sector):
                    mapping[t] = (issuer, sector)
                else:
                    mapping[t] = False
    return member, mapping


def prior(values, size, reduce):
    """A value at t uses exactly [t-size, t)."""
    out = np.full(len(values), np.nan)
    out[size:] = reduce(sliding_window_view(values[:-1], size), axis=1)
    return out


def indicators(close, high, volume, split):
    # Convert to fixed share units going forward. Only splits through t enter each observation.
    units = np.cumprod(split)
    fixed_close, fixed_high = close * units, high * units
    fixed_volume = volume / units
    turnover = prior(close * volume, 20, np.median)
    breakout = fixed_close / prior(fixed_high, 20, np.max) - 1
    decline = 1 - fixed_close / prior(fixed_high, 10, np.max)
    uptrend = fixed_close > prior(fixed_close, 50, np.mean) + 1e-9
    heavy = fixed_volume >= 1.5 * prior(fixed_volume, 20, np.median)
    return turnover, breakout, decline, uptrend, heavy


def feed(db, first_year, dates):
    # Only future split metadata is used to undo the archive's retrospective units.
    # Prices, returns, volume, and dividends stop at the end of the research window.
    result = db.execute("""
        WITH cohort AS (
            SELECT DISTINCT ticker FROM members
            WHERE start <= ? AND ("end" IS NULL OR "end" >= ?)
        ), factors AS (
            SELECT ticker, product(stock_splits) AS later FROM prices
            WHERE date > ? AND stock_splits > 0 GROUP BY ticker
        )
        SELECT p.ticker, p.date::DATE AS day, p.open, p.high, p.low, p.close, p.volume,
               p.dividends, p.stock_splits, p.source='yahoo' AS adjusted,
               coalesce(later, 1.) AS later
        FROM prices p JOIN cohort USING (ticker) LEFT JOIN factors USING(ticker)
        WHERE p.date BETWEEN ? AND ?
        ORDER BY p.ticker, p.date
    """, [dates[-1], date(first_year-1, 12, 1), dates[-1], dates[0], dates[-1]]).fetchnumpy()
    symbols = result.pop("ticker")
    changes = np.flatnonzero(symbols[1:] != symbols[:-1]) + 1
    for start, end in zip([0, *changes], [*changes, len(symbols)], strict=True):
        yield symbols[start], {k: np.asarray(np.ma.filled(v[start:end], np.nan)) for k, v in result.items()}


def history(symbol, rows, dates):
    days = rows["day"].astype("datetime64[D]")
    indices = np.searchsorted(dates, days)
    if not np.array_equal(dates[indices], days) or np.any(np.diff(indices) <= 0):
        raise ValueError("Missing calendar day or duplicate bar")
    n = len(dates)

    def align(field, fill=np.nan):
        a = np.full(n, fill, dtype=float)
        a[indices] = rows[field]
        return a

    split = align("stock_splits", 1.)
    split[split == 0] = 1.
    if not np.all(np.isfinite(split) & (split > 0)):
        raise ValueError("Invalid split")
    op, hi, lo, cl, vol, div = (align(k) for k in ("open", "high", "low", "close", "volume", "dividends"))
    if rows["adjusted"].mean() > .5:
        # Regular Yahoo OHLC, volume and dividends use the latest share count.
        factor = np.cumprod(np.r_[split[1:], rows["later"][0]][::-1])[::-1]
        for p in (op, hi, lo, cl):
            p[:] = np.round(p * factor, 4)
        vol /= factor
        div *= factor
    # HBI's four-for-one stock split is also encoded as three extra shares.
    # K's spinoff is represented by the cash equivalent in the distribution field.
    if symbol == "HBI":
        div[dates == np.datetime64("2015-03-04")] = 0.
    if symbol == "K":
        split[dates == np.datetime64("2023-10-02")] = 1.
    valid = (np.isfinite(op + hi + lo + cl + vol + div) & (lo > 0) & (hi > lo)
             & (lo <= np.minimum(op, cl)) & (hi >= np.maximum(op, cl)) & (vol > 0))
    return op, hi, cl, vol, div, split, valid


def prepare(*, monthly=None, earlier=False):
    verify_files()
    first_year, last_year = (2010, 2014) if earlier else (2015, 2024)
    with duckdb.connect(config={"threads": 4, "memory_limit": "1GB"}) as db:
        db.read_parquet(str(DATA / "prices.parquet")).create_view("prices")
        db.read_parquet(str(DATA / "membership_intervals.parquet")).create_view("members")
        dates, vti, payments = benchmark(db, first_year, last_year)
        spans = defaultdict(list)
        for name, start, end in db.execute("""
            SELECT ticker, start::DATE, coalesce("end"::DATE, DATE '2099-01-01')
            FROM members WHERE start <= ? AND ("end" IS NULL OR "end" >= ?)
        """, [dates[-1], date(first_year-1, 12, 1)]).fetchall():
            spans[name].append((start, end))
        ids = identifiers()
        day_array = np.array(dates, dtype="datetime64[D]")
        keys = monthly.rules if monthly else ("B", "P")
        signals = {kind: [[] for _ in dates] for kind in keys}
        if monthly:
            monthly.set_calendar(dates, vti.close, first_year)
        stocks, coverage = {}, Counter()
        for symbol, rows in feed(db, first_year, dates):
            mem, labels = membership(symbol, spans[symbol], dates, ids)
            op, hi, cl, vol, div, split, valid = history(symbol, rows, day_array)
            turnover, breakout, decline, trend, heavy = indicators(cl, hi, vol, split)
            clean = np.convolve(valid.astype(int), np.ones(60, dtype=int))[:len(dates)] == 60
            mapped = np.array([bool(x) for x in labels])
            cohort = mem & (day_array >= np.datetime64(date(first_year, 1, 1)))
            coverage["member_days"] += int(cohort.sum())
            coverage["names"] += int(cohort.any())
            coverage["missing_or_invalid"] += int((cohort & ~valid).sum())
            coverage["lookback"] += int((cohort & valid & ~clean).sum())
            coverage["unmapped"] += int((cohort & clean & ~mapped).sum())
            eligible = clean & mem & mapped & (cl >= 5.) & (turnover >= 5_000_000)
            coverage["price_or_liquidity"] += int((cohort & clean & mapped & ~eligible).sum())
            coverage["eligible"] += int((cohort & eligible).sum())
            coverage["eligible_names"] += int((cohort & eligible).any())
            if monthly:
                monthly.rank(symbol, labels, eligible, valid, cl, hi, split, signals)
            else:
                for kind, score, triggered in (("B", breakout, breakout > 1e-10),
                                               ("P", decline, trend & (decline >= .03 - 1e-10))):
                    for t in np.flatnonzero(eligible & triggered):
                        issuer, sector = labels[t]
                        signals[kind][t].append(Signal(symbol, issuer, sector, float(score[t]), bool(heavy[t])))
            stocks[symbol] = History(np.where(valid, op, np.nan), np.where(valid, cl, np.nan),
                                     split, div, turnover)
        if stocks.keys() != spans.keys():
            raise ValueError("Entire security histories missing")
        if monthly:
            coverage.update(monthly.coverage)
        for days in signals.values():
            for matches in days:
                matches.sort(key=lambda s: (-s.score, s.symbol))
        # Undo later unit changes for two non-index successor opening prices.
        successor_open = {}
        for code, file, factor in (("ECA", "ovv.json", 5), ("AZN", "azn.json", 2)):
            raw = json.loads((DATA / file).read_text())["chart"]["result"][0]
            for ts, o in zip(raw["timestamp"], raw["indicators"]["quote"][0]["open"], strict=True):
                successor_open[code, datetime.fromtimestamp(ts, timezone.utc).date()] = round(o / factor, 2)
        events = {}
        with (DATA / "events.csv").open() as f:
            for event in csv.DictReader(f):
                when = date.fromisoformat(event["date"])
                if not first_year <= when.year <= last_year:
                    continue
                t = dates.index(when)
                symbol = event["symbol"]
                history_row = stocks[symbol]
                if np.isfinite(history_row.opening[t]) or (t, symbol) in events:
                    raise ValueError(f"Unexpected event conflict for {symbol}")
                if event["reason"] == "halt":
                    # Carry the prior valuation only. The halted session is not tradable.
                    history_row.close[t] = history_row.close[t-1]
                elif (event["successor"], dates[t]) in successor_open:
                    event["successor_open"] = successor_open[event["successor"], dates[t]]
                events[t, symbol] = event
        return Market(dates, stocks, signals, vti, payments, coverage, events)
