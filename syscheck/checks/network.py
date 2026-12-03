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


def check_speedtest_history(rows: list[dict], t: Thresholds, tz: str = "America/Los_Angeles",
                            now: float | None = None) -> CheckResult:
    """Last 7 days of the gateway's automatic speed tests, one line per test, with trend flags."""
    from datetime import datetime
    from statistics import median
    from zoneinfo import ZoneInfo

    now = now or time.time()
    zone = ZoneInfo(tz)
    tests = sorted((r for r in rows if r.get("xput_download") is not None and r.get("time")),
                   key=lambda r: r["time"])
    if not tests:
        return CheckResult(SECTION, "Speed tests (last 7 days)", Status.WARN,
                           "No automatic speed tests found in the last 7 days",
                           ["Turn on the daily scheduled speed test in the Network app (Settings > Internet)"])
    downs = [float(r["xput_download"]) for r in tests]
    ups = [float(r.get("xput_upload") or 0) for r in tests]
    med_down, med_up = median(downs), median(ups)
    lines, flagged = [], 0
    for r, dn, up in zip(tests, downs, ups):
        when = datetime.fromtimestamp(r["time"] / 1000, zone).strftime("%a %b %-d %-I:%M %p")
        ping = f", ping {r['latency']:.0f} ms" if isinstance(r.get("latency"), (int, float)) else ""
        notes = []
        if dn < 0.5 * med_down or (t.min_down_mbps and dn < t.min_down_mbps):
            notes.append("slow download")
        if up < 0.5 * med_up or (t.min_up_mbps and up < t.min_up_mbps):
            notes.append("slow upload")
        if isinstance(r.get("latency"), (int, float)) and r["latency"] >= t.wan_latency_warn_ms:
            notes.append("high ping")
        if notes:
            flagged += 1
        lines.append(f"{when}: {dn:.0f} down / {up:.0f} up Mbps{ping}" + (f"  ⚠️ {', '.join(notes)}" if notes else ""))
    days_with_tests = {datetime.fromtimestamp(r["time"] / 1000, zone).date() for r in tests}
    missing = 7 - len(days_with_tests)
    lines.append(f"Average {sum(downs) / len(downs):.0f} down / {sum(ups) / len(ups):.0f} up Mbps; "
                 f"lowest {min(downs):.0f} / {min(ups):.0f}; {len(tests)} tests on {len(days_with_tests)} of 7 days")
    status = Status.PASS
    summary = f"{len(tests)} tests, avg {sum(downs) / len(downs):.0f} down / {sum(ups) / len(ups):.0f} up Mbps, consistent"
    if flagged >= 2:
        status = Status.WARN
        summary = f"{flagged} of {len(tests)} tests were slow or high-ping (possible recurring ISP issue)"
    elif flagged == 1:
        status = Status.WARN
        summary = "1 slow test this week (one-off)"
    if missing >= 2:
        status = Status.WARN
        lines.append(f"{missing} days had no speed test; check the schedule")
    return CheckResult(SECTION, "Speed tests (last 7 days)", status, summary, lines)


def speedtest_history_check(c: UniFiClient, base: str, cfg: Config) -> CheckResult:
    now = time.time()
    try:
        rows = c.post(f"{base}/stat/report/archive.speedtest", {
            "attrs": ["xput_download", "xput_upload", "latency", "time"],
            "start": int((now - 7 * 86400) * 1000), "end": int(now * 1000)}) or []
    except UniFiError as e:
        if not _is_http(e, 401, 403, 404):
            raise
        return CheckResult(SECTION, "Speed tests (last 7 days)", Status.WARN,
                           "Speed test history isn't readable with this account or Network version", [str(e)])
    return check_speedtest_history(rows, cfg.thresholds, cfg.timezone, now)


