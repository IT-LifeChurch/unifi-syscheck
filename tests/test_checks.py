import time
from datetime import datetime
from zoneinfo import ZoneInfo

from syscheck.checks import network as n, protect as p
from syscheck.config import Thresholds, Config
from syscheck.models import Status, CheckResult
from syscheck.report import Report
from syscheck.schedule import next_run

T = Thresholds()
NOW = time.time()


def test_offline_devices():
    devs = [{"name": "AP-1", "state": 1}, {"name": "SW-2", "state": 0, "model": "USW24"}]
    r = n.check_offline_devices(devs)
    assert r.status == Status.FAIL and "1 of 2" in r.summary and "SW-2" in r.details[0]
    assert n.check_offline_devices(devs[:1]).status == Status.PASS


def test_firmware():
    r = n.check_firmware([{"name": "a", "upgradable": True, "version": "1", "upgrade_to_firmware": "2"}])
    assert r.status == Status.WARN and "1 -> 2" in r.details[0]


def test_device_resources():
    devs = [{"name": "sw", "state": 1, "uptime": 3600, "system-stats": {"cpu": "95", "mem": "40"}}]
    r = n.check_device_resources(devs, T)
    assert r.status == Status.WARN and len(r.details) == 2


def test_wan():
    ok = [{"subsystem": "wan", "status": "ok"}, {"subsystem": "www", "status": "ok", "latency": 10}]
    assert n.check_wan(ok, T).status == Status.PASS
    down = [{"subsystem": "wan", "status": "error"}, {"subsystem": "www", "status": "error"}]
    assert n.check_wan(down, T).status == Status.FAIL
    slow = [{"subsystem": "www", "status": "ok", "latency": 200}]
    assert n.check_wan(slow, T).status == Status.WARN


def test_alarms_window():
    alarms = [{"time": (NOW - 86400) * 1000, "msg": "Rogue AP"},
              {"time": (NOW - 30 * 86400) * 1000, "msg": "old"},
              {"time": NOW * 1000, "msg": "x", "archived": True}]
    r = n.check_alarms(alarms, T, NOW)
    assert r.status == Status.WARN and r.details == ["1x Rogue AP"]


def test_backups():
    assert n.check_backups([], T, NOW).status == Status.FAIL
    fresh = [{"time": (NOW - 86400) * 1000, "filename": "a.unf"}]
    assert n.check_backups(fresh, T, NOW).status == Status.PASS
    stale = [{"time": (NOW - 20 * 86400) * 1000, "filename": "a.unf"}]
    assert n.check_backups(stale, T, NOW).status == Status.FAIL


def test_cameras_and_sensors():
    cams = [{"name": "Lobby", "state": "CONNECTED"}, {"name": "Lot", "state": "DISCONNECTED"}]
    assert p.check_cameras(cams).status == Status.FAIL
    sensors = [{"name": "Door", "state": "CONNECTED", "batteryStatus": {"percentage": 10, "isLow": False}}]
    r = p.check_sensors(sensors, T)
    assert r.status == Status.WARN and "10%" in r.details[0]


def test_recording_and_storage():
    cams = [{"name": "A", "isConnected": True, "isRecording": False, "recordingSettings": {"mode": "always"}},
            {"name": "B", "isConnected": True, "isRecording": False, "recordingSettings": {"mode": "never"}}]
    r = p.check_recording(cams)
    assert r.status == Status.FAIL and r.details == ["A"]
    nvr = {"systemInfo": {"storage": {"devices": [{"model": "HDD", "size": 8e12, "healthy": "good"},
                                                   {"model": "HDD", "size": 8e12, "healthy": "failed"}]}},
           "storageStats": {"recordingSpace": {"total": 16e12, "used": 8e12}, "capacity": 30 * 86_400_000}}
    assert p.check_storage(nvr, T).status == Status.FAIL


