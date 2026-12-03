"""Configuration, read only from environment variables (never hard-code secrets)."""
from __future__ import annotations

import os
from dataclasses import dataclass, field


def _bool(name: str, default: bool) -> bool:
    v = os.environ.get(name)
    if v is None or v == "":
        return default
    return v.strip().lower() in {"1", "true", "yes", "on"}


def _int(name: str, default: int) -> int:
    v = os.environ.get(name)
    return int(v) if v else default


def _list(name: str) -> list[str]:
    return [x.strip() for x in os.environ.get(name, "").split(",") if x.strip()]


@dataclass
class Thresholds:
    device_cpu_warn: int = 85            # percent
    device_mem_warn: int = 90            # percent
    recent_restart_hours: int = 24 * 7   # uptime below this = restarted this week
    wan_latency_warn_ms: int = 80
    wan_loss_warn_pct: float = 2.0
    backup_max_age_days: int = 7
    storage_used_warn_pct: int = 90
    retention_min_days: int = 14
    sensor_battery_warn_pct: int = 20
    lookback_days: int = 7
    speedtest_max_age_days: int = 8
    min_down_mbps: int = 0               # 0 = don't judge speed, just report it
    min_up_mbps: int = 0
    port_error_warn: int = 1000          # rx+tx errors on one port
    port_error_rate_warn: float = 0.01   # ...and errors are at least this % of the port's packets
    error_growth_warn: int = 100         # Wednesday card: new errors on one port since last check
    ap_satisfaction_warn: int = 70       # percent
    link_min_mbps: int = 1000            # every device's path to the gateway
    sfp_min_mbps: int = 10000            # every active SFP/SFP+ port


# Checks whose one-line result is always shown in the summary email
# (in addition to every problem). Override with SYSCHECK_SUMMARY_CHECKS.
DEFAULT_SUMMARY_CHECKS = (
    "Device status", "Link speeds", "Internet (WAN)", "Internet speed test",
    "Clients", "Backups", "Cameras online",
)


