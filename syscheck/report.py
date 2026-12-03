"""Turn check results into a report (Markdown, HTML, JSON)."""
from __future__ import annotations

import html
import json
from dataclasses import dataclass
from datetime import datetime

from .models import CheckResult, Status, worst

ICON = {Status.PASS: "✅", Status.WARN: "⚠️", Status.FAIL: "❌", Status.ERROR: "❗"}
COLOR = {Status.PASS: "#1a7f37", Status.WARN: "#9a6700", Status.FAIL: "#cf222e", Status.ERROR: "#cf222e"}


@dataclass
class Report:
    started: datetime
    results: list[CheckResult]

    @property
    def overall(self) -> Status:
        return worst(self.results)

    def counts(self) -> dict[str, int]:
        out = {s.value: 0 for s in Status}
        for r in self.results:
            out[r.status.value] += 1
        return out

    @property
    def title(self) -> str:
        c = self.counts()
        problems = c["fail"] + c["error"]
        if problems:
            verdict = f"{problems} problem(s), {c['warn']} warning(s)"
        elif c["warn"]:
            verdict = f"{c['warn']} warning(s)"
        else:
            verdict = "all clear"
        return f"UniFi weekly system check {self.started:%a %b %-d}: {verdict}"

    def sections(self) -> dict[str, list[CheckResult]]:
        out: dict[str, list[CheckResult]] = {}
        for r in self.results:
            out.setdefault(r.section, []).append(r)
        return out

    def attention(self) -> list[CheckResult]:
        return sorted((r for r in self.results if r.status != Status.PASS), key=lambda r: -r.status.rank)

    def to_markdown(self) -> str:
        lines = [f"# {self.title}", "", f"Run at {self.started:%Y-%m-%d %H:%M %Z}", ""]
        att = self.attention()
        if att:
            lines += ["## Needs attention", ""]
            lines += [f"- {ICON[r.status]} **{r.section} / {r.name}**: {r.summary}" for r in att]
            lines.append("")
        for section, items in self.sections().items():
            lines += [f"## {section}", ""]
            for r in items:
                lines.append(f"- {ICON[r.status]} **{r.name}**: {r.summary}")
                lines += [f"    - {d}" for d in r.details]
            lines.append("")
        return "\n".join(lines)

    def to_html(self) -> str:
        e = html.escape
        parts = [f"<h2 style='font-family:sans-serif'>{e(self.title)}</h2>",
                 f"<p style='font-family:sans-serif;color:#555'>Run at {self.started:%Y-%m-%d %H:%M %Z}</p>"]
        for section, items in self.sections().items():
            parts.append(f"<h3 style='font-family:sans-serif'>{e(section)}</h3>"
                         "<table style='font-family:sans-serif;border-collapse:collapse;width:100%'>")
            for r in items:
                det = "<br>".join(e(d) for d in r.details)
                parts.append(
                    "<tr style='border-top:1px solid #ddd;vertical-align:top'>"
                    f"<td style='padding:6px;color:{COLOR[r.status]};font-weight:bold;white-space:nowrap'>"
                    f"{r.status.value.upper()}</td>"
                    f"<td style='padding:6px'><b>{e(r.name)}</b>: {e(r.summary)}"
                    f"{'<br><span style=\"color:#555;font-size:90%\">' + det + '</span>' if det else ''}</td></tr>")
            parts.append("</table>")
        return "<html><body>" + "".join(parts) + "</body></html>"

    # ---- Short summary (second email) ------------------------------------
    # ---- Email 2: route status at a glance ---------------------------------
    def routes(self) -> list[CheckResult]:
        return [r for r in self.results if r.name.startswith("Route:")]

    def routes_ok(self) -> bool:
        return all(r.status == Status.PASS for r in self.routes())

    def summary_title(self) -> str:
        bad = [r for r in self.routes() if r.status != Status.PASS]
        if not self.routes():
            verdict = "no routes configured"
        elif bad:
            verdict = f"❌ {len(bad)} path(s) need attention"
        else:
            verdict = "✅ all paths clear"
        return f"Network paths {self.started:%a %b %-d}: {verdict}"

    @staticmethod
    def _route_label(r: CheckResult) -> str:
        return "Gateway → " + r.data.get("target", r.name.removeprefix("Route: gateway -> "))

    @staticmethod
    def _route_speed(r: CheckResult) -> str:
        sp = r.data.get("slowest_mbps")
        if not isinstance(sp, (int, float)) or sp <= 0:
            return "—"
        return f"{sp / 1000:g} Gbps" if sp >= 1000 else f"{sp:g} Mbps"

    @staticmethod
    def _bad_hops(r: CheckResult) -> list[str]:
        return [d for d in r.details if "❌" in d or d.startswith("(") or r.status != Status.PASS and not r.data]

    def _other_problems(self) -> int:
        return sum(1 for r in self.results if r.status != Status.PASS and not r.name.startswith("Route:"))

    def to_summary_markdown(self, checks: list[str] | None = None) -> str:
        routes = self.routes()
        lines = [self.summary_title(), ""]
        if not routes:
            lines.append("No routes are configured (set SYSCHECK_ROUTES).")
        elif self.routes_ok():
            lines += ["All network paths are clear. Ready to go.", ""]
        else:
            lines += ["One or more network paths need attention.", ""]
        for r in routes:
            ok = r.status == Status.PASS
            lines.append(f"{'✅' if ok else '❌'}  {self._route_label(r)}  ·  {self._route_speed(r)}")
            if not ok:
                lines += [f"      {d.replace(' ❌ ', ' — ')}" for d in self._bad_hops(r)]
        other = self._other_problems()
        lines += ["", f"Full report: {other} other item(s) need attention." if other
                  else "Full report: no other issues."]
        return "\n".join(lines)

    def to_summary_html(self, checks: list[str] | None = None) -> str:
        e = html.escape
        routes = self.routes()
        ok_all = routes and self.routes_ok()
        banner_bg, banner_fg = ("#e6f4ea", "#1a7f37") if ok_all else ("#fdecea", "#cf222e")
        banner = ("All network paths are clear. Ready to go." if ok_all else
                  "One or more network paths need attention." if routes else "No routes are configured.")
        rows = []
        for r in routes:
            ok = r.status == Status.PASS
            mark = "&#9989;" if ok else "&#10060;"
            right = e(self._route_speed(r)) if ok else f"<span style='color:#cf222e'>{e(self._route_speed(r))}</span>"
            extra = "" if ok else "".join(
                f"<div style='color:#cf222e;font-size:13px;margin-top:4px'>{e(d.replace(' ❌ ', ' — '))}</div>"
                for d in self._bad_hops(r))
            rows.append(
                "<tr><td style='padding:12px 8px;border-top:1px solid #eee;font-size:20px;width:32px'>"
                f"{mark}</td><td style='padding:12px 8px;border-top:1px solid #eee;font-size:16px'>"
                f"<b>{e(self._route_label(r))}</b>{extra}</td>"
                f"<td style='padding:12px 8px;border-top:1px solid #eee;text-align:right;color:#555;"
                f"white-space:nowrap'>{right}</td></tr>")
        other = self._other_problems()
        footer = (f"Full report: {other} other item(s) need attention." if other else "Full report: no other issues.")
        return (
            "<html><body style='margin:0;padding:24px;background:#f6f8fa'>"
            "<div style='max-width:560px;margin:0 auto;background:#fff;border-radius:10px;"
            "font-family:-apple-system,Segoe UI,Roboto,sans-serif;overflow:hidden'>"
            f"<div style='background:{banner_bg};color:{banner_fg};padding:20px 24px;font-size:20px;"
            f"font-weight:600'>{e(banner)}</div>"
            f"<div style='padding:8px 16px'><table style='width:100%;border-collapse:collapse'>{''.join(rows)}</table></div>"
            f"<div style='padding:12px 24px 20px;color:#777;font-size:13px'>{e(footer)}<br>"
            f"Checked {self.started:%a %b %-d, %-I:%M %p %Z}</div>"
            "</div></body></html>")

    def to_json(self) -> str:
        return json.dumps({
            "started": self.started.isoformat(),
            "overall": self.overall.value,
            "counts": self.counts(),
            "results": [r.to_dict() for r in self.results],
        }, indent=2)