def test_next_run_is_sunday_0530_pacific_across_dst():
    tz = ZoneInfo("America/Los_Angeles")
    # Wednesday Dec 2 2026 -> Sunday Dec 6 2026 05:30 PST
    nr = next_run(datetime(2026, 12, 2, 10, 0, tzinfo=tz), 6, "05:30")
    assert (nr.year, nr.month, nr.day, nr.hour, nr.minute) == (2026, 12, 6, 5, 30)
    assert nr.weekday() == 6
    # Sunday exactly at 05:30 -> next week
    nr2 = next_run(datetime(2026, 12, 6, 5, 30, tzinfo=tz), 6, "05:30")
    assert nr2.day == 13
    # DST start (Mar 8 2027): still 05:30 local, now PDT
    nr3 = next_run(datetime(2027, 3, 5, 12, 0, tzinfo=tz), 6, "05:30")
    assert (nr3.month, nr3.day, nr3.hour) == (3, 7, 5)
    nr4 = next_run(datetime(2027, 3, 10, 12, 0, tzinfo=tz), 6, "05:30")
    assert nr4.utcoffset().total_seconds() == -7 * 3600 and nr4.hour == 5


def test_report_renders():
    rep = Report(datetime(2026, 12, 6, 5, 30, tzinfo=ZoneInfo("America/Los_Angeles")), [
        CheckResult("Network", "Device status", Status.FAIL, "1 of 30 offline", ["SW-2"]),
        CheckResult("Protect", "Cameras online", Status.PASS, "All 55 online"),
    ])
    assert rep.overall == Status.FAIL
    assert "1 problem(s)" in rep.title
    assert "Needs attention" in rep.to_markdown()
    assert "<table" in rep.to_html()
    assert '"overall": "fail"' in rep.to_json()


def test_run_without_config_reports_error():
    r = n.run(Config())
    assert r[0].status == Status.ERROR


def test_autobackup_setting():
    assert n.check_autobackup_setting([{"key": "super_mgmt", "autobackup_enabled": True}]).status == Status.PASS
    assert n.check_autobackup_setting([{"key": "super_mgmt", "autobackup_enabled": False}]).status == Status.FAIL
    assert n.check_autobackup_setting([]).status == Status.WARN


class _C:
    def __init__(self, get=None, post=None):
        self._get, self._post = get or {}, post
    def get(self, path, **kw):
        v = self._get.get(path)
        if isinstance(v, Exception):
            raise v
        if v is None:
            raise n.UniFiError(f"GET {path}: HTTP 404")
        return v
    def post(self, path, json):
        raise self._post


def test_alarms_and_backups_fallbacks():
    b = "/proxy/network/api/s/default"
    r = n.alarms_check(_C(), b, T)
    assert r.status == Status.PASS and r.summary.startswith("Skipped")
    r = n.alarms_check(_C({f"{b}/list/alarm": []}), b, T)
    assert r.status == Status.PASS
    c = _C({f"{b}/get/setting": [{"key": "super_mgmt", "autobackup_enabled": True}]},
           post=n.UniFiError("POST x: HTTP 403 (check the API key and its permissions)"))
    assert n.backups_check(c, b, T).summary == "Auto-backup is turned on"


def test_speedtest():
    h = [{"subsystem": "www", "xput_down": 900.0, "xput_up": 40.0, "speedtest_lastrun": NOW - 86400}]
    assert n.check_speedtest(h, T, NOW).status == Status.PASS
    assert n.check_speedtest([{"subsystem": "www"}], T, NOW).status == Status.WARN
    old = [{"subsystem": "www", "xput_down": 900.0, "xput_up": 40.0, "speedtest_lastrun": NOW - 30 * 86400}]
    assert n.check_speedtest(old, T, NOW).status == Status.WARN
    slow = Thresholds(min_down_mbps=500)
    h2 = [{"subsystem": "www", "xput_down": 100.0, "xput_up": 40.0, "speedtest_lastrun": NOW}]
    assert n.check_speedtest(h2, slow, NOW).status == Status.WARN


