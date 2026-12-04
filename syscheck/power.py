"""Power-flicker detection.

A heartbeat file in data/ is updated every minute. When the service starts, it
compares the computer's boot time (from /proc/stat, which is the host's even
inside Docker) with the last heartbeat:

- booted after the last heartbeat, no clean-shutdown marker -> power loss / crash
- booted after the last heartbeat, clean marker              -> safe restart (back within
  5 minutes) or safe power-off (off longer)
- not rebooted                                                -> just the service restarted (no alert)

It then posts to Discord (retrying until the internet is back), including which
UniFi devices restarted around the same time, a strong sign of a power flicker.
"""
from __future__ import annotations

import json
import logging
import signal
import sys
import threading
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

log = logging.getLogger(__name__)


def boot_time() -> float | None:
    try:
        for line in Path("/proc/stat").read_text().splitlines():
            if line.startswith("btime "):
                return float(line.split()[1])
    except OSError:
        pass
    return None


def classify(boot: float | None, last_beat: float | None, clean: bool) -> str | None:
    """'power' | 'restart' | None"""
    if boot is None or last_beat is None:
        return None
    if boot > last_beat:
        return "restart" if clean else "power"
    return None


def _fmt(ts: float, tz: str) -> str:
    return datetime.fromtimestamp(ts, ZoneInfo(tz)).strftime("%a %b %-d, %-I:%M %p")


def _dur(sec: float) -> str:
    sec = max(sec, 0)
    if sec < 90:
        return f"{int(sec)} sec"
    m = int(sec // 60)
    return f"{m // 60}h {m % 60}m" if m >= 60 else f"{m} min"


def restarted_devices(devices: list[dict], since_sec: float) -> list[str]:
    from .checks.network import _name
    out = []
    for d in devices:
        up = d.get("uptime")
        if isinstance(up, (int, float)) and up <= since_sec:
            out.append(f"{_name(d)} (up {_dur(up)})")
    return sorted(out)


def build_message(kind: str, boot: float, last_beat: float, tz: str, devices: list[str] | None) -> tuple[str, str, int]:
    off = _dur(boot - last_beat)
    lines = [f"Last seen running: {_fmt(last_beat, tz)}",
             f"Started again: {_fmt(boot, tz)} (off for about {off})"]
    if kind != "power":
        devices = None  # safe shutdown: the network gear isn't in question
    if devices:
        lines += ["", f"**{len(devices)} network device(s) also restarted around then:**"] + [f"• {d}" for d in devices[:25]]
    elif devices is not None:
        lines += ["", "No UniFi devices restarted, so the network gear likely stayed powered."]
    if kind == "power":
        return ("⚡ Mac mini lost power and is back online", "\n".join(lines) +
                "\n\nIt did not shut down cleanly, which usually means a power flicker or outage.", 0xD29922)
    if boot - last_beat < RESTART_MAX_SEC:
        return ("🔄 Mac mini restarted", "\n".join(lines) +
                "\n\nIt was restarted safely (a normal restart or updates), not a power loss.", 0x2DA44E)
    return ("🔌 Mac mini was powered off safely and is back online", "\n".join(lines) +
            "\n\nIt was shut down properly before it went off, so this was not a power loss.", 0x2DA44E)


RESTART_MAX_SEC = 5 * 60  # a clean shutdown that's back within 5 minutes reads as a restart


class Heartbeat:
    def __init__(self, data_dir: str = "data"):
        self.dir = Path(data_dir)
        self.beat = self.dir / "heartbeat.json"
        self.clean = self.dir / "clean-shutdown"

    def read(self) -> tuple[float | None, bool]:
        try:
            last = json.loads(self.beat.read_text())["t"]
        except (OSError, ValueError, KeyError):
            last = None
        return last, self.clean.exists()

    def write(self) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        tmp = self.beat.with_suffix(".tmp")
        tmp.write_text(json.dumps({"t": time.time()}))
        tmp.replace(self.beat)

    def mark_clean(self) -> None:
        try:
            self.clean.write_text(str(time.time()))
        except OSError:
            pass

    def clear_clean(self) -> None:
        self.clean.unlink(missing_ok=True)


def start(cfg) -> None:
    hb = Heartbeat(str(Path(cfg.graph_token_file).parent or "data"))
    last, clean = hb.read()
    boot = boot_time()
    kind = classify(boot, last, clean)
    log.info("Power check: computer booted %s, service last seen %s, clean shutdown=%s -> %s",
             _fmt(boot, cfg.timezone) if boot else "unknown",
             _fmt(last, cfg.timezone) if last else "never (first run)", clean, kind or "no alert")
    try:
        hb.clear_clean()
        hb.write()
    except OSError as e:
        log.error("Power check can't write to %s (%s); power alerts won't work until that's fixed", hb.dir, e)

    def on_term(signum, frame):
        hb.mark_clean()
        sys.exit(0)
    try:
        signal.signal(signal.SIGTERM, on_term)
    except ValueError:
        pass  # not main thread

    def beat_loop():
        while True:
            time.sleep(60)
            try:
                hb.write()
            except OSError as e:
                log.warning("heartbeat: %s", e)
    threading.Thread(target=beat_loop, daemon=True, name="heartbeat").start()

    if kind == "restart" and not cfg.announce_restarts:
        log.info("Normal shutdown/restart detected; not sending an alert")
        kind = None
    if kind and cfg.discord_alert_url:
        threading.Thread(target=_announce, args=(cfg, kind, boot, last), daemon=True, name="power-alert").start()
    elif kind:
        log.warning("Mac mini restarted (%s) but no Discord webhook is set", kind)


def _announce(cfg, kind: str, boot: float, last: float) -> None:
    from .watch import _make_fetch, _post
    devices = None
    for _ in range(10 if kind == "power" else 0):
        time.sleep(30)  # give the network and controller a moment after a power cut
        got = _make_fetch(cfg)() if cfg.network_url else None
        if got is not None:
            devices = restarted_devices(got, time.time() - last + 15 * 60)
            break
        time.sleep(30)
    title, text, color = build_message(kind, boot, last, cfg.timezone, devices)
    for attempt in range(120):  # keep trying for ~2 hours if the internet is down
        try:
            _post(cfg.discord_alert_url, title, text, color, cfg.timezone)
            log.warning("ALERT %s", title)
            return
        except Exception as e:
            log.info("power alert not sent yet (%s); retrying", e)
            time.sleep(60)
