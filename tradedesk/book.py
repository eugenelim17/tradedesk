"""Append-only close reports. Decisions are sealed before the next open is read."""

import json
from collections import Counter
from dataclasses import asdict
from datetime import date, datetime

from replay.swing import (
    SEED_CASH,
    Account,
    Holding,
    Order,
    allocate,
    drawdown_limit_hit,
    execute,
)
from replay.swing_data import Signal

from .calendar import NY, latest_close, next_session, published_in_time, review_day
from .market import BASELINE, FIRST_REPORT, POLICY, screen, signals
from .store import encode
from .watch import attach, watchlist


def _unpack(data, constructor):
    return constructor(**(data | {"signal": Signal(**data["signal"])}))


def _restore(record):
    if not record:
        return Account(), [], SEED_CASH, "", SEED_CASH, None
    saved = json.loads(record["state"])
    account = saved["account"]
    account["positions"] = {k: _unpack(v, Holding) for k, v in account["positions"].items()}
    account["events"] = Counter(account["events"])
    return (
        Account(**account),
        [_unpack(o, Order) for o in saved["orders"]],
        saved["peak"],
        saved["paused"],
        saved["index"],
        saved["began"],
    )


def _ratings(rows, book, orders, paused, can_trade, month_end, trending):
    buys = {o.signal.symbol for o in orders}
    for r in rows:
        sym = r["symbol"]
        held = book.positions.get(sym)
        if held:
            if held.exit_next or paused:
                action, reason = "Sell", "Exit at the next available open after the risk trigger"
            else:
                action, reason = (
                    "Hold",
                    "In the paper account until a risk trigger or its scheduled exit",
                )
        elif not r["eligible"]:
            action, reason = "Excluded", r["reason"]
        elif sym in buys:
            action, reason = "Buy", "Selected at month-end for a capped paper entry at the next open"
        elif paused:
            action, reason = "Wait", "Portfolio paused after an 8% drawdown"
        elif not can_trade:
            action, reason = (
                "Watch",
                "Historical screen only. The entry deadline passed or quotes are incomplete",
            )
        elif not trending:
            action, reason = "Watch", "The market is at or below its 200-session average"
        elif not month_end:
            action, reason = "Watch", "Entry decisions run at the last close of each month"
        else:
            action, reason = "Watch", "Outside this month's allocation after ranking and position limits"
        r["action"] = action
        r["reason"] = reason


def close_session(m, t, now, saved, *, ranker=None):
    book, orders, peak, paused, index, began = _restore(saved)
    day = m.dates[t]
    prior_nav = book.nav
    prior_events = book.events.copy()
    fills = []
    # Membership and identity are separate. An index deletion need not end a
    # holding. A different or ambiguous issuer must never inherit that holding.
    for sym, holding in book.positions.items():
        last_known = next((a for a in reversed(m.labels[sym][: t + 1]) if a is not None), None)
        if not last_known or last_known.issuer != holding.signal.issuer:
            raise ValueError(f"Cannot verify the issuer of held {sym} on {day}")
    verified = []
    for order in orders:
        label = m.labels[order.signal.symbol][t]
        if label is not None and label.issuer == order.signal.issuer:
            verified.append(order)
        else:
            book.events["identity_cancel"] += 1
    ledger = execute(m, t, book, verified, 0.001, paused, fills)
    peak = max(book.nav, peak)
    dd = 1 - book.nav / peak
    if not paused and drawdown_limit_hit(dd):
        paused = str(day)
    rows = screen(m, t, book.positions)
    if not rows:
        raise ValueError("No current stock coverage")
    missing = sum(r["price"] is None for r in rows)
    timely = m.mode == "demo" or published_in_time(day, now)
    can_trade = timely and not missing
    if can_trade and not began:
        began = str(day)
    # The paper benchmark includes distributions at ex-date, without trading.
    if saved and began and began != str(day):
        index *= (m.vti.close[t] + m.vti.dividend[t]) * m.vti.split[t] / m.vti.close[t - 1]
    avg = float(m.vti.close[t - 199 : t + 1].mean())
    trending = bool(m.vti.close[t] > avg)
    review = review_day(day)
    month_end = review == day
    queue = []
    if can_trade and not paused and month_end and trending:
        m.signals[BASELINE][t] = signals(rows) if ranker is None else ranker(m, t, rows)
        queue = allocate(m, t, POLICY, book)
    _ratings(rows, book, queue, paused, can_trade, month_end, trending)
    positions = []
    for sym, pos in book.positions.items():
        price = m.stocks[sym].close[t]
        positions.append(
            dict(
                symbol=sym,
                qty=pos.quantity,
                basis=pos.basis,
                price=price,
                value=pos.quantity * price,
                sector=pos.signal.sector,
                stop=pos.basis * 0.95,
                exiting=bool(pos.exit_next or paused),
                due=str(next_session(day, max(0, pos.due - t))),
            )
        )
    new_orders = [dict(symbol=o.signal.symbol, qty=o.quantity, limit=o.limit) for o in queue]
    trades = [
        dict(symbol=symbol, kind=kind, qty=qty, price=price, cost=cost, limit=limit, decision=prev)
        for _, prev, symbol, kind, qty, price, cost, limit in fills
    ]
    filled = {f["symbol"] for f in trades if f["kind"] == "buy"}
    cancellations = [o.signal.symbol for o in orders if o.signal.symbol not in filled]
    payload = dict(
        date=str(day),
        next=str(next_session(day)),
        review=str(review),
        trend=trending,
        avg=avg,
        market=m.vti.close[t],
        benchmark=index,
        ranks=rows,
        missing=missing,
        timely=timely,
        began=began,
        change=book.nav - prior_nav,
        nav=book.nav,
        cash=book.cash,
        held=ledger["held"],
        unsettled=book.proceeds,
        income=book.income,
        earned=ledger["earned"],
        costs=ledger["costs"],
        drawdown=dd,
        paused=paused,
        orders=new_orders,
        fills=trades,
        events=dict(book.events - prior_events),
        cancelled=cancellations,
        positions=positions,
        source=m.source,
        splits={s: h.split[t] for s, h in m.stocks.items() if h.split[t] != 1},
    )
    # dataclasses.asdict cannot preserve Counter when keys are mapped recursively.
    state = dict(
        account=asdict(book) | {"events": dict(book.events)},
        orders=list(map(asdict, queue)),
        peak=peak,
        paused=paused,
        index=index,
        began=began,
    )
    return encode(payload), encode(state)


