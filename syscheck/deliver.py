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


def _graph_send(cfg: Config, to: list[str], subject: str, html_body: str) -> None:
    """Send through Microsoft Graph with an app registration (client credentials).
    Needs the Mail.Send application permission, ideally limited to the sender mailbox."""
    tok = requests.post(
        f"https://login.microsoftonline.com/{cfg.graph_tenant_id}/oauth2/v2.0/token",
        data={"client_id": cfg.graph_client_id, "client_secret": cfg.graph_client_secret,
              "scope": "https://graph.microsoft.com/.default", "grant_type": "client_credentials"},
        timeout=30)
    if tok.status_code != 200:
        raise RuntimeError(f"Microsoft sign-in failed: HTTP {tok.status_code} {tok.json().get('error', '') if tok.content else ''}")
    r = requests.post(
        f"https://graph.microsoft.com/v1.0/users/{cfg.graph_sender}/sendMail",
        headers={"Authorization": f"Bearer {tok.json()['access_token']}"},
        json={"message": {"subject": subject,
                          "body": {"contentType": "HTML", "content": html_body},
                          "toRecipients": [{"emailAddress": {"address": a}} for a in to]},
              "saveToSentItems": True},
        timeout=30)
    if r.status_code != 202:
        detail = r.json().get("error", {}).get("code", "") if r.content else ""
        raise RuntimeError(f"Microsoft Graph sendMail failed: HTTP {r.status_code} {detail}")


def _send_mail(cfg: Config, to: list[str], subject: str, text: str, html_body: str) -> None:
    if cfg.use_graph:
        return _graph_send(cfg, to, subject, html_body)
    if cfg.use_signed_in:
        from . import outlook
        return outlook.send(cfg, to, subject, html_body)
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
    try:
        path = save(report, cfg)
        log.info("Report saved to %s", path)
    except OSError as e:
        # Never let a disk/permission problem stop the notifications.
        errors.append(f"saving report: {e}")
    if cfg.email_ready and cfg.email_to:
        try:
            send_email(report, cfg)
            log.info("Report emailed to %d recipient(s)", len(cfg.email_to))
        except Exception as e:
            errors.append(f"email: {e}")
    if cfg.email_ready and cfg.summary_email_to:
        try:
            send_summary_email(report, cfg)
            log.info("Summary emailed to %d recipient(s)", len(cfg.summary_email_to))
        except Exception as e:
            errors.append(f"summary email: {e}")
    if cfg.discord_full_url:
        from . import discord
        try:
            discord.send_full(report, cfg.discord_full_url)
            log.info("Full report posted to Discord")
        except Exception as e:
            errors.append(f"discord full: {e}")
    if cfg.discord_summary_url:
        from . import discord
        try:
            discord.send_summary(report, cfg.discord_summary_url)
            log.info("Route summary posted to Discord")
        except Exception as e:
            errors.append(f"discord summary: {e}")
    if cfg.webhook_url:
        try:
            send_webhook(report, cfg)
            log.info("Report posted to webhook")
        except Exception as e:
            errors.append(f"webhook: {e}")
    for err in errors:
        log.error("Delivery failed: %s", err)
    return errors
