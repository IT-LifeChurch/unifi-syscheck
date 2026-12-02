"""UniFi Protect checks (Protect on the ENVR).

Uses the official Protect Integration API with an API key for cameras, sensors
and versions. Storage/recording details are only in Protect's bootstrap
endpoint, which needs a read-only local account (UNIFI_PROTECT_USERNAME /
UNIFI_PROTECT_PASSWORD). Without it, those checks are skipped with a note.
"""
from __future__ import annotations

from ..client import UniFiClient, UniFiError
from ..config import Config, Thresholds
from ..models import CheckResult, Status
from . import run_plan

SECTION = "Protect"
API = "/proxy/protect/integration/v1"


def _name(d: dict) -> str:
    return d.get("name") or d.get("mac") or d.get("id", "unknown")


def _connected(d: dict) -> bool:
    if "isConnected" in d:
        return bool(d["isConnected"])
    return str(d.get("state", "")).upper() == "CONNECTED"


def check_version(info: dict) -> CheckResult:
    ver = info.get("applicationVersion") or info.get("version", "unknown")
    return CheckResult(SECTION, "Protect application", Status.PASS, f"Protect {ver} is up")


def check_cameras(cameras: list[dict]) -> CheckResult:
    off = [c for c in cameras if not _connected(c)]
    if off:
        return CheckResult(SECTION, "Cameras online", Status.FAIL,
                           f"{len(off)} of {len(cameras)} cameras offline",
                           sorted(f"{_name(c)} ({c.get('state', 'disconnected')})" for c in off))
    return CheckResult(SECTION, "Cameras online", Status.PASS, f"All {len(cameras)} cameras online")


def check_devices_online(kind: str, items: list[dict]) -> CheckResult:
    off = [d for d in items if not _connected(d)]
    if off:
        return CheckResult(SECTION, f"{kind} online", Status.WARN,
                           f"{len(off)} of {len(items)} {kind.lower()} offline", sorted(_name(d) for d in off))
    return CheckResult(SECTION, f"{kind} online", Status.PASS, f"All {len(items)} {kind.lower()} online")


def check_sensors(sensors: list[dict], t: Thresholds) -> CheckResult:
    lines = []
    for s in sensors:
        if not _connected(s):
            lines.append(f"{_name(s)}: offline")
            continue
        b = s.get("batteryStatus") or {}
        pct = b.get("percentage")
        if b.get("isLow") or (isinstance(pct, (int, float)) and pct <= t.sensor_battery_warn_pct):
            lines.append(f"{_name(s)}: battery {pct if pct is not None else 'low'}%")
    if lines:
        return CheckResult(SECTION, "Sensors", Status.WARN, f"{len(lines)} sensor(s) need attention", sorted(lines))
    return CheckResult(SECTION, "Sensors", Status.PASS, f"All {len(sensors)} sensors online with good batteries")


def check_recording(cameras: list[dict]) -> CheckResult:
    """Bootstrap camera list: connected cameras that are not recording."""
    idle = [c for c in cameras if _connected(c) and c.get("isRecording") is False
            and (c.get("recordingSettings") or {}).get("mode", "always") != "never"]
    if idle:
        return CheckResult(SECTION, "Recording", Status.FAIL,
                           f"{len(idle)} online cameras are not recording", sorted(_name(c) for c in idle))
    return CheckResult(SECTION, "Recording", Status.PASS, "All online cameras are recording as configured")


def check_camera_firmware(cameras: list[dict]) -> CheckResult:
    old = [c for c in cameras if c.get("latestFirmwareVersion")
           and c.get("firmwareVersion") and c["latestFirmwareVersion"] != c["firmwareVersion"]]
    if old:
        return CheckResult(SECTION, "Camera firmware", Status.WARN,
                           f"{len(old)} cameras have firmware updates waiting",
                           sorted(f"{_name(c)}: {c['firmwareVersion']} -> {c['latestFirmwareVersion']}" for c in old))
    return CheckResult(SECTION, "Camera firmware", Status.PASS, "Camera firmware is current")