def _verify_inputs(db, market, last, cutoff):
    """Protect old seals without ever modifying the original ledger."""
    mode = market.mode
    t = market.dates.index(cutoff)
    expected = last["digest"]
    actual = market.fingerprint(t)
    if not expected.startswith("v2:") and market.fingerprint(t, legacy=True) == expected:
        extra = db.execute(
            "SELECT digest FROM upgraded_inputs WHERE mode=? AND day=?", (mode, str(cutoff))
        ).fetchone()
        if extra:
            expected = extra[0]
        else:
            # Old books did not seal raw volume or setup highs. Reproduce every
            # available setup from the original seed before recording the new seal.
            calendar = {str(day): i for i, day in enumerate(market.dates)}
            for day, payload, watch in db.execute(
                "SELECT b.day,b.payload,w.payload FROM days b JOIN watches w USING(mode,day) WHERE mode=?",
                (mode,),
            ):
                if encode(watchlist(market, calendar[day], json.loads(payload))) != watch:
                    raise ValueError(f"Sealed setup observations changed on {day}")
            db.execute("INSERT INTO upgraded_inputs VALUES(?,?,?)", (mode, str(cutoff), actual))
            return
    if actual != expected:
        raise ValueError(f"Sealed observations changed through {cutoff}. Keep the original book")


def build(store, market, now=None, end=None):
    end = min(end or market.dates[-1], market.dates[-1])
    if end < FIRST_REPORT:
        raise ValueError("The market snapshot predates the paper lab")
    mode = market.mode
    with store.transaction() as db:
        now = now or datetime.now(NY)
        if mode != "demo" and end > latest_close(now):
            raise ValueError("Cannot use future or unfinished bars")
        last = db.execute(
            "SELECT * FROM days WHERE mode=? ORDER BY day DESC LIMIT 1", (mode,)
        ).fetchone()
        if last:
            cutoff = date.fromisoformat(last["day"])
            if cutoff > end or cutoff not in market.dates:
                raise ValueError("The supplied snapshot is older than the sealed book")
            _verify_inputs(db, market, last, cutoff)
        for t, day in enumerate(market.dates):
            if day < FIRST_REPORT or day > end or (last and str(day) <= last["day"]):
                continue
            payload, state = close_session(market, t, now, last)
            db.execute(
                "INSERT INTO days VALUES(?,?,?,?,?)",
                (mode, str(day), market.fingerprint(t), state, payload),
            )
            last = {"day": str(day), "state": state}
        attach(db, market)
    return last["day"]


def _suppress(day, reason):
    """Hide live-looking actions in the projection only. Preserve economic state."""
    day["orders"] = []
    for r in day["ranks"]:
        if r["action"] in ("Buy", "Hold", "Sell"):
            r.update(action="Review", reason=reason)


def view(store, mode, now=None):
    with store.transaction(write=False) as db:
        hold = db.execute("SELECT reason FROM data_holds WHERE mode=?", (mode,)).fetchone()
        days = [
            json.loads(r[0]) | {"watch": json.loads(r[1])}
            for r in db.execute(
                "SELECT b.payload,w.payload FROM days b JOIN watches w USING(mode,day) WHERE mode=? ORDER BY day",
                (mode,),
            )
        ]
    if not days:
        raise ValueError("No briefing available. Build this book first")
    for day in days:
        due = {p["symbol"] for p in day["positions"] if p["due"] == day["next"]}
        for r in day["ranks"]:
            if r["symbol"] in due and r["action"] == "Hold":
                r.update(action="Sell", reason="The twentieth session ends at the next scheduled close")
        if day["missing"]:
            _suppress(day, "Price coverage is incomplete. Review the last recorded paper account.")
    expected = days[-1]["date"] if mode == "demo" else str(latest_close(now or datetime.now(NY)))
    stale = days[-1]["date"] != expected
    if stale or hold:
        _suppress(
            days[-1], "Historical snapshot only. Verify fresh market data before reviewing signals."
        )
    return dict(mode=mode, expected=expected, stale=stale, hold=hold[0] if hold else "", days=days)