def test_links():
    devs = [
        {"name": "Dome AP 1", "type": "uap", "state": 1, "satisfaction": 55,
         "uplink": {"type": "wire", "speed": 1000, "full_duplex": True}},
        {"name": "FOH-24", "type": "usw", "state": 1, "uplink": {"type": "wire", "speed": 10000},
         "port_table": [
             {"port_idx": 3, "up": True, "speed": 1000, "full_duplex": True, "rx_errors": 5000, "tx_errors": 0},
             {"port_idx": 5, "up": False, "poe_enable": True, "poe_good": False},
         ]},
    ]
    r = n.check_links(devs, T)
    text = " ".join(r.details)
    assert r.status == Status.WARN and "5,000 errors" in text and "PoE fault" in text and "55%" in text
    ok = [{"name": "sw", "state": 1, "port_table": [{"port_idx": 1, "up": True, "speed": 1000, "full_duplex": True}]}]
    assert n.check_links(ok, T).status == Status.PASS


def test_link_map():
    devs = [
        {"name": "Gateway Pro", "type": "uxg", "state": 1, "mac": "aa",
         "port_table": [{"port_idx": 9, "up": True, "media": "SFP+", "speed": 10000}]},
        {"name": "Main-Aggregation", "state": 1, "mac": "bb",
         "uplink": {"uplink_mac": "AA", "uplink_remote_port": 9, "speed": 10000},
         "port_table": [{"port_idx": 5, "up": True, "media": "SFP+", "speed": 1000},
                        {"port_idx": 6, "up": False, "media": "SFP+", "speed": 0}]},
        {"name": "Dome-Aggregation", "state": 1, "mac": "cc",
         "uplink": {"uplink_mac": "bb", "uplink_remote_port": 3, "speed": 100}},
        {"name": "Dome AP 3", "state": 1, "mac": "dd",
         "uplink": {"uplink_mac": "cc", "uplink_remote_port": 8, "speed": 1000}},
        {"name": "Lobby printer switch", "state": 1, "mac": "ee",
         "uplink": {"uplink_mac": "bb", "speed": 1000}},
    ]
    r = n.check_link_map(devs, T)
    assert r.status == Status.FAIL
    text = "\n".join(r.details)
    assert "Main-Aggregation port 5: SFP at 1 Gbps (needs 10 Gbps)" in text
    assert "Dome-Aggregation: uplink to Main-Aggregation port 3 at 100 Mbps (needs 1 Gbps+)" in text
    assert "Dome AP 3: path to gateway limited by slow uplink at Dome-Aggregation" in text
    assert "Lobby printer switch" not in text and "port 6" not in text
    good = [devs[0], {"name": "sw", "state": 1, "mac": "ff", "uplink": {"uplink_mac": "aa", "speed": 10000}}]
    rg = n.check_link_map(good, T)
    assert rg.status == Status.PASS and "1 device uplinks" in rg.summary and "1 active SFP" in rg.summary


ROUTE_DEVS = [
    {"name": "Gateway Pro", "type": "uxg", "state": 1, "mac": "aa",
     "port_table": [{"port_idx": 9, "up": True, "media": "SFP+", "speed": 10000}]},
    {"name": "Main-Aggregation", "state": 1, "mac": "bb",
     "uplink": {"uplink_mac": "aa", "uplink_remote_port": 9, "port_idx": 1, "speed": 10000, "full_duplex": True},
     "port_table": [{"port_idx": 4, "up": True, "media": "SFP+", "speed": 10000},
                    {"port_idx": 6, "up": True, "media": "SFP+", "speed": 1000, "rx_errors": 20}]},
    {"name": "Main FOH-24", "state": 1, "mac": "cc",
     "uplink": {"uplink_mac": "bb", "uplink_remote_port": 4, "port_idx": 25, "speed": 10000}},
    {"name": "Dome FOH", "state": 1, "mac": "dd",
     "uplink": {"uplink_mac": "bb", "uplink_remote_port": 6, "port_idx": 26, "speed": 1000}},
]


