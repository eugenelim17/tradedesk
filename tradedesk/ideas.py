"""Finite, interpretable hypotheses. Ranks can be computed with data through t only."""

import re
from dataclasses import dataclass
from math import sqrt

import numpy as np

from replay.swing_data import Signal
from replay.swing_monthly import Monthly

FACTORS = {
    "quiet": ("Low volatility", "Favor the lowest 126-session volatility."),
    "downside": (
        "Downside risk",
        "Rank by the smallest root mean squared negative return over 126 sessions. Large gains do not count as losses.",
    ),
    "recovery": (
        "Shallow pullbacks",
        "Favor the smallest root mean square decline from a running six-month price peak. Persistent losses carry more weight.",
    ),
    "shelter": (
        "Down-market resilience",
        "Favor higher average returns on days the market fell over six months. This tests defensive behavior during broad declines.",
    ),
    "beta": (
        "Market sensitivity",
        "Prefer the smallest absolute six-month sensitivity to daily market returns. This may reduce exposure to market swings.",
    ),
    "smooth": (
        "Trend consistency",
        "Favor the largest fraction of positive 21-session blocks over one year. An isolated price jump can only win one block.",
    ),
    "tail": (
        "Loss tails",
        "Minimize the average loss on the seven worst days of the last six months to test resilience to sudden declines.",
    ),
    "residual": (
        "Independent momentum",
        "Rank six-month average returns after accounting for daily market exposure, divided by residual risk.",
    ),
    "efficient": (
        "Trend efficiency",
        "Rank six-month log gains per unit of absolute daily movement. A steady advance scores above a volatile path with similar gains.",
    ),
}


@dataclass(frozen=True)
class Proposal:
    key: str
    name: str
    hypothesis: str
    factor: str
    distinct: bool

    def __post_init__(self):
        if self.factor not in FACTORS or not re.fullmatch(r"[A-Za-z][a-zA-Z0-9-]{1,44}", self.key):
            raise ValueError("Unknown research rule")
        if self.factor == "quiet" and not self.distinct:
            raise ValueError("Repetition of the baseline")


def _catalog():
    for factor, (title, why) in FACTORS.items():
        for distinct in (False, True):
            if factor == "quiet" and not distinct:
                continue
            name = title + (" · sector limit" if distinct else "")
            key = "Lab-" + factor + ("-sector" if distinct else "")
            explanation = why
            if distinct:
                explanation += " Take at most one new candidate per sector to limit clustering."
            yield Proposal(key, name, explanation, factor, distinct)


IDEAS = tuple(_catalog())


def score(factor, history, daily, market):
    if factor == "quiet":
        return -daily.std(ddof=1)
    if factor == "downside":
        return -np.mean(np.minimum(0, daily) ** 2)
    if factor == "recovery":
        segment = history[-127:]
        return -np.mean((segment / np.maximum.accumulate(segment) - 1) ** 2)
    if factor == "shelter":
        return daily[market < 0].mean() if (market < 0).any() else None
    if factor == "smooth":
        return np.mean(np.diff(history[::21]) > 0)
    if factor == "tail":
        return np.partition(daily, 6)[:7].mean()
    if factor == "efficient":
        steps = np.log1p(daily)
        distance = np.abs(steps).sum()
        return steps.sum() / distance if distance else None
    centered = market - market.mean()
    variance = centered @ centered
    if variance <= 0:
        return None
    beta = (centered @ daily) / variance
    if factor == "beta":
        return -abs(beta)
    residual = daily - beta * market
    risk = residual.std(ddof=1)
    return residual.mean() / risk if risk > 1e-10 else None


class Challenger(Monthly):
    def __init__(self, proposal):
        self.idea = proposal
        self.rules = {proposal.key: ((proposal.key, 20, False),)}

    def set_calendar(self, dates, benchmark, first_year=2015):
        super().set_calendar(dates, benchmark, first_year)
        self.returns = {
            t: benchmark[t - 125 : t + 1] / benchmark[t - 126 : t] - 1
            for t, active in self.month_ends.items()
            if active
        }

    def rank(self, symbol, labels, eligible, valid, close, high, split, signals):
        prices = close * np.cumprod(split)
        for t, benchmark in self.returns.items():
            if not eligible[t] or not valid[t - 252 : t + 1].all():
                continue
            sample = prices[t - 252 : t + 1]
            daily = sample[-126:] / sample[-127:-1] - 1
            risk = daily[-63:].std(ddof=1) * sqrt(252)
            if risk <= 0:
                continue
            value = score(self.idea.factor, sample, daily, benchmark)
            if value is None or not np.isfinite(value):
                continue
            self.coverage["ranked_months"] += 1
            issuer, sector = labels[t]
            signals[self.idea.key][t].append(
                Signal(symbol, issuer, sector, float(value), False, min(0.10, 0.012 / risk))
            )

    def finalize(self, market):
        for matches in market.signals[self.idea.key]:
            matches.sort(key=lambda s: (-s.score, s.symbol))
            if self.idea.distinct:
                first = {}
                for item in matches:
                    first.setdefault(item.sector, item)
                matches[:] = first.values()
