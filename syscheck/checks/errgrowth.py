"""Port error growth: compare every port's error counters with the last saved snapshot
(taken at the previous Wednesday route check) and list only ports whose errors went up.

Counters are totals since a device last restarted, so a big old total is ignored; only
new errors count. If a device restarted in between, its errors since the restart count.
"""
from __future__ import annotations

import json
import logging
import time
from pathlib import Path

from ..config import Thresholds
from ..models import CheckResult, Status

log = logging.getLogger(__name__)
NAME = "Port error growth"


def _name(d: dict) -> str:
    return d.get("name") or d.get("model") or d.get("mac", "?")


def _fmt(n: int) -> str:
    if n >= 1_000_000:
        return f"{n / 1_000_000:.1f}M"
    if n >= 10_000:
        return f"{n / 1000:.0f}K"
    return f"{n:,}"


def snapshot(devices: list[dict], now: float | None = None) -> dict:
    ports = {}
    for d in devices or []:
        if d.get("state") != 1 or not d.get("mac"):
            continue
        for p in d.get("port_table") or []:
            if p.get("port_idx") is None:
                continue
            label = f"{_name(d)} port {p['port_idx']}"
            if p.get("name") and not str(p["name"]).lower().startswith(("port ", "sfp")):
                label += f" ({p['name']})"
            ports[f"{d['mac']}:{p['port_idx']}"] = {
                "name": label,
                "errs": (p.get("rx_errors") or 0) + (p.get("tx_errors") or 0),
                "pkts": (p.get("rx_packets") or 0) + (p.get("tx_packets") or 0),
                "uptime": d.get("uptime") or 0,
            }
    return {"taken": now or time.time(), "ports": ports}


def check_error_growth(prev: dict | None, cur: dict, t: Thresholds) -> CheckResult:
    if not prev or not prev.get("ports"):
        return CheckResult("Network", NAME, Status.PASS,
                           "Starting point saved; error growth shows from the next check")
    days = max((cur["taken"] - prev.get("taken", cur["taken"])) / 86400, 0)
    since = f"in the last {days:.0f} days" if days >= 1.5 else "since the last check"
    lines = []
    for key, c in cur["ports"].items():
        p = prev["ports"].get(key)
        if p is None:
            continue
        restarted = c["uptime"] < p["uptime"] or c["errs"] < p["errs"]
        grew = c["errs"] if restarted else c["errs"] - p["errs"]
        pkts = c["pkts"] if restarted else c["pkts"] - p["pkts"]
        if grew < t.error_growth_warn:
            continue
        rate = grew * 100 / pkts if pkts > 0 else None
        if rate is not None and rate < t.port_error_rate_warn:
            continue
        share = f", {rate:.2g}% of traffic" if rate is not None else ""
        when = "since it restarted" if restarted else f"{since} (was {_fmt(p['errs'])})"
        lines.append((grew, f"{c['name']}: +{_fmt(grew)} errors {when}{share}"))
    if not lines:
        return CheckResult("Network", NAME, Status.PASS, f"No ports gained errors {since}")
    lines.sort(reverse=True)
    return CheckResult("Network", NAME, Status.WARN,
                       f"{len(lines)} port(s) gained errors {since}", [l for _, l in lines])


def run(devices: list[dict], t: Thresholds, path: str | Path) -> CheckResult:
    """Compare with the saved snapshot, then save the new one."""
    path = Path(path)
    try:
        prev = json.loads(path.read_text())
    except (OSError, ValueError):
        prev = None
    cur = snapshot(devices)
    result = check_error_growth(prev, cur, t)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(cur))
    except OSError as e:
        log.error("Couldn't save port error snapshot: %s", e)
    return result
