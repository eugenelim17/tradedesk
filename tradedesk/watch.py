"""Two fixed, read-only screens. No reference to order allocation or execution."""

import json
from collections import Counter

import numpy as np

from .store import encode


def levels(close, high20, high10, mean50):
    found = []
    rise, dip = close / high20 - 1, 1 - close / high10
    if rise >= -0.02 - 1e-10:
        found.append(
            dict(
                kind="Breakout",
                state="Triggered" if rise > 1e-10 else "Near",
                horizon=5,
                distance=rise,
                reference=high20,
                level=high20,
            )
        )
    if close > mean50 + 1e-9 and dip >= 0.01 - 1e-10:
        found.append(
            dict(
                kind="Pullback",
                state="Triggered" if dip >= 0.03 - 1e-10 else "Near",
                horizon=10,
                distance=dip,
                reference=high10,
                level=high10 * 0.97,
                mean=mean50,
            )
        )
    return found


def watchlist(market, t, day):
    screens = {"Breakout": [], "Pullback": []}
    counts = Counter()
    reserved = {p["symbol"] for p in day["orders"] + day["positions"]}
    seen = {r["issuer"] for r in day["ranks"] if r["symbol"] in reserved}
    for row in day["ranks"]:
        if not row["eligible"] or row["issuer"] in seen:
            continue
        h = market.stocks[row["symbol"]]
        # Express previous bars in the share units at this close.
        units = np.cumprod(h.split[t - 50 : t + 1])
        highs = h.high[t - 20 : t] * units[-21:-1] / units[-1]
        closes = h.close[t - 50 : t] * units[:-1] / units[-1]
        if not np.isfinite(highs).all() or not np.isfinite(closes).all():
            counts["invalid"] += 1
            continue
        counts["scanned"] += 1
        for item in levels(row["price"], highs.max(), highs[-10:].max(), closes.mean()):
            kind = item["kind"]
            counts[kind + item["state"]] += 1
            screens[kind].append(item | dict(symbol=row["symbol"], issuer=row["issuer"]))
    for items in screens.values():
        items.sort(key=lambda x: (x["state"] != "Triggered", -x["distance"], x["issuer"], x["symbol"]))
    selected = []
    while len(selected) < 20 and any(screens.values()):
        for items in screens.values():
            while items and len(selected) < 20:
                item = items.pop(0)
                if item["issuer"] not in seen:
                    selected.append(item)
                    seen.add(item["issuer"])
                    break
    return dict(items=selected, counts=dict(counts))


def attach(db, market):
    """Add dated observations separately, including history sealed before the feature."""
    data = db.execute(
        """SELECT b.day,b.payload FROM days b LEFT JOIN watches w
        ON w.mode=b.mode AND b.day=w.day WHERE b.mode=? AND w.day IS NULL ORDER BY b.day""",
        (market.mode,),
    )
    calendar = {d.isoformat(): t for t, d in enumerate(market.dates)}
    for day, payload in data:
        result = watchlist(market, calendar[day], json.loads(payload))
        db.execute("INSERT INTO watches VALUES(?,?,?)", (market.mode, day, encode(result)))
