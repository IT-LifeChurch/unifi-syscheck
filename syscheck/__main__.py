"""CLI entry point.

    python -m syscheck run        # run once now and deliver the report
    python -m syscheck run --dry  # run once, print the report, deliver nothing
    python -m syscheck schedule   # stay running; check every Sunday 05:30 Pacific
    python -m syscheck serve      # schedule + small HTTP API for on-demand checks
"""
from __future__ import annotations

import argparse
import logging
import sys
from datetime import datetime
from zoneinfo import ZoneInfo

from .checks import network, protect
from .config import Config
from .deliver import deliver
from .models import Status
from .report import Report
from .schedule import run_forever


def run_checks(cfg: Config) -> Report:
    started = datetime.now(ZoneInfo(cfg.timezone))
    results = []
    if cfg.network_url:
        results += network.run(cfg)
    if cfg.protect_url:
        results += protect.run(cfg)
    if not results:
        logging.error("Nothing to check: set UNIFI_NETWORK_URL and/or UNIFI_PROTECT_URL")
    return Report(started, results)


def route_check_job(cfg: Config) -> None:
    """Extra (Wednesday) check: post the route status card plus port error growth to Discord."""
    from pathlib import Path
    from .checks import errgrowth
    from .watch import _make_fetch
    report = run_checks(cfg)
    results = [r for r in report.results if r.name.startswith("Route:")]
    devices = _make_fetch(cfg)()
    if devices:
        snap = Path(cfg.graph_token_file).parent / "port-errors.json"
        results.append(errgrowth.run(devices, cfg.thresholds, snap))
    card = Report(report.started, results)
    if cfg.discord_summary_url and card.results:
        from . import discord
        discord.send_summary(card, cfg.discord_summary_url)
    logging.info("Extra route check: %s", card.summary_title())


def start_extra_route_checks(cfg: Config) -> None:
    import threading
    from .schedule import parse_slot
    for slot in cfg.extra_route_checks:
        try:
            day, hhmm = parse_slot(slot)
        except ValueError as e:
            logging.error("%s", e)
            continue
        logging.info("Extra route check scheduled: %s", slot)
        threading.Thread(target=run_forever, args=(lambda: route_check_job(cfg), cfg.timezone, day, hhmm),
                         daemon=True, name=f"routes-{slot}").start()


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="syscheck", description="Weekly UniFi system check")
    sub = p.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run", help="run the check once now")
    r.add_argument("--dry", action="store_true", help="print the report instead of delivering it")
    r.add_argument("--summary", action="store_true", help="with --dry, print the short summary email instead")
    sub.add_parser("schedule", help="run on the weekly schedule")
    sub.add_parser("email-login", help="one-time Outlook sign-in for sending the reports")
    sub.add_parser("midweek", help="run the Wednesday check now (routes + port error growth)")
    sub.add_parser("debug-routes", help="print the raw uplink data behind each route (no secrets)")
    s = sub.add_parser("serve", help="weekly schedule plus an HTTP API")
    s.add_argument("--port", type=int, default=8080)
    args = p.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    cfg = Config.from_env()

    def job() -> Report:
        report = run_checks(cfg)
        deliver(report, cfg)
        logging.info("%s", report.title)
        return report

    if args.cmd == "run":
        report = run_checks(cfg)
        if args.dry:
            print(report.to_summary_markdown(cfg.summary_checks) if args.summary else report.to_markdown())
        else:
            deliver(report, cfg)
            print(report.title)
        return 0 if report.overall == Status.PASS else 1

    if args.cmd == "midweek":
        route_check_job(cfg)
        return 0

    if args.cmd == "debug-routes":
        from .checks.network import debug_routes
        print(debug_routes(cfg))
        return 0

    if args.cmd == "email-login":
        from . import outlook
        print(f"Signed in. Reports will be sent from {outlook.login(cfg)}.")
        return 0

    if args.cmd in ("schedule", "serve"):
        from .watch import start_background
        start_background(cfg)
        start_extra_route_checks(cfg)

    if args.cmd == "schedule":
        run_forever(job, cfg.timezone, cfg.schedule_weekday, cfg.schedule_time)
        return 0

    from .api import serve
    serve(cfg, job, args.port)
    return 0


if __name__ == "__main__":
    sys.exit(main())