def test_route_ok_and_fuzzy_name():
    r = n.check_route(ROUTE_DEVS, "FOH24", T)
    assert r.status == Status.PASS, r.details
    assert r.details == ["Gateway Pro port 9 -> Main-Aggregation port 1: 10 Gbps SFP+, no errors ✅",
                         "Main-Aggregation port 4 -> Main FOH-24 port 25: 10 Gbps SFP+, no errors ✅"]
    assert "2 hop(s), slowest 10 Gbps" in r.summary


def test_route_flags_slow_sfp_and_missing():
    r = n.check_route(ROUTE_DEVS, "dome foh", T)
    assert r.status == Status.FAIL and "below required 10 Gbps" in r.details[-1]
    m = n.check_route(ROUTE_DEVS, "Lobby switch", T)
    assert m.status == Status.WARN and "No device named" in m.summary


def test_summary_email_clean():
    tz = ZoneInfo("America/Los_Angeles")
    ok = Report(datetime(2026, 12, 6, 5, 30, tzinfo=tz), [n.check_route(ROUTE_DEVS, "Main FOH-24", T)])
    md = ok.to_summary_markdown()
    assert ok.summary_title().endswith("✅ all paths clear")
    assert "All network paths are clear. Ready to go." in md
    assert "✅  Gateway → Main FOH-24  ·  10 Gbps" in md
    assert "port 25" not in md  # hop details hidden when OK
    assert "Ready to go" in ok.to_summary_html()

    bad = Report(datetime(2026, 12, 6, 5, 30, tzinfo=tz), [
        n.check_route(ROUTE_DEVS, "Main FOH-24", T), n.check_route(ROUTE_DEVS, "Dome FOH", T),
        CheckResult("Network", "Device status", Status.FAIL, "1 offline")])
    md = bad.to_summary_markdown()
    assert "❌ 1 path(s) need attention" in bad.summary_title()
    assert "below required 10 Gbps" in md and "Main-Aggregation port 4" not in md
    assert "1 other item(s) need attention" in md



def test_speedtest_history():
    day = 86400
    rows = [{"time": (NOW - i * day) * 1000, "xput_download": 900.0, "xput_upload": 40.0, "latency": 12}
            for i in range(7)]
    r = n.check_speedtest_history(rows, T, now=NOW)
    assert r.status == Status.PASS and len(r.details) == 8 and "consistent" in r.summary
    rows[2]["xput_download"] = 200.0
    rows[4]["xput_download"] = 150.0
    r = n.check_speedtest_history(rows, T, now=NOW)
    assert r.status == Status.WARN and "2 of 7" in r.summary
    assert sum("slow download" in d for d in r.details) == 2
    assert n.check_speedtest_history([], T, now=NOW).status == Status.WARN


def test_route_expected_path():
    ok = n.check_route(ROUTE_DEVS, "Gateway Pro > Main-Aggregation > Main FOH-24", T)
    assert ok.status == Status.PASS, ok.details
    typo = n.check_route(ROUTE_DEVS, "Gateway Pro > Main Agregation > Main FOH-24", T)
    assert typo.status == Status.PASS
    moved = n.check_route(ROUTE_DEVS, "Gateway Pro > Main-Aggregation > Dome-Aggregation > Main FOH-24", T)
    assert moved.status == Status.FAIL and moved.details[0].startswith("Path changed")


def test_graph_send(monkeypatch):
    from syscheck import deliver
    calls = []

    class R:
        def __init__(self, code, body=None):
            self.status_code, self._b, self.content = code, body or {}, b"x"
        def json(self):
            return self._b

    def fake_post(url, **kw):
        calls.append((url, kw))
        return R(200, {"access_token": "tok"}) if "login.microsoftonline" in url else R(202)

    monkeypatch.setattr(deliver.requests, "post", fake_post)
    cfg = Config(graph_tenant_id="t", graph_client_id="c", graph_client_secret="s", graph_sender="alerts@x.org")
    deliver._send_mail(cfg, ["a@x.org", "b@x.org"], "Subj", "text", "<b>hi</b>")
    assert calls[1][0] == "https://graph.microsoft.com/v1.0/users/alerts@x.org/sendMail"
    msg = calls[1][1]["json"]["message"]
    assert msg["subject"] == "Subj" and len(msg["toRecipients"]) == 2
    assert calls[1][1]["headers"]["Authorization"] == "Bearer tok"