@dataclass
class Config:
    # UniFi Network (Cloud Key)
    network_url: str = ""
    network_api_key: str = ""
    network_site: str = "default"
    network_username: str = ""         # fallback when API keys aren't available
    network_password: str = ""
    # UniFi Protect (ENVR)
    protect_url: str = ""
    protect_api_key: str = ""
    protect_username: str = ""         # optional read-only local account
    protect_password: str = ""
    verify_ssl: bool = False
    timeout: int = 30
    # Report delivery
    report_dir: str = "reports"
    webhook_url: str = ""              # Slack / Teams / Discord incoming webhook
    discord_full_url: str = ""         # Discord webhook for the full report
    discord_summary_url: str = ""      # Discord webhook for the route summary (defaults to the full one)
    discord_alert_url: str = ""        # live offline alerts (defaults to the summary webhook)
    watch_enabled: bool = True
    healthcheck_url: str = ""          # outside "is it alive" monitor ping URL (healthchecks.io)
    extra_route_checks: list[str] = field(default_factory=list)  # e.g. ["Wed 17:30"]
    announce_restarts: bool = False    # post a message after a normal (clean) shutdown/restart too
    watch_interval: int = 120          # seconds between live checks
    watch_devices: list[str] = field(default_factory=list)
    # Microsoft 365 via Graph (preferred for Outlook / Exchange Online)
    graph_tenant_id: str = ""
    graph_client_id: str = ""
    graph_client_secret: str = ""
    graph_sender: str = ""             # mailbox the emails are sent from (app-secret mode)
    graph_token_file: str = "data/outlook-token.json"   # one-time sign-in mode
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_password: str = ""
    smtp_from: str = ""
    email_to: list[str] = field(default_factory=list)           # full report
    summary_email_to: list[str] = field(default_factory=list)   # short summary
    summary_checks: list[str] = field(default_factory=lambda: list(DEFAULT_SUMMARY_CHECKS))
    routes: list[str] = field(default_factory=list)              # device names to trace from the gateway
    # Schedule
    timezone: str = "America/Los_Angeles"
    schedule_weekday: int = 6          # Monday=0 ... Sunday=6
    schedule_time: str = "05:30"
    thresholds: Thresholds = field(default_factory=Thresholds)

    @property
    def use_graph(self) -> bool:
        return all([self.graph_tenant_id, self.graph_client_id, self.graph_client_secret, self.graph_sender])

    @property
    def use_signed_in(self) -> bool:
        """One-time sign-in mode: client ID but no secret, and a saved sign-in."""
        import os.path
        return bool(self.graph_client_id) and not self.graph_client_secret and os.path.exists(self.graph_token_file)

    @property
    def email_ready(self) -> bool:
        return self.use_graph or self.use_signed_in or bool(self.smtp_host)

    @classmethod
    def from_env(cls) -> "Config":
        t = Thresholds(
            device_cpu_warn=_int("SYSCHECK_DEVICE_CPU_WARN", 85),
            device_mem_warn=_int("SYSCHECK_DEVICE_MEM_WARN", 90),
            backup_max_age_days=_int("SYSCHECK_BACKUP_MAX_AGE_DAYS", 7),
            storage_used_warn_pct=_int("SYSCHECK_STORAGE_WARN_PCT", 90),
            retention_min_days=_int("SYSCHECK_RETENTION_MIN_DAYS", 14),
            sensor_battery_warn_pct=_int("SYSCHECK_SENSOR_BATTERY_WARN", 20),
            min_down_mbps=_int("SYSCHECK_MIN_DOWN_MBPS", 0),
            min_up_mbps=_int("SYSCHECK_MIN_UP_MBPS", 0),
            port_error_warn=_int("SYSCHECK_PORT_ERROR_WARN", 1000),
            port_error_rate_warn=float(os.environ.get("SYSCHECK_PORT_ERROR_RATE_WARN") or 0.01),
            error_growth_warn=_int("SYSCHECK_ERROR_GROWTH_WARN", 100),
            ap_satisfaction_warn=_int("SYSCHECK_AP_SATISFACTION_WARN", 70),
            link_min_mbps=_int("SYSCHECK_LINK_MIN_MBPS", 1000),
            sfp_min_mbps=_int("SYSCHECK_SFP_MIN_MBPS", 10000),
        )
        return cls(
            network_url=os.environ.get("UNIFI_NETWORK_URL", "").rstrip("/"),
            network_api_key=os.environ.get("UNIFI_NETWORK_API_KEY", ""),
            network_site=os.environ.get("UNIFI_NETWORK_SITE", "default"),
            network_username=os.environ.get("UNIFI_NETWORK_USERNAME", ""),
            network_password=os.environ.get("UNIFI_NETWORK_PASSWORD", ""),
            protect_url=os.environ.get("UNIFI_PROTECT_URL", "").rstrip("/"),
            protect_api_key=os.environ.get("UNIFI_PROTECT_API_KEY", ""),
            protect_username=os.environ.get("UNIFI_PROTECT_USERNAME", ""),
            protect_password=os.environ.get("UNIFI_PROTECT_PASSWORD", ""),
            verify_ssl=_bool("UNIFI_VERIFY_SSL", False),
            timeout=_int("UNIFI_TIMEOUT", 30),
            report_dir=os.environ.get("SYSCHECK_REPORT_DIR", "reports"),
            webhook_url=os.environ.get("SYSCHECK_WEBHOOK_URL", ""),
            discord_full_url=os.environ.get("DISCORD_WEBHOOK_FULL", ""),
            discord_summary_url=os.environ.get("DISCORD_WEBHOOK_SUMMARY", "") or os.environ.get("DISCORD_WEBHOOK_FULL", ""),
            discord_alert_url=(os.environ.get("DISCORD_WEBHOOK_ALERTS", "") or os.environ.get("DISCORD_WEBHOOK_SUMMARY", "")
                               or os.environ.get("DISCORD_WEBHOOK_FULL", "")),
            watch_enabled=_bool("SYSCHECK_WATCH", True),
            healthcheck_url=os.environ.get("HEALTHCHECK_URL", ""),
            extra_route_checks=_list("SYSCHECK_EXTRA_ROUTE_CHECKS"),
            announce_restarts=_bool("SYSCHECK_ANNOUNCE_RESTARTS", False),
            watch_interval=max(60, _int("SYSCHECK_WATCH_INTERVAL", 120)),
            watch_devices=_list("SYSCHECK_WATCH_DEVICES"),
            graph_tenant_id=os.environ.get("GRAPH_TENANT_ID", ""),
            graph_client_id=os.environ.get("GRAPH_CLIENT_ID", ""),
            graph_client_secret=os.environ.get("GRAPH_CLIENT_SECRET", ""),
            graph_sender=os.environ.get("GRAPH_SENDER", ""),
            graph_token_file=os.environ.get("GRAPH_TOKEN_FILE", "data/outlook-token.json"),
            smtp_host=os.environ.get("SMTP_HOST", ""),
            smtp_port=_int("SMTP_PORT", 587),
            smtp_user=os.environ.get("SMTP_USER", ""),
            smtp_password=os.environ.get("SMTP_PASSWORD", ""),
            smtp_from=os.environ.get("SMTP_FROM", ""),
            email_to=_list("SYSCHECK_EMAIL_TO"),
            summary_email_to=_list("SYSCHECK_SUMMARY_EMAIL_TO"),
            summary_checks=_list("SYSCHECK_SUMMARY_CHECKS") or list(DEFAULT_SUMMARY_CHECKS),
            # Routes are separated by ";" and hops by ">", e.g.
            # "Gateway Pro > Main-Aggregation > Main FOH-24; Gateway Pro > ... > Studio - 24"
            routes=[r.strip() for r in os.environ.get("SYSCHECK_ROUTES", "").split(";") if r.strip()],
            timezone=os.environ.get("SYSCHECK_TZ", "America/Los_Angeles"),
            schedule_weekday=_int("SYSCHECK_WEEKDAY", 6),
            schedule_time=os.environ.get("SYSCHECK_TIME", "05:30"),
            thresholds=t,
        )
