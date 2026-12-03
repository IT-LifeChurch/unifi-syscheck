"""Small HTTP API (stdlib only) running alongside the weekly schedule.

    GET  /health          -> {"ok": true, "next_run": "..."}   (no auth)
    GET  /report/latest   -> last report JSON                   (token)
    POST /check           -> run a full check now, return JSON  (token)

All endpoints except /health need `Authorization: Bearer $SYSCHECK_API_TOKEN`.
"""
from __future__ import annotations

import hmac
import json
import logging
import os
import threading
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Callable
from zoneinfo import ZoneInfo

from .config import Config
from .report import Report
from .schedule import next_run, run_forever

log = logging.getLogger(__name__)


def serve(cfg: Config, job: Callable[[], Report], port: int) -> None:
    token = os.environ.get("SYSCHECK_API_TOKEN", "")
    if not token:
        # No token: keep the weekly schedule running, just without the HTTP API.
        log.warning("SYSCHECK_API_TOKEN is not set; running the weekly schedule without the HTTP API")
        run_forever(job, cfg.timezone, cfg.schedule_weekday, cfg.schedule_time)
        return
    lock = threading.Lock()

    def locked_job() -> Report | None:
        if not lock.acquire(blocking=False):
            return None
        try:
            return job()
        finally:
            lock.release()

    threading.Thread(
        target=run_forever, args=(locked_job, cfg.timezone, cfg.schedule_weekday, cfg.schedule_time),
        daemon=True).start()

    class Handler(BaseHTTPRequestHandler):
        def _send(self, code: int, body: dict | str) -> None:
            data = body if isinstance(body, str) else json.dumps(body)
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(data.encode())

        def _authed(self) -> bool:
            got = self.headers.get("Authorization", "")
            if hmac.compare_digest(got, f"Bearer {token}"):
                return True
            self._send(401, {"error": "unauthorized"})
            return False

        def do_GET(self):
            if self.path == "/health":
                nr = next_run(datetime.now(ZoneInfo(cfg.timezone)), cfg.schedule_weekday, cfg.schedule_time)
                return self._send(200, {"ok": True, "next_run": nr.isoformat()})
            if self.path == "/report/latest":
                if not self._authed():
                    return
                f = Path(cfg.report_dir) / "latest.json"
                return self._send(200, f.read_text()) if f.exists() else self._send(404, {"error": "no report yet"})
            self._send(404, {"error": "not found"})

        def do_POST(self):
            if self.path != "/check":
                return self._send(404, {"error": "not found"})
            if not self._authed():
                return
            report = locked_job()
            if report is None:
                return self._send(409, {"error": "a check is already running"})
            self._send(200, report.to_json())

        def log_message(self, fmt, *args):
            log.info("api %s - %s", self.address_string(), fmt % args)

    log.info("API listening on :%d", port)
    ThreadingHTTPServer(("0.0.0.0", port), Handler).serve_forever()