def test_outlook_signed_in_send(monkeypatch, tmp_path):
    import json as _j
    from syscheck import deliver, outlook
    tokfile = tmp_path / "tok.json"
    tokfile.write_text(_j.dumps({"refresh_token": "r1", "account": "me@x.org"}))
    calls = []

    class R:
        def __init__(self, code, body=None):
            self.status_code, self._b, self.content = code, body or {}, b"x"
        def json(self):
            return self._b

    def fake_post(url, **kw):
        calls.append((url, kw))
        if url.endswith("/token"):
            return R(200, {"access_token": "a2", "refresh_token": "r2"})
        return R(202)

    monkeypatch.setattr(outlook.requests, "post", fake_post)
    cfg = Config(graph_client_id="c", graph_token_file=str(tokfile))
    assert cfg.use_signed_in and cfg.email_ready
    deliver._send_mail(cfg, ["a@x.org"], "S", "t", "<b>h</b>")
    assert calls[0][1]["data"]["refresh_token"] == "r1"
    assert calls[1][0].endswith("/me/sendMail") and calls[1][1]["headers"]["Authorization"] == "Bearer a2"
    assert _j.loads(tokfile.read_text())["refresh_token"] == "r2"


def test_discord_payloads(monkeypatch):
    from syscheck import discord
    tz = ZoneInfo("America/Los_Angeles")
    rep = Report(datetime(2026, 12, 6, 5, 30, tzinfo=tz), [
        n.check_route(ROUTE_DEVS, "Gateway Pro > Main-Aggregation > Main FOH-24", T),
        n.check_route(ROUTE_DEVS, "Dome FOH", T),
        CheckResult("Network", "Device status", Status.FAIL, "1 of 34 offline", ["Dome AP 3"]),
    ])
    s = discord.summary_payload(rep)["embeds"][0]
    assert s["color"] == discord.RED and "Gateway → Main FOH-24" in s["description"]
    assert "below required 10 Gbps" in s["description"]
    f = discord.full_payload(rep)["embeds"][0]
    assert "Needs attention" in f["description"] and f["fields"][0]["name"] == "Network"
    sent = []

    class R:
        status_code = 200
        text = ""

    monkeypatch.setattr(discord.requests, "post", lambda url, **kw: sent.append((url, kw)) or R())
    discord.send_full(rep, "https://discord.com/api/webhooks/1/abc")
    assert sent[0][0].endswith("?wait=true") and "files[0]" in sent[0][1]["files"]
    discord.send_summary(rep, "https://discord.com/api/webhooks/1/abc")
    assert sent[1][1]["json"]["embeds"][0]["title"].startswith("Network paths")


def test_route_gateway_with_multiple_macs():
    devs = [dict(d) for d in ROUTE_DEVS]
    devs[0] = dict(devs[0], mac="gw-main", ethernet_table=[{"mac": "aa"}])  # uplink points at a secondary MAC
    r = n.check_route(devs, "Gateway Pro > Main-Aggregation > Main FOH-24", T)
    assert r.status == Status.PASS, r.details
    devs2 = [dict(d) for d in ROUTE_DEVS]
    devs2[1] = dict(devs2[1], uplink=dict(devs2[1]["uplink"], uplink_mac="zz", uplink_device_name="Gateway Pro"))
    assert n.check_route(devs2, "Gateway Pro > Main-Aggregation > Main FOH-24", T).status == Status.PASS


