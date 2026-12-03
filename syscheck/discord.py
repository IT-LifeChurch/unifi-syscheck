"""Discord delivery via channel webhooks (no bot or sign-in needed).

Message 1 (DISCORD_WEBHOOK_FULL): overview embed + the full report attached as a file.
Message 2 (DISCORD_WEBHOOK_SUMMARY, or the same webhook): clean route status embed.
"""
from __future__ import annotations

import json

import requests

from .models import Status
from .report import ICON, Report

GREEN, YELLOW, RED = 0x2DA44E, 0xD29922, 0xCF222E
COLOR = {Status.PASS: GREEN, Status.WARN: YELLOW, Status.FAIL: RED, Status.ERROR: RED}


def _clip(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 20].rstrip() + "\n…(see attached report)"


def full_payload(report: Report) -> dict:
    att = report.attention()
    if att:
        desc = "**Needs attention**\n" + "\n".join(
            f"{ICON[r.status]} **{r.section} / {r.name}**: {r.summary}" for r in att)
    else:
        desc = "✅ Everything passed."
    fields = []
    for section, items in report.sections().items():
        c = {s: sum(1 for r in items if r.status == s) for s in Status}
        value = f"✅ {c[Status.PASS]}   ⚠️ {c[Status.WARN]}   ❌ {c[Status.FAIL] + c[Status.ERROR]}"
        fields.append({"name": section, "value": value, "inline": True})
    speed = next((r for r in report.results if r.name == "Speed tests (last 7 days)"), None)
    if speed:
        fields.append({"name": "Speed tests (last 7 days)",
                       "value": _clip(f"{ICON[speed.status]} {speed.summary}\n" + "\n".join(speed.details), 1024),
                       "inline": False})
    return {
        "username": "UniFi System Check",
        "embeds": [{
            "title": report.title[:256],
            "description": _clip(desc, 3800),
            "color": COLOR[report.overall],
            "fields": fields[:25],
            "footer": {"text": f"Run {report.started:%a %b %-d, %-I:%M %p %Z} · full report attached"},
        }],
    }


def summary_payload(report: Report) -> dict:
    routes = report.routes()
    ok_all = bool(routes) and report.routes_ok()
    if not routes:
        banner = "No routes are configured."
    elif ok_all:
        banner = "✅ **All network paths are clear. Ready to go.**"
    else:
        banner = "❌ **One or more network paths need attention.**"
    lines = [banner, ""]
    for r in routes:
        ok = r.status == Status.PASS
        lines.append(f"{'✅' if ok else '❌'} **{report._route_label(r)}** · {report._route_speed(r)}")
        if not ok:
            lines += [f"> {d.replace(' ❌ ', ' — ')}" for d in report._bad_hops(r)]
    growth = next((r for r in report.results if r.name == "Port error growth"), None)
    if growth:
        icon = "✅" if growth.status == Status.PASS else "⚠️"
        lines += ["", f"{icon} **Port errors:** {growth.summary}"]
        lines += [f"> {d}" for d in growth.details[:15]]
    other = report._other_problems() - (1 if growth and growth.status != Status.PASS else 0)
    return {
        "username": "UniFi System Check",
        "embeds": [{
            "title": report.summary_title()[:256],
            "description": _clip("\n".join(lines), 3800),
            "color": GREEN if ok_all else RED,
            "footer": {"text": ("Mid-week check: network paths and port errors" if growth else
                                f"Full report: {other} other item(s) need attention" if other
                                else "Full report: no other issues")},
        }],
    }


def _post(url: str, payload: dict, files: dict | None = None) -> None:
    url = url + ("&" if "?" in url else "?") + "wait=true"
    if files:
        r = requests.post(url, data={"payload_json": json.dumps(payload)}, files=files, timeout=30)
    else:
        r = requests.post(url, json=payload, timeout=30)
    if r.status_code >= 300:
        raise RuntimeError(f"Discord webhook failed: HTTP {r.status_code} {r.text[:200]}")


def send_full(report: Report, url: str) -> None:
    name = f"unifi-system-check-{report.started:%Y-%m-%d}.md"
    _post(url, full_payload(report), files={"files[0]": (name, report.to_markdown().encode(), "text/markdown")})


def send_summary(report: Report, url: str) -> None:
    _post(url, summary_payload(report))
