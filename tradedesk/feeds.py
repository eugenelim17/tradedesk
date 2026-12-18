"""Private local input adapters. Network access is opt-in and restricted to public files."""

import csv
import hashlib
import json
import re
import shutil
from collections import defaultdict
from dataclasses import replace
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.request import Request, urlopen

import duckdb
import numpy as np

from replay.swing_data import feed, history, membership, prior

from .market import START, DeskMarket, Listing, QuoteSeries, number
from .store import encode

RELEASE = "https://api.github.com/repos/Johnbrick123/sp500-data/releases/tags/data"
FILES = "https://github.com/Johnbrick123/sp500-data/releases/download/data/"
NAMES = (
    "https://raw.githubusercontent.com/lawcal/sp500-components-history/main/data/components_history.csv"
)
CAPS = {
    "prices.parquet": 800_000_000,
    "membership_intervals.parquet": 5_000_000,
    "verification_report.txt": 200_000,
}
LABEL_FILE = "components_history.csv"


def digest(path):
    with path.open("rb") as f:
        return "sha256:" + hashlib.file_digest(f, "sha256").hexdigest()


def manifest(release):
    out = {}
    for asset in release["assets"]:
        name = asset["name"]
        if name in CAPS:
            if (
                not re.fullmatch("sha256:[0-9a-f]{64}", asset.get("digest") or "")
                or not 0 < asset["size"] <= CAPS[name]
                or asset.get("browser_download_url") != FILES + name
                or name in out
            ):
                raise ValueError(f"Unverified download metadata for {name}")
            out[name] = {k: asset[k] for k in ("digest", "size", "updated_at")}
    if out.keys() != CAPS.keys():
        raise ValueError("Incomplete market release")
    return out


def _download(url, cap, file):
    with urlopen(
        Request(url, headers={"User-Agent": "TradeDesk-paper-research"}), timeout=60
    ) as response:
        while block := response.read(1024**2):
            cap -= len(block)
            if cap < 0:
                raise ValueError("Market release exceeded its size limit")
            file.write(block)


def seal(root, receipt):
    names = root / LABEL_FILE
    receipt = receipt | {LABEL_FILE: dict(digest=digest(names), size=names.stat().st_size)}
    _check(root, receipt)
    (root / "receipt.json").write_text(encode(receipt))


def _check(root, receipt):
    if receipt.keys() != CAPS.keys() | {LABEL_FILE}:
        raise ValueError("Market receipt incomplete")
    for name, entry in receipt.items():
        path = root / name
        if path.stat().st_size != entry["size"] or digest(path) != entry["digest"]:
            raise ValueError(f"Corrupt or incomplete market file {name}")
    report = (root / "verification_report.txt").read_text()
    if not re.search(r"PASS\s+\d+\s+FAIL\s+0\s", report):
        raise ValueError("Publisher verification failed")
    origin = receipt["prices.parquet"].get("publisher")
    if origin:
        expected = {name: receipt[name] for name in CAPS}
        expected["prices.parquet"] = origin
        if (root / "publisher.json").read_text() != encode(expected):
            raise ValueError("Corrupt original archive receipt")
        if (
            re.fullmatch("[0-9a-f]{64}", root.name)
            and root.name != hashlib.sha256(encode(expected).encode()).hexdigest()
        ):
            raise ValueError("Unexpected original release")


def _compact(root, receipt):
    """Make a small local subset only after the complete download passed verification."""
    cached = root / "paper"
    cached.mkdir()
    name = "prices.parquet"
    price_file = cached / name
    with duckdb.connect(config={"threads": 2, "memory_limit": "1GB"}) as db:
        db.read_parquet(str(root / name)).create_view("bars")
        db.sql(f"""SELECT date,ticker,open,high,low,close,volume,dividends,stock_splits,source
                   FROM bars WHERE date >= DATE '{START}' ORDER BY ticker,date""").to_parquet(
            str(price_file), compression="zstd"
        )
    for other in (CAPS.keys() | {LABEL_FILE}) - {name}:
        shutil.copyfile(root / other, cached / other)
    (cached / "publisher.json").write_text(encode(receipt))
    local = dict(
        digest=digest(price_file),
        size=price_file.stat().st_size,
        updated_at=receipt[name]["updated_at"],
        publisher=receipt[name],
    )
    seal(cached, receipt | {name: local})
    return cached


