"""Local inputs for the frozen trading replays."""

import csv
import hashlib
import io
import json
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Literal

SYMBOLS = ("AAPL", "MSFT", "NVDA", "AMZN", "GOOGL")
DECISION_DATE = date(2025, 6, 30)
EXECUTION_DATE = date(2025, 7, 1)


def _annual_sessions() -> tuple[date, ...]:
    """Trading dates, including 21 sessions for the first possible signal."""
    first, last = date(2024, 12, 2), date(2025, 12, 31)
    closed = {
        date(2024, 12, 25), date(2025, 1, 1),
        date(2025, 1, 9),  # National day of mourning
        date(2025, 1, 20), date(2025, 2, 17), date(2025, 4, 18),
        date(2025, 5, 26), date(2025, 6, 19), date(2025, 7, 4),
        date(2025, 9, 1), date(2025, 11, 27), date(2025, 12, 25),
    }
    days = (first + timedelta(days=i) for i in range((last - first).days + 1))
    return tuple(d for d in days if d.weekday() < 5 and d not in closed)


def _decade_sessions() -> tuple[date, ...]:
    """US exchange dates including partial days and 21 pre-2015 warm-up bars."""
    # Full weekday closures, MMDD. December 5, 2018 was a national day of mourning.
    holidays = {
        2014: "1225",
        2015: "0101 0119 0216 0403 0525 0703 0907 1126 1225",
        2016: "0101 0118 0215 0325 0530 0704 0905 1124 1226",
        2017: "0102 0116 0220 0414 0529 0704 0904 1123 1225",
        2018: "0101 0115 0219 0330 0528 0704 0903 1122 1205 1225",
        2019: "0101 0121 0218 0419 0527 0704 0902 1128 1225",
        2020: "0101 0120 0217 0410 0525 0703 0907 1126 1225",
        2021: "0101 0118 0215 0402 0531 0705 0906 1125 1224",
        2022: "0117 0221 0415 0530 0620 0704 0905 1124 1226",
        2023: "0102 0116 0220 0407 0529 0619 0704 0904 1123 1225",
        2024: "0101 0115 0219 0329 0527 0619 0704 0902 1128 1225",
    }
    closed = {date(year, int(mmdd[:2]), int(mmdd[2:]))
              for year, closures in holidays.items() for mmdd in closures.split()}
    start, end = date(2014, 12, 2), date(2024, 12, 31)
    days = (start + timedelta(days=i) for i in range((end - start).days + 1))
    return tuple(d for d in days if d.weekday() < 5 and d not in closed)


SESSIONS = {
    "decade": _decade_sessions(),
    "annual": _annual_sessions(),
    "decision": (
        date(2025, 5, 30),
        *(date(2025, 6, day) for day in (
            2, 3, 4, 5, 6, 9, 10, 11, 12, 13, 16, 17, 18, 20, 23, 24, 25, 26, 27
        )),
        DECISION_DATE,
    ),
    "execution": (EXECUTION_DATE,),
}
HEADER = ("symbol", "date", "open", "high", "low", "close", "volume")
Phase = Literal["decision", "execution", "annual", "decade"]


@dataclass(frozen=True)
class Bar:
    symbol: str
    date: date
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: int


@dataclass(frozen=True)
class Snapshot:
    provenance: dict[str, str] | None
    bars: dict[str, tuple[Bar, ...]]
    errors: dict[str, str]


def _provenance(directory: Path, phase: Phase) -> dict[str, str]:
    try:
        manifest = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise ValueError("Cannot read manifest.json") from None
    record = manifest.get(phase) if isinstance(manifest, dict) else None
    if not isinstance(record, dict):
        raise ValueError(f"Missing or invalid {phase} manifest record")

    for key in ("source", "export_id", "retrieved_on", "sha256"):
        if not isinstance(record.get(key), str) or not record[key].strip():
            raise ValueError(f"Invalid {key}")
    try:
        retrieved = date.fromisoformat(record["retrieved_on"])
    except ValueError:
        raise ValueError("Invalid retrieved_on") from None
    if retrieved.isoformat() != record["retrieved_on"]:
        raise ValueError("Invalid retrieved_on")

    conventions = {
        "session": "regular America/New_York",
        "currency": "USD",
        "adjustment": "split-only",
    }
    for key, required in conventions.items():
        if record.get(key) != required:
            raise ValueError(f"Invalid {key}")
    return record


