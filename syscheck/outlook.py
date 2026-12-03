"""Send as a signed-in Outlook (Microsoft 365) account.

One-time setup on the Mac mini:  ./email-login.sh
That shows a code; the account owner signs in at microsoft.com/devicelogin.
The refresh token is saved to data/outlook-token.json (mode 600) and renewed on
every use, so a weekly run keeps the sign-in alive.
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

import requests

from .config import Config

SCOPE = "offline_access https://graph.microsoft.com/Mail.Send https://graph.microsoft.com/User.Read"


def _authority(cfg: Config) -> str:
    return f"https://login.microsoftonline.com/{cfg.graph_tenant_id or 'organizations'}/oauth2/v2.0"


def _save(cfg: Config, tok: dict) -> None:
    p = Path(cfg.graph_token_file)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps({"refresh_token": tok["refresh_token"], "saved": int(time.time()),
                               "account": tok.get("account", "")}))
    os.chmod(tmp, 0o600)
    tmp.replace(p)


def login(cfg: Config) -> str:
    """Interactive device-code sign-in. Returns the signed-in address."""
    if not cfg.graph_client_id:
        raise SystemExit("Set GRAPH_CLIENT_ID in .env first (see docs/microsoft-365-email.md)")
    r = requests.post(f"{_authority(cfg)}/devicecode",
                      data={"client_id": cfg.graph_client_id, "scope": SCOPE}, timeout=30)
    r.raise_for_status()
    dc = r.json()
    print("\n" + dc["message"] + "\n", flush=True)
    deadline = time.time() + int(dc.get("expires_in", 900))
    interval = int(dc.get("interval", 5))
    while time.time() < deadline:
        time.sleep(interval)
        t = requests.post(f"{_authority(cfg)}/token", data={
            "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
            "client_id": cfg.graph_client_id, "device_code": dc["device_code"]}, timeout=30).json()
        err = t.get("error")
        if err == "authorization_pending":
            continue
        if err == "slow_down":
            interval += 5
            continue
        if err:
            raise SystemExit(f"Sign-in failed: {err}: {t.get('error_description', '').splitlines()[0]}")
        me = requests.get("https://graph.microsoft.com/v1.0/me",
                          headers={"Authorization": f"Bearer {t['access_token']}"}, timeout=30).json()
        t["account"] = me.get("mail") or me.get("userPrincipalName", "")
        _save(cfg, t)
        return t["account"]
    raise SystemExit("Sign-in timed out; run it again")


def _access_token(cfg: Config) -> str:
    saved = json.loads(Path(cfg.graph_token_file).read_text())
    t = requests.post(f"{_authority(cfg)}/token", data={
        "grant_type": "refresh_token", "client_id": cfg.graph_client_id,
        "refresh_token": saved["refresh_token"], "scope": SCOPE}, timeout=30).json()
    if "access_token" not in t:
        raise RuntimeError(f"Outlook sign-in expired or was revoked ({t.get('error')}); run ./email-login.sh again")
    t.setdefault("refresh_token", saved["refresh_token"])
    t["account"] = saved.get("account", "")
    _save(cfg, t)  # rotate so the sign-in stays fresh
    return t["access_token"]


def send(cfg: Config, to: list[str], subject: str, html_body: str) -> None:
    r = requests.post(
        "https://graph.microsoft.com/v1.0/me/sendMail",
        headers={"Authorization": f"Bearer {_access_token(cfg)}"},
        json={"message": {"subject": subject,
                          "body": {"contentType": "HTML", "content": html_body},
                          "toRecipients": [{"emailAddress": {"address": a}} for a in to]},
              "saveToSentItems": True},
        timeout=30)
    if r.status_code != 202:
        code = r.json().get("error", {}).get("code", "") if r.content else ""
        raise RuntimeError(f"Outlook sendMail failed: HTTP {r.status_code} {code}")
