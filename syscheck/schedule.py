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
