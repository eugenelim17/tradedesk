"""Bounded historical paper replay. All choices use the preceding close."""

from collections import Counter
from dataclasses import dataclass, field
from math import floor, isclose, isfinite

import numpy as np

from .swing_data import Market, Signal

SEED_CASH = 10_000.
POLICIES = {
    "B5": (("B", 5, False),),
    "B5V": (("B", 5, True),),
    "B20": (("B", 20, False),),
    "B20V": (("B", 20, True),),
    "P5": (("P", 5, False),),
    "P10": (("P", 10, False),),
    "P10V": (("P", 10, True),),
    "P20": (("P", 20, False),),
    "BP": (("B", 5, False), ("P", 10, False)),
    "PB": (("P", 10, False), ("B", 5, False)),
}
PARENTS = {"B5V": "B5", "B20V": "B20", "P10V": "P10"}


def drawdown_limit_hit(drawdown):
    """Include equality after floating-point subtraction of the NAV ratio."""
    return drawdown >= .08 or isclose(drawdown, .08, rel_tol=0., abs_tol=1e-14)


@dataclass(frozen=True)
class Order:
    signal: Signal
    quantity: int
    limit: float
    duration: int


@dataclass
class Holding:
    signal: Signal
    quantity: float
    basis: float
    due: int
    exit_next: bool = False


@dataclass
class Account:
    cash: float = SEED_CASH
    nav: float = SEED_CASH
    proceeds: float = 0.
    income: float = 0.
    positions: dict[str, Holding] = field(default_factory=dict)
    events: Counter = field(default_factory=Counter)


@dataclass
class PathResult:
    daily: list
    fills: list
    events: Counter
    pause: str
    error: str
    peak: float
    wealth: float

    @property
    def navs(self):
        return np.array([SEED_CASH] + [day["equity"] for day in self.daily])


def allocate(market: Market, t: int, policy: str, account: Account):
    """Reserve against worst permitted fills, retaining all outstanding holdings."""
    held, sectors = set(), Counter()
    total = 0.
    for symbol, h in account.positions.items():
        if (t, symbol) in market.events:
            return []
        amount = h.quantity * market.stocks[symbol].close[t]
        total += amount
        held.add(h.signal.issuer)
        sectors[h.signal.sector] += amount
        if amount > account.nav * .10 or sectors[h.signal.sector] > account.nav * .25:
            account.events["allocation_pause"] += 1
            return []
    if total >= account.nav * .60 or len(held) >= 10:
        return []
    orders = []
    available = account.cash
    rules = POLICIES[policy] if isinstance(policy, str) else policy
    for kind, duration, volume_filter in rules:
        for s in market.signals[kind][t]:
            if s.issuer in held or (volume_filter and not s.strong_volume):
                continue
            h = market.stocks[s.symbol]
            limit = h.close[t] * 1.03
            budget = min(account.nav * min(.10, s.weight_limit), account.nav * .25 - sectors[s.sector],
                         account.nav * .60 - total, h.turnover[t] * .001, available)
            count = floor(budget / limit)
            if count <= 0:
                continue
            orders.append(Order(s, count, limit, duration))
            held.add(s.issuer)
            sectors[s.sector] += count * limit
            available -= count * limit
            total += count * limit
            if len(orders) == 5 or len(held) == 10:
                return orders
    return orders


def passive(market, start, stop, cost):
    """One VTI purchase and fractional reinvestment at the open after payment."""
    ref = market.vti
    shares = SEED_CASH / (ref.opening[start] * (1 + cost))
    receivable = 0.
    pay = None
    navs = [SEED_CASH]
    for t in range(start, stop):
        d = market.dates[t]
        if pay and d > pay:
            shares += receivable / (ref.opening[t] * (1 + cost))
            receivable, pay = 0., None
        if t > start and ref.dividend[t]:
            if pay:
                raise ValueError("Overlapping VTI payments")
            receivable = shares * ref.dividend[t]
            pay = market.payments[d]
        navs.append(shares * ref.close[t] + receivable)
    return np.array(navs)


class MissingQuote(Exception):
    pass


def require_quote(market, t, symbol):
    h = market.stocks[symbol]
    if not isfinite(h.opening[t]) or not isfinite(h.close[t]):
        raise MissingQuote(f"{market.dates[t]} {symbol} missing or unusable bar")
    return h


