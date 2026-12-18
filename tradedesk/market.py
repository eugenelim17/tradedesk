"""Daily diagnostics and month-end signals for guarded low volatility."""

from dataclasses import dataclass, field
from datetime import date
from hashlib import sha256
from math import sqrt

import numpy as np

from replay.swing_data import History, Signal

from .calendar import sessions
from .store import encode

START = date(2025, 7, 1)
FIRST_REPORT = date(2026, 9, 30)
BASELINE = "Defensive-G"
POLICY = ((BASELINE, 20, False),)


@dataclass(frozen=True)
class Listing:
    issuer: str
    name: str
    sector: str
    size: str = ""


@dataclass
class QuoteSeries(History):
    high: np.ndarray
    volume: np.ndarray


@dataclass
class DeskMarket:
    dates: list
    stocks: dict[str, History]
    labels: dict[str, list[Listing | None]]
    vti: History
    source: str
    mode: str = "paper"
    events: dict = field(default_factory=dict)

    def __post_init__(self):
        self.signals = {BASELINE: [[] for _ in self.dates]}
        if self.dates != list(sessions(START, self.dates[-1])):
            raise ValueError("Missing, duplicate or unexpected market session")
        if not (np.isfinite(self.vti.close) & (self.vti.close > 0)).all():
            raise ValueError("Missing market benchmark")

    def fingerprint(self, t, *, legacy=False):
        """Seal all inputs used through the decision, ignoring any subsequent rows."""
        version = "v1" if legacy else "v2"
        digest = sha256(f"Defensive-G/{version}/2025-07-01".encode())
        for sym in sorted(self.stocks.keys() | {"VTI"}):
            if sym != "VTI" and not any(self.labels[sym][: t + 1]):
                continue
            h = self.vti if sym == "VTI" else self.stocks[sym]
            digest.update(sym.encode())
            for values in (h.opening, h.close, h.split, h.dividend, h.turnover):
                digest.update(np.asarray(values[: t + 1], dtype="<f8").tobytes())
            if not legacy and isinstance(h, QuoteSeries):
                for values in (h.high, h.volume):
                    digest.update(np.asarray(values[: t + 1], dtype="<f8").tobytes())
            if sym != "VTI":
                # Only identity, sector and membership affect the selection.
                last = None
                for i, label in enumerate(self.labels[sym][: t + 1]):
                    key = (label.issuer, label.sector) if label else None
                    if last != key:
                        digest.update(encode((i, key)).encode())
                        last = key
        return ("" if legacy else "v2:") + digest.hexdigest()


def number(x):
    return float(x) if np.isfinite(x) else None


def screen(market, t, held=()):
    """Use only observations available by close t. Held names survive index removal."""
    if t < 252:
        raise ValueError("Need 253 market sessions")
    rows = []
    for symbol, h in market.stocks.items():
        label = market.labels[symbol][t]
        current = label is not None
        if not current and symbol not in held:
            continue
        if not current:
            label = next(a for a in reversed(market.labels[symbol][:t]) if a)
        close, volume = number(h.close[t]), number(h.turnover[t])
        change = number(h.close[t] * h.split[t] / h.close[t - 1] - 1)
        reason = ""
        if not current:
            reason = "Outside the current universe"
        elif not close or not np.isfinite(h.opening[t]):
            reason = "Missing or invalid daily bar"
        elif not label.issuer or not label.sector:
            reason = "Unverified issuer or sector"
        elif close < 5:
            reason = "Close below $5"
        elif not volume or volume < 5_000_000:
            reason = "Prior median turnover below $5M"
        history = h.close[t - 252 : t + 1] * np.cumprod(h.split[t - 252 : t + 1])
        sigma = recent = cap = None
        previous_issuer = any(
            old and old.issuer and old.issuer != label.issuer
            for old in market.labels[symbol][t - 252 : t]
        )
        if previous_issuer:
            reason = reason or "Needs 253 sessions for the current issuer"
            change = volume = None
        elif np.isfinite(history).all() and history.min() > 0:
            daily = history[-126:] / history[-127:-1] - 1.0
            sigma = number(daily.std(ddof=1) * sqrt(252))
            recent = number(daily[-63:].std(ddof=1) * sqrt(252))
            if not sigma or not recent:
                reason = reason or "Zero volatility or invalid return"
            else:
                cap = min(0.10, 0.012 / recent)
        else:
            reason = reason or "Needs 253 consecutive valid sessions"
        rows.append(
            dict(
                symbol=symbol,
                name=label.name,
                sector=label.sector,
                issuer=label.issuer,
                size=label.size,
                price=close,
                change=change,
                turnover=volume,
                vol=sigma,
                recent=recent,
                cap=cap,
                eligible=not reason,
                reason=reason,
            )
        )
    rows.sort(key=lambda r: (not r["eligible"], r["vol"] or 99, r["symbol"]))
    for i, row in enumerate(rows, 1):
        row["rank"] = i if row["eligible"] else None
    return rows