def refresh(root):
    """Stage by content hash. An interrupted refresh cannot replace the current book."""
    import io

    buffer = io.BytesIO()
    _download(RELEASE, 4_000_000, buffer)
    receipt = manifest(json.loads(buffer.getvalue()))
    seed = Path(root) / "incoming"
    if (seed / "receipt.json").is_file():
        existing = json.loads((seed / "receipt.json").read_text())
        if all(existing.get(k) == v for k, v in receipt.items()):
            return seed  # archive() still verifies the digests before use.
    base = Path(root) / "snapshots"
    base.mkdir(parents=True, exist_ok=True)
    target = base / hashlib.sha256(encode(receipt).encode()).hexdigest()
    if not target.exists():
        with TemporaryDirectory(dir=base) as tmp:
            stage = Path(tmp)
            for name, r in receipt.items():
                with (stage / name).open("xb") as f:
                    _download(FILES + name, r["size"], f)
            with (stage / LABEL_FILE).open("xb") as f:
                _download(NAMES, 3_000_000, f)
            seal(stage, receipt)
            original = archive(stage)
            subset = _compact(stage, receipt)
            small = archive(subset)
            last = len(original.dates) - 1
            if original.dates != small.dates or original.fingerprint(last) != small.fingerprint(last):
                raise ValueError("The compact archive changed the paper inputs")
            try:
                subset.rename(target)
            except OSError:
                if not target.is_dir():
                    raise
                # Another worker published the same content-addressed release.
                archive(target)
    return target


def _companies(path):
    symbols, issuers, names = defaultdict(list), defaultdict(list), {}
    with path.open() as f:
        for r in csv.DictReader(f):
            start = max(r["date_added"].strip("*"), r["created_at"])
            end = r["date_removed"].strip("*") or "9999-12-31"
            item = (date.fromisoformat(start), date.fromisoformat(end), r["cik"], r["sector"])
            code = r["symbol"].replace(".", "-")
            symbols[code].append(item)
            issuers[r["cik"]].append(item)
            names[code, r["cik"]] = r["name"]
    return (symbols, issuers), names


def _stock(sym, rows, timeline):
    op, hi, cl, vol, div, split, valid = history(sym, rows, timeline)
    valid &= div >= 0
    close = np.where(valid, cl, np.nan)
    return QuoteSeries(
        np.where(valid, op, np.nan),
        close,
        split,
        div,
        prior(close * vol, 20, np.median),
        np.where(valid, hi, np.nan),
        vol,
    )


def _benchmark(db):
    bars = db.execute(
        """SELECT date::DATE, open, high, low, close, volume, dividends, stock_splits
           FROM prices WHERE ticker='VTI' AND date >= ? ORDER BY date""",
        [START],
    ).fetchall()
    dates = [r[0] for r in bars]
    spy = db.execute(
        "SELECT date::DATE FROM prices WHERE ticker='SPY' AND date >= ? ORDER BY date",
        [START],
    ).fetchall()
    if not dates or dates != [r[0] for r in spy] or len(dates) != len(set(dates)):
        raise ValueError("Market benchmark calendars disagree")
    data = np.array([r[1:] for r in bars], dtype=float)
    op, hi, lo, cl, vol, div, split = data.T
    valid = (
        (lo > 0)
        & (hi > lo)
        & (lo <= np.minimum(op, cl))
        & (hi >= np.maximum(op, cl))
        & (vol > 0)
        & (div >= 0)
        & (split == 0)
    )
    if not np.isfinite(data).all() or not valid.all():
        raise ValueError("Unverified benchmark bar or action")
    return dates, QuoteSeries(op, cl, np.ones_like(op), div, np.zeros_like(op), hi, vol)


def keep_first_volumes(store, market):
    """Keep the volume actually available for each seal, including future turnover.

    Only a *later* verified public release may disagree on positive share volume.
    The book still rechecks every original fingerprint, including OHLC inputs,
    membership, actions, raw volume and resulting turnover, before committing.
    """
    end = market.dates[-1]
    raw = market.fingerprint(len(market.dates) - 1)
    series = market.stocks | {"VTI": market.vti}
    volumes = {symbol: h.volume for symbol, h in series.items() if isinstance(h, QuoteSeries)}
    original = {}
    n = 0
    with store.transaction() as db:
        db.execute("""CREATE TABLE IF NOT EXISTS public_inputs(
                   through TEXT PRIMARY KEY, raw TEXT NOT NULL, volumes TEXT NOT NULL)""")
        for day, digest, block in db.execute("SELECT * FROM public_inputs ORDER BY through"):
            cutoff = date.fromisoformat(day)
            if cutoff > end:
                raise ValueError("The supplied snapshot is older than the sealed book")
            if cutoff == end and raw != digest:
                raise ValueError(f"Public observations changed without a new session on {day}")
            stop = market.dates.index(cutoff) + 1
            for sym, values in json.loads(block).items():
                if sym not in volumes:
                    continue
                observed = volumes[sym][n:stop]
                saved = np.asarray(values, dtype=float)
                if saved.shape != observed.shape:
                    raise ValueError("Public volume history is incomplete")
                changed = (
                    (saved != observed)
                    & np.isfinite(saved)
                    & np.isfinite(observed)
                    & (saved > 0)
                    & (observed > 0)
                )
                if changed.any():
                    if sym not in original:
                        original[sym] = volumes[sym].copy()
                    original[sym][n:stop][changed] = saved[changed]
            n = stop
        if n < len(market.dates):
            block = {
                sym: [number(x) for x in values[n : len(market.dates)]]
                for sym, values in volumes.items()
            }
            db.execute("INSERT INTO public_inputs VALUES(?,?,?)", (str(end), raw, encode(block)))
    if not original:
        return market
    for sym, volume in original.items():
        h = series[sym]
        turnover = h.turnover if sym == "VTI" else prior(h.close * volume, 20, np.median)
        series[sym] = replace(h, volume=volume, turnover=turnover)
    return replace(
        market,
        vti=series.pop("VTI"),
        stocks=series,
        source=market.source + f" · Original volume retained for {len(original)} symbols",
    )


