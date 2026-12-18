"""One self-contained document, also used by the loopback service."""

from datetime import date, datetime, time
from pathlib import Path

from replay.swing import SEED_CASH

from .calendar import EARLY, NY
from .store import encode

WEB = Path(__file__).parent / "web"


def packed(report):
    """Dictionary-encode repeated fields. Keep the ledger and downloads at full precision."""
    assets, messages, days = {}, {}, []

    def trim(value, digits=6):
        return round(value, digits) if value is not None else None

    peak, fees = SEED_CASH, 0.0
    for i, day in enumerate(report["days"]):
        peak = max(peak, day["nav"])
        fees += day["costs"]
        if i < len(report["days"]) - 126:
            continue
        ranks = []
        for r in day["ranks"]:
            key = (r["symbol"], r["name"], r["sector"], r["size"])
            ranks.append(
                [
                    assets.setdefault(key, len(assets)),
                    trim(r["price"], 4),
                    trim(r["change"]),
                    trim(r["vol"]),
                    trim(r["recent"]),
                    trim(r["cap"]),
                    trim(r["turnover"], 0),
                    r["rank"],
                    r["action"],
                    messages.setdefault(r["reason"], len(messages)),
                ]
            )
        days.append(day | {"ranks": ranks, "peak": peak, "costsToDate": fees})
    upcoming = days[-1]["next"]
    expires = datetime.combine(date.fromisoformat(upcoming), time(13 if upcoming in EARLY else 16), NY)
    return report | {
        "days": days,
        "truncated": len(report["days"]) > len(days),
        "assets": list(assets),
        "messages": list(messages),
        "freshUntil": expires.isoformat(),
    }


def document(report, token="", refresh=False):
    def read(name):
        return (WEB / name).read_text(encoding="utf8")

    data = packed(report) | {"token": token, "canRefresh": refresh}
    # A closing script tag supplied by an input label must stay JSON text.
    serialized = encode(data).replace("<", r"\u003c").replace(">", r"\u003e").replace("&", r"\u0026")
    js = "\n".join(
        read(filename)
        for filename in ("core.js", "morning.js", "panels.js", "details.js", "playback.js", "app.js")
    )
    return (
        read("index.html")
        .replace("/*STYLE*/", read("style.css"))
        .replace("/*APP*/", js)
        .replace("/*STATE*/", serialized)
    )
