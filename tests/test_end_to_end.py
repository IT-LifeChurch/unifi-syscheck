"""Runs the full check against a fake UniFi console served on localhost."""
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from syscheck.__main__ import run_checks
from syscheck.config import Config
from syscheck.deliver import deliver
from syscheck.models import Status

NOW_MS = time.time() * 1000
S = "/proxy/network/api/s/default"
P = "/proxy/protect/integration/v1"


def wrap(d):
    return {"meta": {"rc": "ok"}, "data": d}


ROUTES = {
    f"{S}/stat/sysinfo": wrap([{"version": "9.5.21", "update_available": False, "uptime": 864000}]),
    f"{S}/stat/device": wrap([
        {"name": "Gateway Pro", "state": 1, "uptime": 2e6, "system-stats": {"cpu": "10", "mem": "40"}},
        {"name": "Main-Aggregation", "state": 1, "uptime": 2e6, "upgradable": True,
         "version": "7.1", "upgrade_to_firmware": "7.2"},
        {"name": "Dome AP 3", "state": 0, "model": "U7PRO"},
    ]),
    f"{S}/stat/health": wrap([
        {"subsystem": "wan", "status": "ok", "wan_ip": "203.0.113.5", "isp_name": "Comcast"},
        {"subsystem": "www", "status": "ok", "latency": 12, "xput_down": 940.0, "xput_up": 35.0},
        {"subsystem": "wlan", "status": "ok", "num_ap": 11, "num_user": 120},
        {"subsystem": "lan", "status": "ok", "num_sw": 17, "num_user": 80},
    ]),
    f"{S}/stat/alarm": wrap([]),
    f"{S}/stat/report/archive.speedtest": wrap([{"time": NOW_MS - 86400000 * i, "xput_download": 900.0,
                                                 "xput_upload": 40.0, "latency": 11} for i in range(7)]),
    f"{S}/stat/sta": wrap([{"is_wired": True}, {"is_wired": False}]),
    f"{S}/cmd/backup": wrap([{"time": NOW_MS - 86400000, "filename": "autobackup.unf"}]),
    "/proxy/protect/api/bootstrap": {
        "nvr": {"version": "6.1.0",
                "systemInfo": {"storage": {"devices": [{"model": "HDD", "size": 8e12, "healthy": "good"}]}},
                "storageStats": {"recordingSpace": {"total": 8e12, "used": 4e12}, "capacity": 30 * 86_400_000}},
        "cameras": [{"name": f"Cam {i}", "state": "CONNECTED", "isRecording": True,
                     "firmwareVersion": "5.0", "latestFirmwareVersion": "5.0"} for i in range(55)],
        "sensors": [{"name": "Door", "state": "CONNECTED", "batteryStatus": {"percentage": 90}}],
        "viewers": [{"name": "Lobby display", "state": "CONNECTED"}],
    },
    f"{P}/meta/info": {"applicationVersion": "6.1.0"},
    f"{P}/cameras": [{"name": f"Cam {i}", "state": "CONNECTED"} for i in range(55)],
    f"{P}/sensors": [{"name": "Door", "state": "CONNECTED", "batteryStatus": {"percentage": 90}}],
    f"{P}/viewers": [{"name": "Lobby display", "state": "CONNECTED"}],
}


class Fake(BaseHTTPRequestHandler):
    def _reply(self):
        if self.headers.get("X-API-KEY") != "test-key":
            self.send_response(401); self.end_headers(); return
        body = ROUTES.get(self.path.split("?")[0])
        self.send_response(200 if body is not None else 404)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        if body is not None:
            self.wfile.write(json.dumps(body).encode())

    do_GET = do_POST = _reply

    def log_message(self, *a):
        pass


def test_full_run(tmp_path):
    srv = ThreadingHTTPServer(("127.0.0.1", 0), Fake)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{srv.server_port}"
    try:
        cfg = Config(network_url=url, network_api_key="test-key",
                     protect_url=url, protect_api_key="test-key", report_dir=str(tmp_path))
        rep = run_checks(cfg)
        by = {r.name: r for r in rep.results}
        assert not [r for r in rep.results if r.status == Status.ERROR], rep.to_markdown()
        assert by["Device status"].status == Status.FAIL
        assert by["Device firmware"].status == Status.WARN
        assert by["Backups"].status == Status.PASS
        assert by["Cameras online"].summary == "All 55 cameras online"
        assert deliver(rep, cfg) == []
        assert (tmp_path / "latest.json").exists()

        bad = run_checks(Config(network_url=url, network_api_key="wrong", report_dir=str(tmp_path)))
        assert all(r.status == Status.ERROR for r in bad.results)
        assert "API key" in bad.results[0].summary or "refused" in bad.results[0].summary
    finally:
        srv.shutdown()