def _parse_bar(row: list[str]) -> Bar:
    if len(row) != len(HEADER):
        raise ValueError("Wrong number of columns")
    symbol, day, *values, volume = row
    try:
        session = date.fromisoformat(day)
    except ValueError:
        raise ValueError("Invalid date") from None
    if session.isoformat() != day:
        raise ValueError("Invalid date")

    prices = []
    for field, raw in zip(HEADER[2:6], values, strict=True):
        # Decimal accepts Python digit separators, even in malformed CSV values.
        if "_" in raw:
            raise ValueError(f"Invalid {field} on {day}")
        try:
            price = Decimal(raw)
        except InvalidOperation:
            raise ValueError(f"Invalid {field} on {day}") from None
        if not price.is_finite() or price <= 0:
            raise ValueError(f"Invalid {field} on {day}")
        prices.append(price)
    opening, high, low, close = prices
    if not low <= opening <= high:
        raise ValueError(f"open outside low/high on {day}")
    if not low <= close <= high:
        raise ValueError(f"close outside low/high on {day}")
    if not volume.isascii() or not volume.isdecimal():
        raise ValueError(f"Invalid volume on {day}")
    return Bar(symbol, session, opening, high, low, close, int(volume))


def _history(rows: list[list[str]], sessions: tuple[date, ...]) -> tuple[Bar, ...]:
    expected = set(sessions)
    by_date = {}
    for row in rows:
        bar = _parse_bar(row)
        if bar.date not in expected:
            raise ValueError(f"Unexpected {bar.date}")
        if bar.date in by_date:
            raise ValueError(f"Duplicate {bar.date}")
        by_date[bar.date] = bar
    for day in sessions:
        if day not in by_date:
            raise ValueError(f"Missing {day}")
    return tuple(by_date[day] for day in sessions)


def _read_csv(path: Path, digest: str) -> dict[str, list[list[str]]]:
    try:
        data = path.read_bytes()
    except OSError:
        raise ValueError(f"Cannot read {path.name}") from None
    if hashlib.sha256(data).hexdigest() != digest:
        raise ValueError(f"{path.name} sha256 mismatch")

    grouped = {symbol: [] for symbol in SYMBOLS}
    try:
        rows = csv.reader(io.StringIO(data.decode("utf-8"), newline=""), strict=True)
        if next(rows, None) != list(HEADER):
            raise ValueError(f"Invalid {path.name} header")
        for row in rows:
            if not row or row[0] not in grouped:
                raise ValueError(f"Unknown or missing symbol on line {rows.line_num}")
            grouped[row[0]].append(row)
    except (UnicodeDecodeError, csv.Error):
        raise ValueError(f"Cannot parse {path.name}") from None
    return grouped


def load_phase(directory: Path, phase: Phase) -> Snapshot:
    """Read one local phase. A symbol has either a complete history or an error."""
    if phase not in SESSIONS:
        raise ValueError("Expected decision, execution, annual or decade")
    directory = Path(directory)
    provenance = None
    try:
        provenance = _provenance(directory, phase)
        grouped = _read_csv(directory / f"{phase}.csv", provenance["sha256"])
    except ValueError as exc:
        return Snapshot(provenance, {}, dict.fromkeys(SYMBOLS, str(exc)))

    bars = {}
    errors = {}
    for symbol in SYMBOLS:
        try:
            bars[symbol] = _history(grouped[symbol], SESSIONS[phase])
        except ValueError as exc:
            errors[symbol] = str(exc)
    return Snapshot(provenance, bars, errors)
