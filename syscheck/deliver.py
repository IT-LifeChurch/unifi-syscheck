"""Report delivery: always saved to disk; optionally email and/or a chat webhook."""
from __future__ import annotations

import logging
import smtplib
from email.message import EmailMessage
from pathlib import Path

import requests

from .config import Config
from .report import ICON, Report

log = logging.getLogger(__name__)


def save(report: Report, cfg: Config) -> Path:
    d = Path(cfg.report_dir)
    d.mkdir(parents=True, exist_ok=True)
    stem = d / f"syscheck-{report.started:%Y-%m-%d_%H%M}"
    stem.with_suffix(".md").write_text(report.to_markdown())
    stem.with_suffix(".html").write_text(report.to_html())
    stem.with_suffix(".json").write_text(report.to_json())
    (d / "latest.json").write_text(report.to_json())
    return stem.with_suffix(".html")


def _send_mail(cfg: Config, to: list[str], subject: str, text: str, html_body: str) -> None:
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = cfg.smtp_from or cfg.smtp_user
    msg["To"] = ", ".join(to)
    msg.set_content(text)
    msg.add_alternative(html_body, subtype="html")
    with smtplib.SMTP(cfg.smtp_host, cfg.smtp_port, timeout=60) as s:
        s.starttls()
        if cfg.smtp_user:
            s.login(cfg.smtp_user, cfg.smtp_password)
        s.send_message(msg)


def send_email(report: Report, cfg: Config) -> None:
    """Email 1: the full breakdown."""
    _send_mail(cfg, cfg.email_to, report.title, report.to_markdown(), report.to_html())


def send_summary_email(report: Report, cfg: Config) -> None:
    """Email 2: problems plus a few key results."""
    _send_mail(cfg, cfg.summary_email_to, report.summary_title(),
               report.to_summary_markdown(cfg.summary_checks), report.to_summary_html(cfg.summary_checks))


def send_webhook(report: Report, cfg: Config) -> None:
    att = report.attention()
    lines = [f"*{report.title}*"]
    lines += [f"{ICON[r.status]} {r.section} / {r.name}: {r.summary}" for r in att[:20]]
    if len(att) > 20:
        lines.append(f"...and {len(att) - 20} more (see full report)")
    text = "\n".join(lines)
    # "text" works for Slack, Teams (classic) and Discord accepts "content".
    r = requests.post(cfg.webhook_url, json={"text": text, "content": text[:1900]}, timeout=30)
    r.raise_for_status()


def deliver(report: Report, cfg: Config) -> list[str]:
    """Deliver everywhere configured. Returns a list of delivery errors (empty if all OK)."""
    errors = []
    path = save(report, cfg)
    log.info("Report saved to %s", path)
    if cfg.smtp_host and cfg.email_to:
        try:
            send_email(report, cfg)
            log.info("Report emailed to %d recipient(s)", len(cfg.email_to))
        except Exception as e:
            errors.append(f"email: {e}")
    if cfg.smtp_host and cfg.summary_email_to:
        try:
            send_summary_email(report, cfg)
            log.info("Summary emailed to %d recipient(s)", len(cfg.summary_email_to))
        except Exception as e:
            errors.append(f"summary email: {e}")
    if cfg.webhook_url:
        try:
            send_webhook(report, cfg)
            log.info("Report posted to webhook")
        except Exception as e:
            errors.append(f"webhook: {e}")
    for err in errors:
        log.error("Delivery failed: %s", err)
    return errors
