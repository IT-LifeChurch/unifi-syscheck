"""Built-in weekly scheduler (default Sunday 05:30 America/Los_Angeles).

Uses zoneinfo so daylight-saving changes are handled: it always fires at 5:30
local Pacific time, whether that's PST or PDT.
"""
from __future__ import annotations

import logging
import time
from datetime import datetime, timedelta
from typing import Callable
from zoneinfo import ZoneInfo

log = logging.getLogger(__name__)


def next_run(now: datetime, weekday: int, hhmm: str) -> datetime:
    """Next occurrence of weekday (Mon=0..Sun=6) at HH:MM, strictly after `now`.
    `now` must be timezone-aware in the target zone."""
    hour, minute = (int(x) for x in hhmm.split(":"))
    days_ahead = (weekday - now.weekday()) % 7
    day = (now + timedelta(days=days_ahead)).date()
    candidate = datetime(day.year, day.month, day.day, hour, minute, tzinfo=now.tzinfo)
    if candidate <= now:
        day = day + timedelta(days=7)
        candidate = datetime(day.year, day.month, day.day, hour, minute, tzinfo=now.tzinfo)
    return candidate


def run_forever(job: Callable[[], None], tz: str, weekday: int, hhmm: str) -> None:
    zone = ZoneInfo(tz)
    while True:
        target = next_run(datetime.now(zone), weekday, hhmm)
        log.info("Next system check: %s", target.strftime("%a %Y-%m-%d %H:%M %Z"))
        # Sleep in short chunks so a laptop sleep / clock change doesn't skip a run.
        while (remaining := (target - datetime.now(zone)).total_seconds()) > 0:
            time.sleep(min(remaining, 300))
        try:
            job()
        except Exception:
            log.exception("System check run failed")


DAYS = {"mon": 0, "tue": 1, "wed": 2, "thu": 3, "fri": 4, "sat": 5, "sun": 6}


def parse_slot(text: str) -> tuple[int, str]:
    """'Wed 17:30' or 'wednesday 5:30pm' -> (2, '17:30')."""
    parts = text.strip().lower().split()
    if len(parts) != 2 or parts[0][:3] not in DAYS:
        raise ValueError(f"Can't read schedule '{text}'; use a form like 'Wed 17:30'")
    t = parts[1]
    pm, am = t.endswith("pm"), t.endswith("am")
    t = t.rstrip("apm")
    hh, _, mm = t.partition(":")
    h, m = int(hh), int(mm or 0)
    if pm and h < 12:
        h += 12
    if am and h == 12:
        h = 0
    if not (0 <= h < 24 and 0 <= m < 60):
        raise ValueError(f"Bad time in '{text}'")
    return DAYS[parts[0][:3]], f"{h:02d}:{m:02d}"
