"""A fixed 60-close observation of downside risk. Only the forward table is writable."""

import json
from dataclasses import replace
from datetime import date, datetime

import numpy as np

from .book import close_session
from .calendar import NY, published_in_time
from .ideas import score
from .market import signals
from .store import encode

CANDIDATE = "Lab-downside"
CAMPAIGN = "downside-v1"
FIRST_ELIGIBLE = date(2026, 12, 21)  # First session opening after the exploratory selection.
LIMIT = 60


def _rank(m, t, ranks):
    choices = []
    for signal in signals(ranks):
        h = m.stocks[signal.symbol]
        history = h.close[t - 252 : t + 1] * np.cumprod(h.split[t - 252 : t + 1])
        daily = history[-126:] / history[-127:-1] - 1
        risk = score("downside", history, daily, None)
        choices.append(replace(signal, score=float(risk)))
    return sorted(choices, key=lambda signal: (-signal.score, signal.symbol))


def record(store, market, now=None):
    """No retrospective private enrollment. Missed sessions cannot issue new orders."""
    now = now or datetime.now(NY)
    isolated = replace(market)  # Separate signal buffers, shared read-only bars.
    mode = market.mode
    with store.transaction() as db:
        saved = db.execute(
            "SELECT * FROM forward WHERE mode=? AND campaign=? ORDER BY day", (mode, CAMPAIGN)
        ).fetchall()
        n = len(saved)
        first = json.loads(saved[0]["summary"])["reference"] if saved else None
        previous = saved[-1] if saved else None
        after = previous["day"] if previous else ""
        dates = {str(d): i for i, d in enumerate(isolated.dates)}
        for row in db.execute(
            "SELECT day, payload FROM days WHERE mode=? AND day>? ORDER BY day", (mode, after)
        ):
            if n >= LIMIT:
                break
            day = date.fromisoformat(row["day"])
            if mode != "demo" and (day < FIRST_ELIGIBLE or (not n and not published_in_time(day, now))):
                continue
            primary = json.loads(row["payload"])
            if not n and (not primary["timely"] or primary["missing"]):
                continue
            reference = primary["nav"] if first is None else first
            first = reference
            payload, account = close_session(isolated, dates[row["day"]], now, previous, ranker=_rank)
            secondary = json.loads(payload)
            summary = dict(
                reference=reference,
                base=10000 * primary["nav"] / reference,
                value=secondary["nav"],
                pause=secondary["paused"],
                dd=secondary["drawdown"],
                fills=secondary["fills"],
                orders=secondary["orders"],
            )
            db.execute(
                "INSERT INTO forward VALUES(?,?,?,?,?)",
                (mode, CAMPAIGN, row["day"], account, encode(summary)),
            )
            previous = {"state": account}
            n += 1


def view(store, mode):
    with store.transaction(write=False) as db:
        records = [
            (row["day"], json.loads(row["summary"]))
            for row in db.execute(
                "SELECT day,summary FROM forward WHERE mode=? AND campaign=? ORDER BY day",
                (mode, CAMPAIGN),
            )
        ]
    points = [[d, r["base"], r["value"]] for d, r in records]
    entries = sum(f["kind"] == "buy" for d, r in records for f in r["fills"])
    return dict(
        candidate=CANDIDATE,
        sessions=len(points),
        limit=LIMIT,
        series=points,
        entries=entries,
        eligible=str(FIRST_ELIGIBLE),
        maxDrawdown=max((r["dd"] for d, r in records), default=0.0),
        paused=records[-1][1]["pause"] if records else "",
    )
