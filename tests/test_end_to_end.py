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
    f"{S}/stat/sta": wrap([{"is_wired": True}, {"is_wired": False}]),
    f"{S}/cmd/backup": wrap([{"time": NOW_MS - 86400000, "filename": "autobackup.unf"}]),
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
        assert "API key" in bad.results[0].summary
    finally:
        srv.shutdown()
