"""UniFi Network checks (controller on the Cloud Key).

Each check_* function is pure: it takes already-fetched API data and returns a
CheckResult, so it can be unit-tested without a controller.
"""
from __future__ import annotations

import time
from typing import Callable

from ..client import UniFiClient, UniFiError
from ..config import Config, Thresholds
from ..models import CheckResult, Status
from . import run_plan

SECTION = "Network"

# stat/device "state" codes
DEVICE_STATES = {
    0: "disconnected", 1: "connected", 2: "pending adoption", 4: "upgrading",
    5: "provisioning", 6: "heartbeat missed", 7: "adopting", 9: "adoption failed",
    10: "isolated", 11: "isolated",
}


def _name(d: dict) -> str:
    return d.get("name") or d.get("hostname") or d.get("mac", "unknown")


def _pct(v) -> float | None:
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def check_controller(sysinfo: list[dict]) -> CheckResult:
    info = sysinfo[0] if sysinfo else {}
    ver = info.get("version", "unknown")
    details = [f"Version {ver}"]
    if info.get("uptime"):
        details.append(f"Uptime {int(info['uptime']) // 86400} days")
    if info.get("update_available"):
        return CheckResult(SECTION, "Controller", Status.WARN,
                           f"Network application update available (running {ver})", details)
    return CheckResult(SECTION, "Controller", Status.PASS, f"Network application {ver} is up", details)


def check_offline_devices(devices: list[dict]) -> CheckResult:
    bad = [d for d in devices if d.get("state") != 1]
    lines = [f"{_name(d)} ({d.get('model', '?')}): {DEVICE_STATES.get(d.get('state'), 'state ' + str(d.get('state')))}"
             for d in sorted(bad, key=_name)]
    if bad:
        return CheckResult(SECTION, "Device status", Status.FAIL,
                           f"{len(bad)} of {len(devices)} devices not connected", lines)
    return CheckResult(SECTION, "Device status", Status.PASS, f"All {len(devices)} devices connected")


def check_firmware(devices: list[dict]) -> CheckResult:
    up = [d for d in devices if d.get("upgradable")]
    lines = [f"{_name(d)}: {d.get('version', '?')} -> {d.get('upgrade_to_firmware', 'newer')}"
             for d in sorted(up, key=_name)]
    if up:
        return CheckResult(SECTION, "Device firmware", Status.WARN,
                           f"{len(up)} devices have firmware updates waiting", lines)
    return CheckResult(SECTION, "Device firmware", Status.PASS, "All device firmware is current")


def check_device_resources(devices: list[dict], t: Thresholds) -> CheckResult:
    lines = []
    for d in devices:
        if d.get("state") != 1:
            continue
        stats = d.get("system-stats") or {}
        cpu, mem = _pct(stats.get("cpu")), _pct(stats.get("mem"))
        if cpu is not None and cpu >= t.device_cpu_warn:
            lines.append(f"{_name(d)}: CPU {cpu:.0f}%")
        if mem is not None and mem >= t.device_mem_warn:
            lines.append(f"{_name(d)}: memory {mem:.0f}%")
        up = d.get("uptime")
        if isinstance(up, (int, float)) and up < t.recent_restart_hours * 3600:
            lines.append(f"{_name(d)}: restarted {up / 3600:.0f}h ago")
    if lines:
        return CheckResult(SECTION, "Device load and restarts", Status.WARN,
                           f"{len(lines)} item(s) to look at", sorted(lines))
    return CheckResult(SECTION, "Device load and restarts", Status.PASS,
                       "No high CPU/memory and no restarts this week")