def _port_errors(p: dict, t: Thresholds) -> tuple[int, float | None, bool]:
    """(errors, error % of packets or None, is it a problem). The counters are totals since
    the device last restarted, so a busy 10 Gbps link can pile up thousands of harmless
    errors; only flag them when they're also a real share of the traffic."""
    errs = (p.get("rx_errors") or 0) + (p.get("tx_errors") or 0)
    pkts = (p.get("rx_packets") or 0) + (p.get("tx_packets") or 0)
    if not pkts:  # some gateways only report bytes; assume full-size 1500-byte packets
        pkts = ((p.get("rx_bytes") or 0) + (p.get("tx_bytes") or 0)) // 1500
    rate = errs * 100 / pkts if pkts else None
    bad = errs >= t.port_error_warn and (rate is None or rate >= t.port_error_rate_warn)
    return errs, rate, bad


def _fmt_rate(rate: float | None) -> str:
    if rate is None:
        return ""
    return f" ({rate:.2g}% of traffic)" if rate >= 0.001 else " (under 0.001% of traffic)"


def check_links(devices: list[dict], t: Thresholds) -> CheckResult:
    """Per-device connection quality: duplex, port errors, PoE, AP experience."""
    lines: list[str] = []
    for d in devices:
        if d.get("state") != 1:
            continue
        name = _name(d)
        up = d.get("uplink") or {}
        if up.get("full_duplex") is False:
            lines.append(f"{name}: uplink is half duplex")
        for p in d.get("port_table") or []:
            if not p.get("up"):
                if p.get("poe_enable") and p.get("poe_good") is False:
                    lines.append(f"{name} port {p.get('port_idx')}: PoE fault")
                continue
            pname = f"{name} port {p.get('port_idx')}" + (f" ({p['name']})" if p.get("name") and not str(p["name"]).startswith("Port ") else "")
            errs, rate, bad = _port_errors(p, t)
            if bad:
                lines.append(f"{pname}: {errs:,} errors{_fmt_rate(rate)} (possible bad cable)")
            if p.get("full_duplex") is False:
                lines.append(f"{pname}: half duplex at {p.get('speed')} Mbps")
            if p.get("poe_enable") and p.get("poe_good") is False:
                lines.append(f"{pname}: PoE fault")
        sat = d.get("satisfaction")
        if d.get("type") == "uap" and isinstance(sat, (int, float)) and 0 <= sat < t.ap_satisfaction_warn:
            lines.append(f"{name}: Wi-Fi experience {sat:.0f}% (weak signal or interference)")
    if lines:
        return CheckResult(SECTION, "Device connections", Status.WARN,
                           f"{len(lines)} connection issue(s) found", sorted(set(lines)))
    return CheckResult(SECTION, "Device connections", Status.PASS,
                       "No port errors, duplex problems or PoE faults")


def _fmt_speed(mbps) -> str:
    if not isinstance(mbps, (int, float)) or mbps <= 0:
        return "?"
    return f"{mbps / 1000:g} Gbps" if mbps >= 1000 else f"{mbps:g} Mbps"


def _parent_finder(devices: list[dict]):
    """Return f(device) -> upstream device. Matches the uplink MAC against every MAC a
    device reports (gateways have several), then falls back to the upstream name."""
    by_mac: dict[str, dict] = {}
    for d in devices:
        macs = [d.get("mac")] + [e.get("mac") for e in d.get("ethernet_table") or []]
        macs += [d.get("lan_mac"), (d.get("config_network") or {}).get("mac")]
        for m in macs:
            if m:
                by_mac.setdefault(str(m).lower(), d)
    by_name = {_norm(_name(d)): d for d in devices}

    def parent(d: dict) -> dict | None:
        up = d.get("uplink") or {}
        p = by_mac.get(str(up.get("uplink_mac", "")).lower())
        if p is None and up.get("uplink_device_name"):
            p = by_name.get(_norm(up["uplink_device_name"]))
        return p if p is not d else None
    return parent


def _is_sfp(p: dict) -> bool:
    return "SFP" in str(p.get("media", "")).upper() or bool(p.get("sfp_found"))


