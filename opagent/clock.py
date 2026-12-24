"""Simulated time. Every record carries the simulated time it happened at (ISO 8601, owner time)."""
from __future__ import annotations

import datetime as dt

FMT = "%Y-%m-%dT%H:%M:%S"


def parse(at: str) -> dt.datetime:
    at = (at or "").replace("Z", "").split("+")[0].split(".")[0]
    return dt.datetime.strptime(at, FMT) if "T" in at else dt.datetime.strptime(at, "%Y-%m-%d")


def fmt(t: dt.datetime) -> str:
    return t.strftime(FMT)


def add(at: str, days: float = 0, hours: float = 0, minutes: float = 0) -> str:
    return fmt(parse(at) + dt.timedelta(days=days, hours=hours, minutes=minutes))


def day_index(start: str, at: str) -> int:
    return (parse(at).date() - parse(start).date()).days


def week_index(start: str, at: str) -> int:
    return day_index(start, at) // 7


def days_between(a: str, b: str) -> float:
    return (parse(b) - parse(a)).total_seconds() / 86400


def is_weekday(at: str) -> bool:
    return parse(at).weekday() < 5


def short(at: str) -> str:
    t = parse(at)
    return t.strftime("%a %d %b %H:%M")