def check_wan(health: list[dict], t: Thresholds) -> CheckResult:
    by = {h.get("subsystem"): h for h in health}
    wan, www = by.get("wan", {}), by.get("www", {})
    details = []
    status = Status.PASS
    if wan.get("status") not in (None, "ok"):
        status = Status.FAIL
        details.append(f"WAN status: {wan.get('status')}")
    if www.get("status") not in (None, "ok"):
        status = Status.FAIL
        details.append(f"Internet status: {www.get('status')}")
    lat = www.get("latency")
    if isinstance(lat, (int, float)):
        details.append(f"Latency {lat} ms")
        if lat >= t.wan_latency_warn_ms and status == Status.PASS:
            status = Status.WARN
    drops = www.get("drops")
    if drops:
        details.append(f"Internet drops: {drops}")
        if status == Status.PASS:
            status = Status.WARN
    if www.get("xput_down") is not None:
        details.append(f"Last speed test: {www.get('xput_down'):.0f} down / {www.get('xput_up', 0):.0f} up Mbps")
    if wan.get("wan_ip"):
        details.append(f"WAN IP {wan['wan_ip']} ({wan.get('isp_name', 'ISP')})")
    summary = {Status.PASS: "Internet connection healthy",
               Status.WARN: "Internet connection degraded",
               Status.FAIL: "Internet connection problem"}[status]
    return CheckResult(SECTION, "Internet (WAN)", status, summary, details)


def check_subsystems(health: list[dict]) -> CheckResult:
    bad = [h for h in health if h.get("subsystem") in ("lan", "wlan", "vpn")
           and h.get("status") not in ("ok", "unknown", None)]
    if bad:
        return CheckResult(SECTION, "LAN / Wi-Fi health", Status.WARN,
                           "Controller reports LAN or Wi-Fi warnings",
                           [f"{h['subsystem']}: {h.get('status')}" for h in bad])
    wlan = next((h for h in health if h.get("subsystem") == "wlan"), {})
    lan = next((h for h in health if h.get("subsystem") == "lan"), {})
    details = []
    if wlan:
        details.append(f"Wi-Fi: {wlan.get('num_ap', '?')} APs, {wlan.get('num_user', 0)} clients")
    if lan:
        details.append(f"LAN: {lan.get('num_sw', '?')} switches, {lan.get('num_user', 0)} wired clients")
    return CheckResult(SECTION, "LAN / Wi-Fi health", Status.PASS, "LAN and Wi-Fi report OK", details)


def check_alarms(alarms: list[dict], t: Thresholds, now: float | None = None) -> CheckResult:
    now = now or time.time()
    cutoff = (now - t.lookback_days * 86400) * 1000
    recent = [a for a in alarms if not a.get("archived") and a.get("time", 0) >= cutoff]
    if not recent:
        return CheckResult(SECTION, "Alarms", Status.PASS, f"No new alarms in the last {t.lookback_days} days")
    counts: dict[str, int] = {}
    for a in recent:
        msg = a.get("msg") or a.get("key", "alarm")
        counts[msg] = counts.get(msg, 0) + 1
    lines = [f"{n}x {m}" for m, n in sorted(counts.items(), key=lambda kv: -kv[1])][:25]
    return CheckResult(SECTION, "Alarms", Status.WARN, f"{len(recent)} unarchived alarms this week", lines)


def check_backups(backups: list[dict], t: Thresholds, now: float | None = None) -> CheckResult:
    now = now or time.time()
    if not backups:
        return CheckResult(SECTION, "Backups", Status.FAIL, "No auto-backups found on the controller")
    latest = max(backups, key=lambda b: b.get("time", 0))
    age_days = (now - latest.get("time", 0) / 1000) / 86400
    detail = [f"Latest: {latest.get('filename', '?')} ({age_days:.1f} days old)", f"{len(backups)} backups stored"]
    if age_days > t.backup_max_age_days:
        return CheckResult(SECTION, "Backups", Status.FAIL,
                           f"Last backup is {age_days:.0f} days old", detail)
    return CheckResult(SECTION, "Backups", Status.PASS, "Recent auto-backup present", detail)


def check_autobackup_setting(settings: list[dict]) -> CheckResult:
    """Fallback when the account may not list backups: confirm auto-backup is on."""
    sm = next((x for x in settings if x.get("key") == "super_mgmt"), None)
    if sm is None or "autobackup_enabled" not in sm:
        return CheckResult(SECTION, "Backups", Status.WARN,
                           "Couldn't read backup settings with this account (needs an admin to list backups)")
    if not sm.get("autobackup_enabled"):
        return CheckResult(SECTION, "Backups", Status.FAIL, "Auto-backup is turned OFF on the controller")
    details = []
    if sm.get("autobackup_cron_expr"):
        details.append(f"Schedule (cron): {sm['autobackup_cron_expr']}")
    if sm.get("autobackup_max_files"):
        details.append(f"Keeps {sm['autobackup_max_files']} backups")
    details.append("Backup file dates need an admin account to read")
    return CheckResult(SECTION, "Backups", Status.PASS, "Auto-backup is turned on", details)