def signals(rows):
    return [
        Signal(r["symbol"], r["issuer"], r["sector"], -r["vol"], False, r["cap"])
        for r in rows
        if r["eligible"]
    ]


def demo():
    """Fictional US stocks with a wide range of prices, liquidity and risk."""
    dates = list(sessions(START, date(2026, 12, 16)))
    n = len(dates)
    rng = np.random.default_rng(1558)
    common = rng.standard_normal(n)

    def path(base, risk, liquidity):
        daily = risk / sqrt(252) * (0.36 * common + 0.93 * rng.standard_normal(n))
        close = (base * np.exp(np.cumsum(0.00045 + daily))).round(2)
        opening = (np.r_[base, close[:-1]] * np.exp(0.34 * daily)).round(2)
        high = np.maximum(opening, close) * 1.004
        return QuoteSeries(
            opening,
            close,
            np.ones(n),
            np.zeros(n),
            np.full(n, float(liquidity)),
            high,
            np.floor(liquidity / close),
        )

    firms = [
        ("NVLE", "Northvale Power", "Utilities"),
        ("OVRN", "Overrun Networks", "Technology"),
        ("BRKAQ", "Brook Arc Foods", "Consumer staples"),
        ("NCHP", "Northchip Design", "Technology"),
        ("ALDRQ", "Alder Ridge", "Industrials"),
        ("MVHB", "Maven Harbor", "Financials"),
        ("HLCY", "Halcyon Care", "Health care"),
        ("WLTNQ", "Wilton Goods", "Consumer staples"),
        ("BLFT", "Bluefirth Partners", "Financials"),
        ("SMWK", "Summit Works", "Industrials"),
        ("TRWD", "Trailwood Systems", "Technology"),
        ("GDRV", "Goldriver Labs", "Health care"),
        ("PNVA", "Pinevale Water", "Utilities"),
        ("CYPRQ", "Cypress Media", "Communication"),
        ("ORPK", "Orion Peak", "Energy"),
        ("SLYN", "Solyn Retail", "Consumer discretionary"),
        ("MDLNQ", "Midline Medical", "Health care"),
        ("AVRD", "Averdale Goods", "Consumer staples"),
        ("RFTN", "Rifton Transit", "Industrials"),
        ("CDPR", "Cedarport", "Real estate"),
        ("LMBK", "Lumenbrook", "Utilities"),
        ("HRTQ", "Hearthlight", "Consumer discretionary"),
        ("VNTRQ", "Ventor Systems", "Technology"),
        ("VYEL", "Valley Electric", "Utilities"),
        ("PNCF", "Pinnacle Fields", "Materials"),
        ("SNLK", "Sunlake Bank", "Financials"),
        ("NHVN", "Newhaven Freight", "Industrials"),
        ("ODRK", "Oak Drift", "Real estate"),
        ("PETRQ", "Petra Quartz", "Materials"),
        ("BZRD", "Blizzard Energy", "Energy"),
        ("EMFD", "Emerald Fields", "Consumer staples"),
        ("PKWV", "Peakwave", "Communication"),
        ("MBRW", "Marbleworks", "Materials"),
        ("SBHL", "Sable Health", "Health care"),
        ("QBLD", "Quiet Builders", "Industrials"),
        ("DNLM", "Dunelm Bay", "Real estate"),
    ]
    stocks, labels = {}, {}
    for i, (symbol, name, sector) in enumerate(firms):
        base = 1.5 if i == 35 else rng.uniform(20, 256)
        volume = 1e6 if i == 34 else rng.uniform(6e6, 900e6)
        stocks[symbol] = path(base, 0.094 + 0.0058 * i, volume)
        labels[symbol] = [Listing(str(i), name, sector, "Small" if i % 5 == 1 else "Large")] * n
    # An equally weighted fictional market, independent of strategy selection.
    close = np.mean([310 * h.close / h.opening[0] for h in stocks.values()], axis=0)
    index = History(np.r_[310, close[:-1]], close, np.ones(n), np.zeros(n), np.zeros(n))
    return DeskMarket(dates, stocks, labels, index, "Fictional companies and simulated prices", "demo")
