"""Live watcher: polls key devices every few minutes and posts to Discord the moment
one goes offline (and again when it's back). Runs alongside the weekly schedule.

Watched devices: SYSCHECK_WATCH_DEVICES (comma-separated names), or by default every
device named in SYSCHECK_ROUTES (gateway, aggregation and FOH/studio switches).
"""
from __future__ import annotations

import logging
import threading
import time
from datetime import datetime
from typing import Callable
from zoneinfo import ZoneInfo

import requests

from .checks.network import DEVICE_STATES, _name, _same_name
from .client import UniFiClient, UniFiError
from .config import Config

log = logging.getLogger(__name__)
GREEN, RED, YELLOW = 0x2DA44E, 0xCF222E, 0xD29922


def watched_names(cfg: Config) -> list[str]:
    if cfg.watch_devices:
        return cfg.watch_devices
    names: list[str] = []
    for r in cfg.routes:
        for hop in r.split(">"):
            h = hop.strip()
            if h and not any(_same_name(h, n) for n in names):
                names.append(h)
    return names


class Watcher:
    """State machine, separated from I/O so it can be tested."""

    def __init__(self, names: list[str], confirm_polls: int = 2, unreachable_polls: int = 3):
        self.names = names
        self.confirm = confirm_polls
        self.unreachable_polls = unreachable_polls
        self.bad_count: dict[str, int] = {}
        self.down_since: dict[str, float] = {}
        self.fail_count = 0
        self.controller_down_since: float | None = None

    def update(self, devices: list[dict] | None, now: float) -> list[tuple[str, str, int]]:
        """Feed one poll (None = controller unreachable). Returns alerts: (title, text, color)."""
        alerts: list[tuple[str, str, int]] = []
        if devices is None:
            self.fail_count += 1
            if self.fail_count == self.unreachable_polls:
                self.controller_down_since = now
                alerts.append(("❌ Can't reach the UniFi controller",
                               "The Mac mini can't reach the Cloud Key. The Cloud Key, its switch port or "
                               "the network path to it may be down.", RED))
            return alerts
        if self.controller_down_since is not None:
            alerts.append(("✅ UniFi controller reachable again",
                           f"Back after {_dur(now - self.controller_down_since)}.", GREEN))
            self.controller_down_since = None
        self.fail_count = 0
        for name in self.names:
            dev = next((d for d in devices if _same_name(_name(d), name)), None)
            ok = dev is not None and dev.get("state") == 1
            if ok:
                self.bad_count[name] = 0
                if name in self.down_since:
                    alerts.append((f"✅ {name} is back online",
                                   f"Was offline for {_dur(now - self.down_since.pop(name))}.", GREEN))
                continue
            self.bad_count[name] = self.bad_count.get(name, 0) + 1
            if self.bad_count[name] == self.confirm and name not in self.down_since:
                self.down_since[name] = now
                state = "missing from the controller" if dev is None else \
                    DEVICE_STATES.get(dev.get("state"), f"state {dev.get('state')}")
                alerts.append((f"❌ {name} is OFFLINE", f"Status: {state}. Everything behind it may be down too.", RED))
        return alerts


def _dur(sec: float) -> str:
    m = int(sec // 60)
    return f"{m // 60}h {m % 60}m" if m >= 60 else f"{max(m, 1)} min"


def _post(url: str, title: str, text: str, color: int, tz: str) -> None:
    now = datetime.now(ZoneInfo(tz)).strftime("%a %b %-d, %-I:%M %p %Z")
    r = requests.post(url + ("&" if "?" in url else "?") + "wait=true", json={
        "username": "UniFi Live Alerts",
        "embeds": [{"title": title, "description": text, "color": color, "footer": {"text": now}}],
    }, timeout=30)
    if r.status_code >= 300:
        raise RuntimeError(f"Discord HTTP {r.status_code}")


def _make_fetch(cfg: Config) -> Callable[[], list[dict] | None]:
    state: dict = {}

    def connect() -> UniFiClient:
        c = UniFiClient(cfg.network_url, cfg.network_api_key, cfg.verify_ssl, cfg.timeout)
        if cfg.network_username and cfg.network_password:
            c.session.headers.pop("X-API-KEY", None)
            c.login(cfg.network_username, cfg.network_password)
        return c

    def fetch() -> list[dict] | None:
        path = f"/proxy/network/api/s/{cfg.network_site}/stat/device"
        for attempt in range(2):
            try:
                if "c" not in state:
                    state["c"] = connect()
                return state["c"].get(path)
            except UniFiError as e:
                state.pop("c", None)  # session may have expired: sign in again once
                if attempt == 1:
                    log.warning("watch: %s", e)
        return None
    return fetch


def run(cfg: Config, stop: threading.Event | None = None) -> None:
    names = watched_names(cfg)
    url = cfg.discord_alert_url
    if not names or not url or not cfg.network_url:
        log.info("Live watcher off (needs SYSCHECK_ROUTES or SYSCHECK_WATCH_DEVICES, and a Discord webhook)")
        return
    log.info("Live watcher on: %s, every %ss", ", ".join(names), cfg.watch_interval)
    w, fetch = Watcher(names), _make_fetch(cfg)
    stop = stop or threading.Event()
    pending: list[tuple[str, str, int]] = []   # alerts that couldn't be posted yet (e.g. internet down)
    while not stop.is_set():
        try:
            new = w.update(fetch(), time.time())
            for title, _, _ in new:
                log.warning("ALERT %s", title)
            pending += new
            while pending:
                title, text, color = pending[0]
                try:
                    _post(url, title, text, color, cfg.timezone)
                    pending.pop(0)
                except Exception as e:
                    log.error("watch: couldn't post alert yet (%s); will retry", e)
                    break
            del pending[:-50]
        except Exception:
            log.exception("watch loop error")
        stop.wait(cfg.watch_interval)


def start_background(cfg: Config) -> None:
    from . import power
    try:
        power.start(cfg)
    except Exception:
        log.exception("power-flicker detection failed to start")
    if cfg.watch_enabled:
        threading.Thread(target=run, args=(cfg,), daemon=True, name="watcher").start()