def _is_http(e: Exception, *codes: int) -> bool:
    return any(f"HTTP {c}" in str(e) for c in codes)


def alarms_check(c: UniFiClient, base: str, t: Thresholds) -> CheckResult:
    # The classic alarm list was moved/removed in newer Network versions.
    for path in (f"{base}/stat/alarm", f"{base}/list/alarm"):
        try:
            return check_alarms(c.get(path) or [], t)
        except UniFiError as e:
            if not _is_http(e, 404):
                raise
    return CheckResult(SECTION, "Alarms", Status.WARN,
                       "Alarm list isn't available through this Network version's API; check the Network app's notifications")


def backups_check(c: UniFiClient, base: str, t: Thresholds) -> CheckResult:
    try:
        return check_backups(c.post(f"{base}/cmd/backup", {"cmd": "list-backups"}) or [], t)
    except UniFiError as e:
        if not _is_http(e, 401, 403, 404):
            raise
    return check_autobackup_setting(c.get(f"{base}/get/setting") or [])


def check_clients(clients: list[dict]) -> CheckResult:
    wired = sum(1 for c in clients if c.get("is_wired"))
    return CheckResult(SECTION, "Clients", Status.PASS, f"{len(clients)} clients online",
                       [f"{wired} wired, {len(clients) - wired} wireless"])


def run(cfg: Config) -> list[CheckResult]:
    if not cfg.network_url:
        return [CheckResult(SECTION, "Configuration", Status.ERROR, "UNIFI_NETWORK_URL is not set")]
    use_login = bool(cfg.network_username and cfg.network_password)
    if not cfg.network_api_key and not use_login:
        return [CheckResult(SECTION, "Configuration", Status.ERROR,
                            "Set UNIFI_NETWORK_API_KEY, or UNIFI_NETWORK_USERNAME and UNIFI_NETWORK_PASSWORD")]
    try:
        c = UniFiClient(cfg.network_url, cfg.network_api_key, cfg.verify_ssl, cfg.timeout)
        if use_login and not cfg.network_api_key:
            c.login(cfg.network_username, cfg.network_password)
    except UniFiError as e:
        return [CheckResult(SECTION, "Sign-in", Status.ERROR, str(e))]

    base = f"/proxy/network/api/s/{cfg.network_site}"
    t = cfg.thresholds

    # Some Network versions only accept API keys on the official Integration
    # API, not the classic endpoints. Probe once: fall back to the local
    # account if one is configured, otherwise to the Integration API.
    if cfg.network_api_key:
        try:
            c.get(f"{base}/stat/sysinfo")
        except UniFiError as e:
            if "HTTP 401" in str(e) or "HTTP 403" in str(e):
                if not use_login:
                    return run_integration(c, cfg)
                try:
                    c.session.headers.pop("X-API-KEY", None)
                    c.login(cfg.network_username, cfg.network_password)
                except UniFiError as e2:
                    return [CheckResult(SECTION, "Sign-in", Status.ERROR, str(e2))]

    cache: dict[str, object] = {}

    def fetch(key: str, fn: Callable[[], object]):
        if key not in cache:
            cache[key] = fn()
        return cache[key]

    devices = lambda: fetch("dev", lambda: c.get(f"{base}/stat/device"))
    health = lambda: fetch("health", lambda: c.get(f"{base}/stat/health"))

    plan: list[tuple[str, Callable[[], CheckResult]]] = [
        ("Controller", lambda: check_controller(c.get(f"{base}/stat/sysinfo"))),
        ("Device status", lambda: check_offline_devices(devices())),
        ("Device firmware", lambda: check_firmware(devices())),
        ("Device load and restarts", lambda: check_device_resources(devices(), t)),
        ("Internet (WAN)", lambda: check_wan(health(), t)),
        ("LAN / Wi-Fi health", lambda: check_subsystems(health())),
        ("Alarms", lambda: alarms_check(c, base, t)),
        ("Backups", lambda: backups_check(c, base, t)),
        ("Clients", lambda: check_clients(c.get(f"{base}/stat/sta"))),
    ]
    return run_plan(SECTION, plan)


