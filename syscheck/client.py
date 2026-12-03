"""Thin read-only HTTP client for UniFi OS consoles (Cloud Key, ENVR, UDM...).

Authenticates with a UniFi OS API key (Settings -> Control Plane -> Integrations)
sent as the X-API-KEY header. Works for both the official Integration API
(/proxy/<app>/integration/v1/...) and the classic Network endpoints
(/proxy/network/api/s/<site>/...) on current Network versions.
"""
from __future__ import annotations

from typing import Any

import requests
import urllib3


class UniFiError(RuntimeError):
    pass


class UniFiClient:
    def __init__(self, base_url: str, api_key: str, verify_ssl: bool = False, timeout: int = 30):
        if not base_url:
            raise UniFiError("Console URL is not set")
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.session = requests.Session()
        self.session.headers["Accept"] = "application/json"
        if api_key:
            self.session.headers["X-API-KEY"] = api_key
        self.session.verify = verify_ssl
        if not verify_ssl:
            # Consoles ship with self-signed certificates.
            urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

    def login(self, username: str, password: str) -> None:
        """Optional: sign in with a read-only local account to reach endpoints the
        API key can't (e.g. Protect's storage details). Session cookie + CSRF token
        are kept on this client alongside the API key."""
        try:
            r = self.session.post(
                f"{self.base_url}/api/auth/login",
                json={"username": username, "password": password, "rememberMe": False},
                timeout=self.timeout,
            )
        except requests.RequestException as e:
            raise UniFiError(f"login: {e.__class__.__name__}: {e}") from e
        if r.status_code != 200:
            raise UniFiError(f"login: HTTP {r.status_code}")
        token = r.headers.get("X-CSRF-Token") or r.headers.get("x-csrf-token")
        if token:
            self.session.headers["X-CSRF-Token"] = token

    def _request(self, method: str, path: str, **kw) -> Any:
        url = f"{self.base_url}{path}"
        try:
            r = self.session.request(method, url, timeout=self.timeout, **kw)
        except requests.RequestException as e:
            raise UniFiError(f"{method} {path}: {e.__class__.__name__}: {e}") from e
        if r.status_code in (401, 403):
            raise UniFiError(f"{method} {path}: HTTP {r.status_code} (the API key or account was refused, or lacks permission)")
        if r.status_code >= 400:
            raise UniFiError(f"{method} {path}: HTTP {r.status_code}")
        if not r.content:
            return None
        try:
            body = r.json()
        except ValueError as e:
            raise UniFiError(f"{method} {path}: response was not JSON") from e
        # Classic Network API wraps payloads as {"meta": {"rc": "ok"}, "data": [...]}
        if isinstance(body, dict) and "meta" in body and "data" in body:
            if body["meta"].get("rc") != "ok":
                raise UniFiError(f"{method} {path}: {body['meta'].get('msg', 'error')}")
            return body["data"]
        return body

    def get(self, path: str, **params) -> Any:
        return self._request("GET", path, params=params or None)

    def post(self, path: str, json: dict) -> Any:
        # Only used for read-only commands such as list-backups.
        return self._request("POST", path, json=json)

    def get_paged(self, path: str, limit: int = 200) -> list[dict]:
        """Integration API list endpoints return {offset, limit, count, totalCount, data}."""
        out: list[dict] = []
        offset = 0
        while True:
            page = self.get(path, offset=offset, limit=limit)
            if isinstance(page, list):
                return page
            items = page.get("data", [])
            out.extend(items)
            total = page.get("totalCount", len(out))
            offset += len(items)
            if not items or offset >= total:
                return out