def check_link_map(devices: list[dict], t: Thresholds) -> CheckResult:
    """Speed rules for infrastructure (clients excluded):
    - every UniFi device's path back to the gateway is at least t.link_min_mbps
    - every active SFP/SFP+ port runs at t.sfp_min_mbps
    Lists only the links that break a rule."""
    uplink = lambda d: d.get("uplink") or {}
    parent = _parent_finder(devices)
    problems: list[str] = []
    checked_devices = checked_sfp = 0

    for d in sorted(devices, key=_name):
        if d.get("state") != 1:
            continue
        name = _name(d)
        up = uplink(d)
        if up:
            checked_devices += 1
            if up.get("type") == "wireless":
                problems.append(f"{name}: connected by wireless mesh instead of cable")
            sp = up.get("speed")
            if isinstance(sp, (int, float)) and 0 < sp < t.link_min_mbps:
                par = parent(d)
                where = (f" to {_name(par)}" if par else "") + (f" port {up['uplink_remote_port']}" if up.get("uplink_remote_port") else "")
                problems.append(f"{name}: uplink{where} at {_fmt_speed(sp)} (needs {_fmt_speed(t.link_min_mbps)}+)")
            # slowest hop further up the chain
            cur, seen, hop_problem = parent(d), set(), None
            while cur is not None and id(cur) not in seen:
                seen.add(id(cur))
                hs = uplink(cur).get("speed")
                if isinstance(hs, (int, float)) and 0 < hs < t.link_min_mbps:
                    hop_problem = _name(cur)
                cur = parent(cur)
            if hop_problem:
                problems.append(f"{name}: path to gateway limited by slow uplink at {hop_problem}")
        for p in d.get("port_table") or []:
            if not (p.get("up") and _is_sfp(p)):
                continue
            checked_sfp += 1
            sp = p.get("speed")
            if isinstance(sp, (int, float)) and 0 < sp < t.sfp_min_mbps:
                label = f" ({p['name']})" if p.get("name") and not str(p["name"]).lower().startswith(("port ", "sfp")) else ""
                problems.append(f"{name} port {p.get('port_idx')}{label}: SFP at {_fmt_speed(sp)} (needs {_fmt_speed(t.sfp_min_mbps)})")

    summary_ok = (f"All {checked_devices} device uplinks at {_fmt_speed(t.link_min_mbps)}+ and "
                  f"all {checked_sfp} active SFP ports at {_fmt_speed(t.sfp_min_mbps)}")
    if problems:
        return CheckResult(SECTION, "Link speeds", Status.FAIL,
                           f"{len(problems)} link(s) below required speed", problems)
    return CheckResult(SECTION, "Link speeds", Status.PASS, summary_ok)


def _norm(x: str) -> str:
    return "".join(ch for ch in str(x).lower() if ch.isalnum())


def find_device(devices: list[dict], wanted: str) -> dict | None:
    """Exact name match first (ignoring case/punctuation), then a unique partial match."""
    w = _norm(wanted)
    exact = [d for d in devices if _norm(_name(d)) == w]
    if exact:
        return exact[0]
    partial = [d for d in devices if w and w in _norm(_name(d))]
    return partial[0] if len(partial) == 1 else None


def _same_name(a: str, b: str) -> bool:
    from difflib import SequenceMatcher
    na, nb = _norm(a), _norm(b)
    return na == nb or SequenceMatcher(None, na, nb).ratio() >= 0.85