# ---------------------------------------------------------------------------
# Official Integration API (/proxy/network/integration/v1). Used when the API
# key isn't accepted on the classic endpoints. Integration devices are mapped
# to the classic shape so the same check_* functions apply.

INT = "/proxy/network/integration/v1"
INT_STATE = {"ONLINE": 1, "OFFLINE": 0, "PENDING_ADOPTION": 2, "UPDATING": 4,
             "GETTING_READY": 5, "CONNECTION_INTERRUPTED": 6, "ADOPTING": 7,
             "ISOLATED": 10}


def _from_integration(d: dict, stats: dict | None) -> dict:
    stats = stats or {}
    out = {
        "name": d.get("name"), "mac": d.get("macAddress"), "model": d.get("model"),
        "state": INT_STATE.get(str(d.get("state", "")).upper(), 99),
        "version": d.get("firmwareVersion"),
        "upgradable": bool(d.get("firmwareUpdatable")),
        "system-stats": {"cpu": stats.get("cpuUtilizationPct"), "mem": stats.get("memoryUtilizationPct")},
    }
    if stats.get("uptimeSec") is not None:
        out["uptime"] = stats["uptimeSec"]
    return out


def run_integration(c: UniFiClient, cfg: Config) -> list[CheckResult]:
    t = cfg.thresholds
    cache: dict = {}

    def site_id() -> str:
        if "site" not in cache:
            sites = c.get_paged(f"{INT}/sites")
            want = cfg.network_site.lower()
            match = next((s for s in sites if str(s.get("internalReference", "")).lower() == want
                          or str(s.get("name", "")).lower() == want), None) or (sites[0] if sites else None)
            if not match:
                raise UniFiError("no sites returned by the Integration API")
            cache["site"] = match["id"]
        return cache["site"]

    def devices() -> list[dict]:
        if "dev" not in cache:
            sid = site_id()
            out = []
            for d in c.get_paged(f"{INT}/sites/{sid}/devices"):
                stats = None
                if str(d.get("state", "")).upper() == "ONLINE":
                    try:
                        stats = c.get(f"{INT}/sites/{sid}/devices/{d['id']}/statistics/latest")
                    except UniFiError:
                        stats = None
                out.append(_from_integration(d, stats))
            cache["dev"] = out
        return cache["dev"]

    try:
        info = c.get(f"{INT}/info") or {}
    except UniFiError as e:
        return [CheckResult(SECTION, "Sign-in", Status.ERROR,
                            f"The Cloud Key rejected the API key on both APIs ({e}). "
                            "Check the key in .env, or create a new one.")]

    def controller() -> CheckResult:
        ver = info.get("applicationVersion", "unknown")
        return CheckResult(SECTION, "Controller", Status.PASS, f"Network application {ver} is up")

    def clients() -> CheckResult:
        cl = c.get_paged(f"{INT}/sites/{site_id()}/clients")
        wired = sum(1 for x in cl if str(x.get("type", "")).upper() == "WIRED")
        return CheckResult(SECTION, "Clients", Status.PASS, f"{len(cl)} clients online",
                           [f"{wired} wired, {len(cl) - wired} wireless"])

    results = run_plan(SECTION, [
        ("Controller", controller),
        ("Device status", lambda: check_offline_devices(devices())),
        ("Device firmware", lambda: check_firmware(devices())),
        ("Device load and restarts", lambda: check_device_resources(devices(), t)),
        ("Clients", clients),
    ])
    results.append(CheckResult(
        SECTION, "Internet, alarms and backups", Status.WARN,
        "Skipped: this Network version's API key can't read these. Add UNIFI_NETWORK_USERNAME/PASSWORD "
        "(local View Only admin) to include them."))
    return results