class FakeLogin(Fake):
    def _reply(self):
        if self.path == "/api/auth/login":
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            ok = body == {"username": "ro", "password": "pw", "rememberMe": False}
            self.send_response(200 if ok else 401)
            if ok:
                self.send_header("Set-Cookie", "TOKEN=abc; Path=/")
                self.send_header("X-CSRF-Token", "csrf")
            self.end_headers()
            return
        if "TOKEN=abc" not in (self.headers.get("Cookie") or ""):
            self.send_response(401); self.end_headers(); return
        body = ROUTES.get(self.path.split("?")[0])
        self.send_response(200 if body is not None else 404)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        if body is not None:
            self.wfile.write(json.dumps(body).encode())

    do_GET = do_POST = _reply


def test_network_with_local_login(tmp_path):
    srv = ThreadingHTTPServer(("127.0.0.1", 0), FakeLogin)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{srv.server_port}"
    try:
        rep = run_checks(Config(network_url=url, network_username="ro", network_password="pw",
                                protect_url=url, protect_username="ro", protect_password="pw",
                                report_dir=str(tmp_path)))
        by = {r.name: r for r in rep.results}
        assert by["Cameras online"].summary == "All 55 cameras online"
        assert by["ENVR storage"].status == Status.PASS
        assert by["Protect application"].summary == "Protect 6.1.0 is up"
        assert not [r for r in rep.results if r.status == Status.ERROR], rep.to_markdown()
        bad = run_checks(Config(network_url=url, network_username="ro", network_password="nope",
                                report_dir=str(tmp_path)))
        assert bad.results[0].name == "Sign-in" and bad.results[0].status == Status.ERROR
    finally:
        srv.shutdown()


INT_ROUTES = {
    "/proxy/network/integration/v1/info": {"applicationVersion": "11.0.89"},
    "/proxy/network/integration/v1/sites": {"offset": 0, "limit": 200, "count": 1, "totalCount": 1,
                                            "data": [{"id": "s1", "internalReference": "default", "name": "Default"}]},
    "/proxy/network/integration/v1/sites/s1/devices": {"offset": 0, "count": 3, "totalCount": 3, "data": [
        {"id": "d1", "name": "Gateway Pro", "state": "ONLINE", "firmwareVersion": "4.1", "firmwareUpdatable": False},
        {"id": "d2", "name": "Main-Aggregation", "state": "ONLINE", "firmwareVersion": "7.1", "firmwareUpdatable": True},
        {"id": "d3", "name": "Dome AP 3", "state": "OFFLINE"},
    ]},
    "/proxy/network/integration/v1/sites/s1/devices/d1/statistics/latest": {"uptimeSec": 2000000, "cpuUtilizationPct": 10, "memoryUtilizationPct": 40},
    "/proxy/network/integration/v1/sites/s1/devices/d2/statistics/latest": {"uptimeSec": 3600, "cpuUtilizationPct": 95, "memoryUtilizationPct": 40},
    "/proxy/network/integration/v1/sites/s1/clients": {"offset": 0, "count": 2, "totalCount": 2,
                                                        "data": [{"type": "WIRED"}, {"type": "WIRELESS"}]},
}


class FakeIntegrationOnly(BaseHTTPRequestHandler):
    def do_GET(self):
        path = self.path.split("?")[0]
        if self.headers.get("X-API-KEY") != "k" or path not in INT_ROUTES:
            self.send_response(401 if path.startswith("/proxy/network/api") else 404); self.end_headers(); return
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(json.dumps(INT_ROUTES[path]).encode())

    def log_message(self, *a):
        pass


def test_falls_back_to_integration_api(tmp_path):
    srv = ThreadingHTTPServer(("127.0.0.1", 0), FakeIntegrationOnly)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{srv.server_port}"
    try:
        rep = run_checks(Config(network_url=url, network_api_key="k", report_dir=str(tmp_path)))
        by = {r.name: r for r in rep.results}
        assert not [r for r in rep.results if r.status == Status.ERROR], rep.to_markdown()
        assert by["Controller"].summary == "Network application 11.0.89 is up"
        assert by["Device status"].status == Status.FAIL and "Dome AP 3" in by["Device status"].details[0]
        assert by["Device firmware"].status == Status.WARN
        assert by["Device load and restarts"].status == Status.WARN
        assert by["Clients"].summary == "2 clients online"
    finally:
        srv.shutdown()


def test_rejected_key_falls_back_to_local_login(tmp_path):
    srv = ThreadingHTTPServer(("127.0.0.1", 0), FakeLogin)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{srv.server_port}"
    try:
        rep = run_checks(Config(network_url=url, network_api_key="refused-key",
                                network_username="ro", network_password="pw", report_dir=str(tmp_path)))
        by = {r.name: r for r in rep.results}
        assert not [r for r in rep.results if r.status == Status.ERROR], rep.to_markdown()
        assert "Backups" in by and "Internet (WAN)" in by
    finally:
        srv.shutdown()
