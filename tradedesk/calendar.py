"""Bounded US equity calendar. All cutoffs use Eastern time."""

from datetime import datetime, time, timedelta
from functools import lru_cache
from zoneinfo import ZoneInfo

from replay.snapshot import SESSIONS

NY = ZoneInfo("America/New_York")
HOLIDAYS = {
    2026: "0101 0119 0216 0403 0525 0619 0703 0907 1126 1225",
    2027: "0101 0118 0215 0326 0531 0618 0705 0906 1125 1224",
    2028: "0117 0221 0414 0529 0619 0704 0904 1123 1225",
}
EARLY = {"2026-11-27", "2026-12-24", "2027-11-26", "2028-07-03", "2028-11-24"}


@lru_cache(None)
def session(day):
    if day.year == 2025:
        return day in SESSIONS["annual"]
    if day.year not in HOLIDAYS:
        raise ValueError("Extend the verified NYSE calendar before continuing")
    return day.weekday() < 5 and day.strftime("%m%d") not in HOLIDAYS[day.year].split()


def sessions(start, end):
    while start <= end:
        if session(start):
            yield start
        start += timedelta(days=1)


def next_session(day, n=1):
    while n:
        day += timedelta(days=1)
        n -= int(session(day))
    return day


def review_day(day):
    while next_session(day).month == day.month:
        day = next_session(day)
    return day


def latest_close(now):
    if now.tzinfo is None:
        raise ValueError("A timezone is required")
    local = now.astimezone(NY)
    day = local.date()
    if local.hour < (13 if str(day) in EARLY else 16):
        day -= timedelta(days=1)
    while not session(day):
        day -= timedelta(days=1)
    return day


def published_in_time(day, now):
    return day == latest_close(now) and now < datetime.combine(next_session(day), time(7), NY)
