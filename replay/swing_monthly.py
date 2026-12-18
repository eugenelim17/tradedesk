"""Five prespecified monthly ranking rules with and without a volatility guard."""

from collections import Counter
from math import sqrt

import numpy as np

from .swing_data import Signal


class Monthly:
    rules = {name + suffix: ((name + suffix, 20, False),)
             for name in ("Momentum", "Defensive", "Steady", "High", "Reversal")
             for suffix in ("", "-G")}

    def set_calendar(self, dates, benchmark, first_year=2015):
        self.coverage = Counter()
        self.month_ends = {}
        for t in range(252, len(dates) - 1):
            if dates[t].month != dates[t+1].month and dates[t+1].year >= first_year:
                self.month_ends[t] = benchmark[t] > benchmark[t-199:t+1].mean()
        self.coverage["month_ends"] = len(self.month_ends)
        self.coverage["up_months"] = sum(map(int, self.month_ends.values()))

    def rank(self, symbol, labels, eligible, valid, close, high, split, signals):
        units = np.cumprod(split)
        price, peak = close * units, high * units
        for t, market_rising in self.month_ends.items():
            if not eligible[t] or not valid[t-252:t+1].all():
                continue
            self.coverage["ranked_months"] += 1
            issuer, sector = labels[t]
            history = price[t-252:t+1]
            daily = history[-126:] / history[-127:-1] - 1.
            sigma = daily.std(ddof=1) * sqrt(252)
            recent = daily[-63:].std(ddof=1) * sqrt(252)
            if min(sigma, recent) <= 0:
                continue
            momentum = history[-22] / history[0] - 1
            change = history[-1] / history[-127] - 1
            dip = 1 - history[-1] / history[-6]
            scores = {"Defensive": -sigma}
            if momentum > 0:
                scores["Momentum"] = momentum
            if change > 0:
                scores["Steady"] = change / sigma
                scores["High"] = history[-1] / peak[t-251:t+1].max()
                if dip > 0:
                    scores["Reversal"] = dip
            for kind, score in scores.items():
                signals[kind][t].append(Signal(symbol, issuer, sector, float(score), False))
                if market_rising:
                    weight = .1 * min(1., .12 / recent)
                    signals[kind+"-G"][t].append(Signal(symbol, issuer, sector, float(score), False, weight))