def check_storage(nvr: dict, t: Thresholds) -> CheckResult:
    details, status = [], Status.PASS
    disks = ((nvr.get("systemInfo") or {}).get("storage") or {}).get("devices") or []
    unhealthy = [d for d in disks if str(d.get("healthy", "good")).lower() not in ("good", "true")]
    for d in unhealthy:
        details.append(f"Disk {d.get('model', '?')} ({d.get('size', 0) / 1e12:.1f} TB): {d.get('healthy')}")
    if unhealthy:
        status = Status.FAIL
    stats = nvr.get("storageStats") or {}
    space = stats.get("recordingSpace") or {}
    if space.get("total"):
        used_pct = 100 * space.get("used", 0) / space["total"]
        details.append(f"Recording space {used_pct:.0f}% used of {space['total'] / 1e12:.1f} TB")
    cap_ms = stats.get("capacity")
    if isinstance(cap_ms, (int, float)) and cap_ms > 0:
        days = cap_ms / 86_400_000
        details.append(f"Estimated retention {days:.0f} days")
        if days < t.retention_min_days and status == Status.PASS:
            status = Status.WARN
    details.insert(0, f"{len(disks)} disks, {len(unhealthy)} unhealthy")
    summary = {Status.PASS: "Storage healthy", Status.WARN: "Retention below target",
               Status.FAIL: f"{len(unhealthy)} disk(s) unhealthy"}[status]
    return CheckResult(SECTION, "ENVR storage", status, summary, details)


def run(cfg: Config) -> list[CheckResult]:
    if not cfg.protect_url:
        return [CheckResult(SECTION, "Configuration", Status.ERROR, "UNIFI_PROTECT_URL is not set")]
    has_key = bool(cfg.protect_api_key)
    has_login = bool(cfg.protect_username and cfg.protect_password)
    if not (has_key or has_login):
        return [CheckResult(SECTION, "Configuration", Status.ERROR,
                            "Set UNIFI_PROTECT_API_KEY, or UNIFI_PROTECT_USERNAME and UNIFI_PROTECT_PASSWORD")]
    try:
        c = UniFiClient(cfg.protect_url, cfg.protect_api_key, cfg.verify_ssl, cfg.timeout)
        if has_login:
            c.login(cfg.protect_username, cfg.protect_password)
    except UniFiError as e:
        return [CheckResult(SECTION, "Sign-in", Status.ERROR, str(e))]
    t = cfg.thresholds

    cache: dict = {}

    def bootstrap() -> dict:
        if "_bs" not in cache:
            cache["_bs"] = c.get("/proxy/protect/api/bootstrap")
        return cache["_bs"]

    if has_key:
        # Official Integration API
        plan = [
            ("Protect application", lambda: check_version(c.get(f"{API}/meta/info"))),
            ("Cameras online", lambda: check_cameras(c.get(f"{API}/cameras"))),
            ("Sensors", lambda: check_sensors(c.get(f"{API}/sensors"), t)),
            ("Displays online", lambda: check_devices_online("Displays", c.get(f"{API}/viewers"))),
        ]
    else:
        # Local account only: everything comes from Protect's bootstrap
        plan = [
            ("Protect application", lambda: check_version(bootstrap().get("nvr", {}))),
            ("Cameras online", lambda: check_cameras(bootstrap().get("cameras", []))),
            ("Sensors", lambda: check_sensors(bootstrap().get("sensors", []), t)),
            ("Displays online", lambda: check_devices_online("Displays", bootstrap().get("viewers", []))),
        ]
    results = run_plan(SECTION, plan)

    if not has_login:
        results.append(CheckResult(
            SECTION, "ENVR storage and recording", Status.WARN,
            "Skipped: set UNIFI_PROTECT_USERNAME/PASSWORD (read-only local account) to check disks and recording"))
        return results

    results += run_plan(SECTION, [
        ("ENVR storage", lambda: check_storage(bootstrap().get("nvr", {}), t)),
        ("Recording", lambda: check_recording(bootstrap().get("cameras", []))),
        ("Camera firmware", lambda: check_camera_firmware(bootstrap().get("cameras", []))),
    ])
    return results
