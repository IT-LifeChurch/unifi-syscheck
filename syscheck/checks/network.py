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
    if wan.get("wan_ip"):
        details.append(f"WAN IP {wan['wan_ip']} ({wan.get('isp_name', 'ISP')})")
    summary = {Status.PASS: "Internet connection healthy",
               Status.WARN: "Internet connection degraded",
               Status.FAIL: "Internet connection problem"}[status]
    return CheckResult(SECTION, "Internet (WAN)", status, summary, details)


def check_speedtest(health: list[dict], t: Thresholds, now: float | None = None) -> CheckResult:
    """Reads the gateway's most recent (scheduled) speed test. Never starts one."""
    now = now or time.time()
    www = next((h for h in health if h.get("subsystem") == "www"), {})
    down, up, last = www.get("xput_down"), www.get("xput_up"), www.get("speedtest_lastrun")
    if down is None or not last:
        return CheckResult(SECTION, "Internet speed test", Status.WARN,
                           "No speed test results found",
                           ["Turn on scheduled speed tests in the Network app (Settings > Internet)"])
    age_days = (now - float(last)) / 86400
    details = [f"{down:.0f} Mbps down / {(up or 0):.0f} Mbps up"
               + (f", ping {www['speedtest_ping']} ms" if www.get("speedtest_ping") is not None else ""),
               f"Run {age_days:.1f} days ago"]
    status = Status.PASS
    if t.min_down_mbps and down < t.min_down_mbps:
        status = Status.WARN
        details.append(f"Download below expected {t.min_down_mbps} Mbps")
    if t.min_up_mbps and (up or 0) < t.min_up_mbps:
        status = Status.WARN
        details.append(f"Upload below expected {t.min_up_mbps} Mbps")
    if age_days > t.speedtest_max_age_days:
        status = Status.WARN
        details.append("Result is old; check the speed test schedule")
    summary = f"{down:.0f} down / {(up or 0):.0f} up Mbps" if status == Status.PASS else "Speed test needs attention"
    return CheckResult(SECTION, "Internet speed test", status, summary, details)


def check_links(devices: list[dict], t: Thresholds) -> CheckResult:
    """Per-device connection quality: uplink speed, duplex, port errors, PoE, AP experience."""
    lines: list[str] = []
    slow_ports = 0
    for d in devices:
        if d.get("state") != 1:
            continue
        name = _name(d)
        up = d.get("uplink") or {}
        if up.get("type") == "wireless":
            lines.append(f"{name}: connected by wireless mesh, not cable")
        elif isinstance(up.get("speed"), (int, float)) and 0 < up["speed"] < 1000:
            lines.append(f"{name}: uplink only {up['speed']} Mbps (expected 1 Gbps or more; check cable/port)")
        if up.get("full_duplex") is False:
            lines.append(f"{name}: uplink is half duplex")
        for p in d.get("port_table") or []:
            if not p.get("up"):
                if p.get("poe_enable") and p.get("poe_good") is False:
                    lines.append(f"{name} port {p.get('port_idx')}: PoE fault")
                continue
            pname = f"{name} port {p.get('port_idx')}" + (f" ({p['name']})" if p.get("name") and not str(p["name"]).startswith("Port ") else "")
            errs = (p.get("rx_errors") or 0) + (p.get("tx_errors") or 0)
            if errs >= t.port_error_warn:
                lines.append(f"{pname}: {errs:,} errors (possible bad cable)")
            if p.get("full_duplex") is False:
                lines.append(f"{pname}: half duplex at {p.get('speed')} Mbps")
            if p.get("is_uplink") and isinstance(p.get("speed"), (int, float)) and 0 < p["speed"] < 1000:
                lines.append(f"{pname}: uplink port only {p['speed']} Mbps")
            if isinstance(p.get("speed"), (int, float)) and 0 < p["speed"] < 1000:
                slow_ports += 1
            if p.get("poe_enable") and p.get("poe_good") is False:
                lines.append(f"{pname}: PoE fault")
        sat = d.get("satisfaction")
        if d.get("type") == "uap" and isinstance(sat, (int, float)) and 0 <= sat < t.ap_satisfaction_warn:
            lines.append(f"{name}: Wi-Fi experience {sat:.0f}% (weak signal or interference)")
    info = [f"{slow_ports} active ports running below 1 Gbps (normal for printers, phones and some cameras)"] if slow_ports else []
    if lines:
        return CheckResult(SECTION, "Device connections", Status.WARN,
                           f"{len(lines)} connection issue(s) found", sorted(set(lines)) + info)
    return CheckResult(SECTION, "Device connections", Status.PASS,
                       "All uplinks at full speed, no port errors or PoE faults", info)


def _fmt_speed(mbps) -> str:
    if not isinstance(mbps, (int, float)) or mbps <= 0:
        return "?"
    return f"{mbps / 1000:g} Gbps" if mbps >= 1000 else f"{mbps:g} Mbps"


def check_link_map(devices: list[dict]) -> CheckResult:
    """Every UniFi device's link to its upstream switch, and its slowest link back to the gateway."""
    by_mac = {str(d.get("mac", "")).lower(): d for d in devices if d.get("mac")}

    def uplink(d):
        return d.get("uplink") or {}

    def parent(d):
        return by_mac.get(str(uplink(d).get("uplink_mac", "")).lower())

    lines, slow = [], []
    for d in sorted(devices, key=_name):
        if d.get("state") != 1:
            continue
        up = uplink(d)
        par = parent(d)
        if not up or (par is None and not up.get("uplink_device_name")):
            if d.get("type") in ("ugw", "udm", "uxg") or not up:
                continue  # the gateway itself, or no uplink info
        speed = up.get("speed")
        via = "wireless mesh" if up.get("type") == "wireless" else _fmt_speed(speed)
        pname = _name(par) if par else up.get("uplink_device_name", "upstream device")
        port = up.get("uplink_remote_port")
        line = f"{_name(d)} -> {pname}" + (f" port {port}" if port else "") + f": {via}"
        max_speed = up.get("max_speed")
        if isinstance(speed, (int, float)) and isinstance(max_speed, (int, float)) and 0 < speed < max_speed:
            line += f" (capable of {_fmt_speed(max_speed)})"
            slow.append(_name(d))
        # Walk to the gateway and find the slowest hop.
        hops, cur, seen, bottleneck = 0, d, set(), None
        while cur is not None and id(cur) not in seen and hops < 15:
            seen.add(id(cur))
            sp = uplink(cur).get("speed")
            if isinstance(sp, (int, float)) and sp > 0:
                bottleneck = sp if bottleneck is None else min(bottleneck, sp)
            cur = parent(cur)
            if cur is not None:
                hops += 1
        if hops > 1 and bottleneck:
            line += f"; slowest link to gateway {_fmt_speed(bottleneck)} over {hops} hops"
        lines.append(line)
    if slow:
        return CheckResult(SECTION, "Link speeds", Status.WARN,
                           f"{len(slow)} device(s) linked below their top speed", lines)
    return CheckResult(SECTION, "Link speeds", Status.PASS,
                       f"{len(lines)} device links listed; all at their expected speed", lines)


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
        ("Internet speed test", lambda: check_speedtest(health(), t)),
        ("Device connections", lambda: check_links(devices(), t)),
        ("Link speeds", lambda: check_link_map(devices())),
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