def execute(market, t, account, orders, cost, paused, fills):
    """Process predetermined exits, buys, then scheduled closing trades."""
    account.cash += account.proceeds
    account.proceeds = 0.
    day = str(market.dates[t])
    prev = str(market.dates[t-1])
    prior_income = account.income
    scheduled = []
    friction = 0.

    def sell(symbol, reason, cap):
        h = market.stocks[symbol]
        pos = account.positions[symbol]
        base = h.close[t] if reason == "time" else h.opening[t]
        count = min(pos.quantity, cap)
        if count > 0:
            account.proceeds += count * base * (1 - cost)
            fills.append((day, prev, symbol, reason, count, base, count * base * cost, 0.))
            account.events[reason] += 1
        pos.quantity -= count
        if pos.quantity <= 1e-8:
            del account.positions[symbol]
            account.events["closed"] += 1
        else:
            pos.exit_next = True
            account.events["residual"] += 1
        return count * base * cost

    for symbol, pos in list(account.positions.items()):
        event = market.events.get((t, symbol))
        if event:
            if event["reason"] == "halt":
                account.events["halted"] += 1
                pos.exit_next |= t >= pos.due
                continue
            # Cash consideration plus a proxy sale of any stock received at
            # the first successor open. Charge costs only on that sale.
            stock_leg = 0.
            if event["successor"]:
                price = event.get("successor_open")
                if price is None:
                    price = require_quote(market, t, event["successor"]).opening[t]
                stock_leg = float(event["ratio"]) * price
            fee = stock_leg * cost * pos.quantity
            amount = float(event["cash"]) + stock_leg
            account.proceeds += amount * pos.quantity - fee
            friction += fee
            fills.append((day, prev, symbol, "acquisition", pos.quantity, amount, fee, 0.))
            account.events["closed"] += 1
            account.events["acquisition"] += 1
            del account.positions[symbol]
            continue
        h = require_quote(market, t, symbol)
        ratio = h.split[t]
        pos.quantity *= ratio
        pos.basis /= ratio
        if ratio != 1:
            account.events["adjusted_holdings"] += 1
        # Carry stock entitlements separately. Pay dates are unavailable for stocks.
        account.income += pos.quantity * h.dividend[t]
        cap = floor(.001 * h.turnover[t - 1] / h.close[t - 1]) * ratio
        if paused or pos.exit_next:
            friction += sell(symbol, "pause" if paused else "stop", cap)
        elif t >= pos.due:
            scheduled.append((symbol, cap))

    for order in orders:
        s = order.signal
        if (t, s.symbol) in market.events:
            account.events["no_auction"] += 1
            continue
        h = require_quote(market, t, s.symbol)
        price = h.opening[t] * (1 + cost)
        limit = order.limit / h.split[t]
        if price > limit:
            account.events["gap_cancel"] += 1
            continue
        count = floor(order.quantity * h.split[t] + 1e-9)
        if not count:
            account.events["rounded_to_zero"] += 1
            continue
        fee = count * h.opening[t] * cost
        account.cash -= count * price
        friction += fee
        account.positions[s.symbol] = Holding(s, count, price, t + order.duration - 1)
        account.events["entries"] += 1
        fills.append((day, prev, s.symbol, "buy", count, h.opening[t], fee, limit))

    for symbol, cap in scheduled:
        friction += sell(symbol, "time", cap)

    marked = 0.
    for symbol, pos in account.positions.items():
        close = market.stocks[symbol].close[t]
        marked += close * pos.quantity
        threshold = .95 * pos.basis
        if close <= threshold or isclose(close, threshold, rel_tol=1e-14):
            pos.exit_next = True
    account.nav = account.cash + account.proceeds + account.income + marked
    if account.cash < -1e-7 or not isfinite(account.nav) or account.nav <= 0:
        raise ArithmeticError("Invalid account state")
    return dict(date=day, equity=account.nav, available=account.cash, unsettled=account.proceeds,
                held=marked, positions=len(account.positions), income=account.income,
                earned=account.income - prior_income, costs=friction, instructions=len(orders))


def simulate(market, policy, start, stop, bps, *, peak=1., wealth=1., pause=""):
    """Half-open test interval. Carry chained drawdown state between flat starts."""
    if not (0 < start < stop <= len(market.dates)):
        raise ValueError("Invalid evaluation dates")
    book, daily, fills = Account(), [], []
    error = ""
    base = wealth
    for t in range(start, stop):
        orders = [] if pause else allocate(market, t - 1, policy, book)
        try:
            row = execute(market, t, book, orders, bps / 10_000, pause, fills)
        except MissingQuote as exc:
            error = str(exc)
            break
        wealth = base * book.nav / SEED_CASH
        peak = max(peak, wealth)
        row["drawdown"] = 1 - wealth / peak
        if not pause and drawdown_limit_hit(row["drawdown"]):
            pause = row["date"]
        row["paused"] = int(bool(pause))
        daily.append(row)
    return PathResult(daily, fills, book.events, pause, error, peak, wealth)