def archive(root):
    """Read the rolling US large-cap archive, using dated membership and identities."""
    root = Path(root)
    receipt = json.loads((root / "receipt.json").read_text())
    _check(root, receipt)
    ids, names = _companies(root / LABEL_FILE)
    with duckdb.connect(config={"threads": 3, "memory_limit": "1GB"}) as db:
        db.read_parquet(str(root / "prices.parquet")).create_view("prices")
        db.read_parquet(str(root / "membership_intervals.parquet")).create_view("members")
        dates, vti = _benchmark(db)
        spans = defaultdict(list)
        for sym, start, end in db.execute(
            """
            SELECT ticker, start::DATE, coalesce("end"::DATE, DATE '2099-01-01')
            FROM members WHERE start <= ? AND ("end" IS NULL OR "end" >= '2025-12-01')
        """,
            [dates[-1]],
        ).fetchall():
            spans[sym].append((start, end))
        labels, stocks = {}, {}
        timeline = np.array(dates, dtype="datetime64[D]")
        for sym, rows in feed(db, 2026, dates):
            current, info = membership(sym, spans[sym], dates, ids)
            stocks[sym] = _stock(sym, rows, timeline)
            labels[sym] = []
            for active, mapping in zip(current, info):
                issuer, sector = mapping or ("", "")
                name = names.get((sym, issuer), sym)
                labels[sym].append(
                    Listing(issuer, name, sector.replace("_", " ").title()) if active else None
                )
        if stocks.keys() != spans.keys() or not 475 <= sum(bool(a[-1]) for a in labels.values()) <= 550:
            raise ValueError("Incomplete membership or missing stock history")
    source = "S&P 500 members · public archive " + receipt["prices.parquet"]["updated_at"][:10]
    return DeskMarket(dates, stocks, labels, vti, source)


def csv_market(path):
    """Optional as-traded OHLCV universe. Accept only common stock plus VTI."""
    grouped = defaultdict(dict)
    labels = {}
    with Path(path).open(encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            day, sym = date.fromisoformat(row["date"]), row["symbol"].upper()
            if day < START or (sym != "VTI" and row["type"] != "common"):
                continue
            if not re.fullmatch(r"[A-Z][A-Z0-9.-]{0,14}", sym):
                raise ValueError("Invalid exchange ticker")
            if day in grouped[sym]:
                raise ValueError(f"Duplicate bar for {sym} on {day}")
            label = Listing(row["issuer"].strip(), row["name"], row["sector"].strip(), row["size"])
            if labels.setdefault(sym, label) != label:
                raise ValueError(f"Conflicting company metadata for {sym}")
            nums = [
                float(row[k]) for k in ("open", "high", "low", "close", "volume", "split", "dividend")
            ]
            if not np.isfinite(nums).all() or min(nums[:6]) <= 0 or nums[-1] < 0:
                raise ValueError("Bad daily observation")
            grouped[sym][day] = nums
    dates = sorted(grouped.get("VTI", {}))
    if not dates or len(grouped) < 2:
        raise ValueError("Need VTI and common stock prices")
    timeline = np.array(dates, dtype="datetime64[D]")
    stocks = {}
    for sym, data in grouped.items():
        days = sorted(data)
        if days[-1] > dates[-1] or days[0] < dates[0]:
            raise ValueError("Missing VTI session")
        rows = dict(
            zip(
                ("open", "high", "low", "close", "volume", "stock_splits", "dividends"),
                np.array([data[d] for d in days]).T,
                strict=True,
            )
        )
        rows.update(day=np.array(days, dtype="datetime64[D]"), adjusted=np.zeros(len(days)))
        stocks[sym] = _stock(sym, rows, timeline)
    vti = stocks.pop("VTI")
    dated = {}
    for sym in stocks:
        first = min(grouped[sym])
        dated[sym] = [labels[sym] if d >= first else None for d in dates]
    return DeskMarket(dates, stocks, dated, vti, "Local common stock file · as-traded bars")