def check_route(devices: list[dict], spec: str, t: Thresholds) -> CheckResult:
    """Hop-by-hop path from the gateway down to one named device.
    spec is either a device name, or the expected path "Gateway Pro > Main-Aggregation > Main FOH-24";
    with a path, the route also fails if the live path differs (e.g. a cable moved or a failover)."""
    expected = [x.strip() for x in str(spec).split(">") if x.strip()]
    target = expected[-1] if expected else str(spec)
    if len(expected) < 2:
        expected = []
    name = f"Route: gateway -> {target}"
    parent_of = _parent_finder(devices)
    dev = find_device(devices, target)
    if dev is None:
        close = sorted(_name(d) for d in devices if any(tok in _norm(_name(d)) for tok in
                                                         [_norm(x) for x in str(target).split() if len(x) > 2]))
        return CheckResult(SECTION, name, Status.WARN, f'No device named "{target}" found',
                           [f"Did you mean: {', '.join(close[:8])}"] if close else [])
    # Build chain device -> ... -> gateway, then reverse.
    chain, cur, seen = [], dev, set()
    while cur is not None and id(cur) not in seen and len(chain) < 15:
        seen.add(id(cur))
        chain.append(cur)
        cur = parent_of(cur)
    chain.reverse()
    hops, status = [], Status.PASS
    for parent, child in zip(chain, chain[1:]):
        up = child.get("uplink") or {}
        pport_idx = up.get("uplink_remote_port")
        pport = next((p for p in parent.get("port_table") or [] if p.get("port_idx") == pport_idx), {})
        speed = up.get("speed") or pport.get("speed")
        media = pport.get("media") or up.get("media") or ""
        errs, rate, errs_bad = _port_errors(pport, t)
        need = t.sfp_min_mbps if _is_sfp(pport) else t.link_min_mbps
        flags = []
        if child.get("state") != 1:
            flags.append("DEVICE OFFLINE")
        if up.get("type") == "wireless":
            flags.append("wireless mesh, not cable")
        elif isinstance(speed, (int, float)) and 0 < speed < need:
            flags.append(f"below required {_fmt_speed(need)}")
        if up.get("full_duplex") is False or pport.get("full_duplex") is False:
            flags.append("half duplex")
        if errs_bad:
            flags.append(f"{errs:,} port errors{_fmt_rate(rate)}")
        if flags:
            status = Status.FAIL
        left = f"{_name(parent)}" + (f" port {pport_idx}" if pport_idx else "")
        right = f"{_name(child)}" + (f" port {up['port_idx']}" if up.get("port_idx") else "")
        hop = f"{left} -> {right}: {_fmt_speed(speed)}" + (f" {media}" if media else "")
        hop += f", {errs:,} errors{_fmt_rate(rate)}" if errs else ", no errors"
        hop += (" ❌ " + "; ".join(flags)) if flags else " ✅"
        hops.append(hop)
    if chain and chain[0].get("type") not in ("ugw", "udm", "uxg") and not chain[0].get("uplink", {}).get("type") == "wire_gateway":
        top = chain[0]
        if (top.get("uplink") or {}).get("uplink_mac"):
            status = Status.WARN if status == Status.PASS else status
            hops.insert(0, f"(path above {_name(top)} could not be traced)")
    if not hops:
        return CheckResult(SECTION, name, Status.WARN, f"No uplink path found for {_name(dev)}")
    if expected:
        actual = [_name(d) for d in chain]
        if len(actual) != len(expected) or not all(_same_name(a, e) for a, e in zip(actual, expected)):
            status = Status.FAIL
            hops.insert(0, "Path changed ❌ expected " + " > ".join(expected) + "; actual " + " > ".join(actual))
    slowest = min((s for s in ((c.get("uplink") or {}).get("speed") for c in chain[1:])
                   if isinstance(s, (int, float)) and s > 0), default=None)
    summary = (f"{len(chain) - 1} hop(s), slowest {_fmt_speed(slowest)}, all OK" if status == Status.PASS
               else f"{len(chain) - 1} hop(s): problem on the route")
    return CheckResult(SECTION, name, status, summary, hops,
                       data={"target": _name(dev), "hops": len(chain) - 1, "slowest_mbps": slowest})