def test_watcher_alerts():
    from syscheck.watch import Watcher, watched_names
    cfg = Config(routes=["Gateway Pro > Main-Aggregation > Main FOH-24",
                         "Gateway Pro > Main-Aggregation > Dome-Aggregation > Dome-FOH"])
    assert watched_names(cfg) == ["Gateway Pro", "Main-Aggregation", "Main FOH-24", "Dome-Aggregation", "Dome-FOH"]
    w = Watcher(["Main FOH-24", "Dome-FOH"])
    up = [{"name": "Main FOH-24", "state": 1}, {"name": "Dome-FOH", "state": 1}]
    down = [{"name": "Main FOH-24", "state": 0}, {"name": "Dome-FOH", "state": 1}]
    assert w.update(up, 0) == []
    assert w.update(down, 120) == []            # one bad poll: could be a blip
    a = w.update(down, 240)
    assert len(a) == 1 and "Main FOH-24 is OFFLINE" in a[0][0]
    assert w.update(down, 360) == []            # no repeat alerts
    b = w.update(up, 960)
    assert "back online" in b[0][0] and "12 min" in b[0][1]
    assert w.update(None, 1000) == [] and w.update(None, 1100) == []
    c = w.update(None, 1200)
    assert "Can't reach" in c[0][0]
    assert "reachable again" in w.update(up, 1500)[0][0]


def test_power_flicker(tmp_path):
    from syscheck import power
    assert power.classify(boot=1000, last_beat=900, clean=False) == "power"
    assert power.classify(boot=1000, last_beat=900, clean=True) == "restart"
    assert power.classify(boot=800, last_beat=900, clean=False) is None
    assert power.classify(None, 900, False) is None
    devs = [{"name": "Main FOH-24", "uptime": 200}, {"name": "Gateway Pro", "uptime": 9_000_000}]
    assert power.restarted_devices(devs, 600) == ["Main FOH-24 (up 3 min)"]
    title, text, _ = power.build_message("power", 1000 + 300, 1000, "America/Los_Angeles", ["Main FOH-24 (up 3 min)"])
    assert "lost power" in title and "off for about 5 min" in text and "Main FOH-24" in text
    hb = power.Heartbeat(str(tmp_path))
    assert hb.read() == (None, False)
    hb.write(); hb.mark_clean()
    last, clean = hb.read()
    assert last and clean
    hb.clear_clean()
    assert hb.read()[1] is False


def test_watcher_internet_and_routes():
    from syscheck.watch import Watcher
    w = Watcher([])
    ok = [{"subsystem": "wan", "status": "ok"}, {"subsystem": "www", "status": "ok"}]
    bad = [{"subsystem": "wan", "status": "ok"}, {"subsystem": "www", "status": "error"}]
    tz = "America/Los_Angeles"
    assert w.update_internet(ok, 0, tz) == []
    assert w.update_internet(bad, 120, tz) == [] and w.update_internet(bad, 240, tz) == []
    out = w.update_internet(ok, 900, tz)
    assert out[0][0] == "⚠️ Internet outage" and "13 min" in out[0][1]
    assert w.update_internet(ok, 1000, tz) == []
    # route drops from 10G to 1G on the SFP hop, then recovers
    spec = "Gateway Pro > Main-Aggregation > Main FOH-24"
    slow = [dict(d) for d in ROUTE_DEVS]
    slow[2] = dict(slow[2], uplink=dict(slow[2]["uplink"], speed=1000))
    assert w.update_routes(ROUTE_DEVS, [spec], T, 0) == []
    assert w.update_routes(slow, [spec], T, 120) == []
    a = w.update_routes(slow, [spec], T, 240)
    assert "Link speed problem" in a[0][0] and "below required 10 Gbps" in a[0][1]
    assert w.update_routes(slow, [spec], T, 360) == []
    b = w.update_routes(ROUTE_DEVS, [spec], T, 480)
    assert "back to full speed" in b[0][0]
    # an offline device does not trigger a speed alert (the offline alert covers it)
    off = [dict(d) for d in ROUTE_DEVS]
    off[2] = dict(off[2], state=0)
    assert w.update_routes(off, [spec], T, 600) == [] and w.update_routes(off, [spec], T, 720) == []


def test_parse_slot():
    from syscheck.schedule import parse_slot
    assert parse_slot("Wed 17:30") == (2, "17:30")
    assert parse_slot("wednesday 5:30pm") == (2, "17:30")
    assert parse_slot("Sun 12am") == (6, "00:00")
    import pytest
    with pytest.raises(ValueError):
        parse_slot("someday 5")


def test_busy_link_errors_not_flagged_but_real_ones_are():
    from syscheck.checks.network import check_route
    t = Thresholds()
    def devs(rx_packets):
        return [
            {"name": "Gateway Pro", "type": "uxg", "state": 1, "mac": "aa", "port_table": [
                {"port_idx": 3, "up": True, "media": "SFP+", "speed": 10000,
                 "rx_errors": 3498, "tx_errors": 0, "rx_packets": rx_packets, "tx_packets": 0}]},
            {"name": "Main-Aggregation", "type": "usw", "state": 1, "mac": "bb",
             "uplink": {"uplink_mac": "aa", "uplink_remote_port": 3, "port_idx": 8, "speed": 10000}},
        ]
    ok = check_route(devs(5_000_000_000), "Gateway Pro > Main-Aggregation", t)
    assert ok.status == Status.PASS and "3,498 errors (under 0.001% of traffic)" in ok.details[0]
    bad = check_route(devs(1_000_000), "Gateway Pro > Main-Aggregation", t)
    assert bad.status == Status.FAIL and "port errors (0.35% of traffic)" in bad.details[0]


def test_subsystem_reasons():
    h = [{"subsystem": "lan", "status": "error", "num_disconnected": 1},
         {"subsystem": "vpn", "status": "error", "remote_user_enabled": False, "site_to_site_enabled": False}]
    r = n.check_subsystems(h)
    assert r.status == Status.WARN and r.details == ["lan: error because 1 switch(es) disconnected (see Device status)"]
    assert n.check_subsystems([h[1]]).status == Status.PASS


def test_error_growth(tmp_path):
    from syscheck.checks import errgrowth
    from syscheck.report import Report
    from syscheck import discord
    from datetime import datetime
    t = Thresholds()
    def devs(e7, p7, e3, uptime=10_000_000):
        return [{"name": "Dome-Aggregation", "mac": "aa", "state": 1, "uptime": uptime, "port_table": [
            {"port_idx": 7, "name": "SFP+ 7", "rx_errors": e7, "rx_packets": p7},
            {"port_idx": 3, "rx_errors": e3, "rx_packets": 10**10}]}]
    snap = tmp_path / "port-errors.json"
    first = errgrowth.run(devs(260_000_000, 6 * 10**9, 3498), t, snap)
    assert first.status == Status.PASS and "Starting point" in first.summary
    # port 7 keeps growing, port 3 unchanged
    r = errgrowth.run(devs(261_200_000, 6 * 10**9 + 2 * 10**7, 3498), t, snap)
    assert r.status == Status.WARN and len(r.details) == 1
    assert r.details[0].startswith("Dome-Aggregation port 7: +1.2M errors since the last check") and "was 260.0M" in r.details[0]
    # nothing new
    assert errgrowth.run(devs(261_200_000, 6 * 10**9 + 3 * 10**7, 3498), t, snap).status == Status.PASS
    # restart resets counters: errors since restart count
    r = errgrowth.run(devs(5000, 10**6, 0, uptime=3600), t, snap)
    assert r.status == Status.WARN and "since it restarted" in r.details[0]
    card = discord.summary_payload(Report(datetime(2026, 12, 9, 17, 30), [r]))
    assert "Port errors" in card["embeds"][0]["description"]


def test_safe_restart_vs_power_off():
    from syscheck import power
    tz = "America/Los_Angeles"
    title, text, _ = power.build_message("restart", 1000 + 120, 1000, tz, [])
    assert title == "🔄 Mac mini restarted" and "not a power loss" in text
    title, text, _ = power.build_message("restart", 1000 + 3600, 1000, tz, [])
    assert "powered off safely" in title and "off for about 1h 0m" in text


def test_safe_restart_skips_network_check():
    from syscheck import power
    _, text, _ = power.build_message("restart", 1120, 1000, "America/Los_Angeles", ["Main FOH-24 (up 3 min)"])
    assert "network device" not in text and "UniFi" not in text