def _subsystem_reason(h: dict) -> str | None:
    """Why the controller flagged a subsystem, or None if the flag can be ignored."""
    sub, st = h.get("subsystem"), h.get("status")
    if sub == "vpn":
        if not (h.get("remote_user_enabled") or h.get("site_to_site_enabled")):
            return None  # no VPN is set up; the controller still reports "error"
        return f"vpn: {st} (a configured VPN is down or not connecting)"
    if sub in ("lan", "wlan"):
        kind = "switch(es)" if sub == "lan" else "access point(s)"
        off = h.get("num_disconnected") or 0
        pend = h.get("num_pending") or 0
        why = []
        if off:
            why.append(f"{off} {kind} disconnected (see Device status)")
        if pend:
            why.append(f"{pend} waiting to be adopted")
        return f"{sub}: {st}" + (f" because {', '.join(why)}" if why else "")
    return f"{sub}: {st}"


def check_subsystems(health: list[dict]) -> CheckResult:
    flagged = [h for h in health if h.get("subsystem") in ("lan", "wlan", "vpn")
               and h.get("status") not in ("ok", "unknown", None)]
    reasons = [r for r in (_subsystem_reason(h) for h in flagged) if r]
    if reasons:
        return CheckResult(SECTION, "LAN / Wi-Fi health", Status.WARN,
                           "Controller reports LAN, Wi-Fi or VPN warnings", reasons)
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
            if not _is_http(e, 400, 403, 404):
                raise
    # Network 11 replaced alarms with the System Log, which this API doesn't expose.
    # Not a problem with the network, so don't put it under "Needs attention".
    return CheckResult(SECTION, "Alarms", Status.PASS,
                       "Skipped: Network 11 shows alarms in the app's System Log instead of this API")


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
        ("Speed tests (last 7 days)", lambda: speedtest_history_check(c, base, cfg)),
        ("Device connections", lambda: check_links(devices(), t)),
        ("Link speeds", lambda: check_link_map(devices(), t)),
        *[(f"Route: gateway -> {r.split('>')[-1].strip()}", (lambda r=r: check_route(devices(), r, t)))
          for r in cfg.routes],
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


def debug_routes(cfg: Config) -> str:
    """Raw, non-secret uplink fields for every device, to diagnose route traces."""
    c = UniFiClient(cfg.network_url, cfg.network_api_key, cfg.verify_ssl, cfg.timeout)
    if cfg.network_username and cfg.network_password:
        c.session.headers.pop("X-API-KEY", None)
        c.login(cfg.network_username, cfg.network_password)
    devices = c.get(f"/proxy/network/api/s/{cfg.network_site}/stat/device")
    parent = _parent_finder(devices)
    keys = ("type", "uplink_mac", "uplink_device_name", "uplink_remote_port", "port_idx",
            "speed", "max_speed", "full_duplex", "media", "up")
    out = []
    for d in sorted(devices, key=_name):
        up = d.get("uplink") or {}
        p = parent(d)
        out.append(f"{_name(d)} [{d.get('type')}, state {d.get('state')}, mac {d.get('mac')}]"
                   f" -> parent: {_name(p) if p else 'NOT FOUND'}")
        out.append("    uplink: " + ", ".join(f"{k}={up.get(k)!r}" for k in keys if k in up))
        if p:
            pp = next((x for x in p.get("port_table") or [] if x.get("port_idx") == up.get("uplink_remote_port")), None)
            if pp:
                out.append("    parent port: " + ", ".join(f"{k}={pp.get(k)!r}" for k in
                                                         ("port_idx", "name", "up", "speed", "media", "full_duplex",
                                                          "rx_errors", "tx_errors")))
    out.append("")
    out += [f"ROUTE {r}" for r in cfg.routes]
    for r in cfg.routes:
        res = check_route(devices, r, cfg.thresholds)
        out.append(f"{res.status.value.upper()}: {res.name}: {res.summary}")
        out += [f"    {d}" for d in res.details]
    return "\n".join(out)
