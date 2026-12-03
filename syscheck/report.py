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
    def summary_title(self) -> str:
        return self.title.replace("UniFi weekly system check", "UniFi weekly summary", 1)

    def routes(self) -> list[CheckResult]:
        return [r for r in self.results if r.name.startswith("Route:")]

    def summary_items(self, checks: list[str]) -> tuple[list[CheckResult], list[CheckResult]]:
        """(problems, key results): every non-pass item, plus the chosen checks that passed.
        Route traces are shown in their own section, so they're excluded here."""
        problems = [r for r in self.attention() if not r.name.startswith("Route:")]
        wanted = {c.lower() for c in checks}
        key = [r for r in self.results if r.status == Status.PASS and r.name.lower() in wanted]
        return problems, key

    def to_summary_markdown(self, checks: list[str]) -> str:
        problems, key = self.summary_items(checks)
        lines = [f"# {self.summary_title()}", ""]
        if self.routes():
            lines += ["## Routes", ""]
            for r in self.routes():
                lines.append(f"- {ICON[r.status]} **{r.name.removeprefix('Route: ')}**: {r.summary}")
                lines += [f"    - {d}" for d in r.details]
            lines.append("")
        if problems:
            lines += ["## Needs attention", ""]
            for r in problems:
                lines.append(f"- {ICON[r.status]} **{r.section} / {r.name}**: {r.summary}")
                lines += [f"    - {d}" for d in r.details[:10]]
                if len(r.details) > 10:
                    lines.append(f"    - ...and {len(r.details) - 10} more (see full report)")
            lines.append("")
        else:
            lines += ["Everything passed. ✅", ""]
        if key:
            lines += ["## Key results", ""]
            lines += [f"- {ICON[r.status]} **{r.name}**: {r.summary}" for r in key]
            lines.append("")
        lines.append("The full breakdown was sent in a separate email.")
        return "\n".join(lines)

    def to_summary_html(self, checks: list[str]) -> str:
        e = html.escape
        problems, key = self.summary_items(checks)
        parts = [f"<h2 style='font-family:sans-serif'>{e(self.summary_title())}</h2>"]

        def rows(items, show_details, limit=10):
            out = ["<table style='font-family:sans-serif;border-collapse:collapse;width:100%'>"]
            for r in items:
                det = r.details[:limit] if show_details else []
                more = len(r.details) - limit if show_details and len(r.details) > limit else 0
                det_html = "<br>".join(e(d) for d in det) + (f"<br>…and {more} more (see full report)" if more else "")
                out.append(
                    "<tr style='border-top:1px solid #ddd;vertical-align:top'>"
                    f"<td style='padding:6px;color:{COLOR[r.status]};font-weight:bold;white-space:nowrap'>"
                    f"{r.status.value.upper()}</td>"
                    f"<td style='padding:6px'><b>{e(r.section)} / {e(r.name)}</b>: {e(r.summary)}"
                    f"{'<br><span style=\"color:#555;font-size:90%\">' + det_html + '</span>' if det_html else ''}</td></tr>")
            out.append("</table>")
            return "".join(out)

        if self.routes():
            parts.append("<h3 style='font-family:sans-serif'>Routes</h3>" + rows(self.routes(), True, limit=50))
        if problems:
            parts.append("<h3 style='font-family:sans-serif'>Needs attention</h3>" + rows(problems, True))
        else:
            parts.append("<p style='font-family:sans-serif;color:#1a7f37;font-weight:bold'>Everything passed.</p>")
        if key:
            parts.append("<h3 style='font-family:sans-serif'>Key results</h3>" + rows(key, False))
        parts.append("<p style='font-family:sans-serif;color:#555'>The full breakdown was sent in a separate email.</p>")
        return "<html><body>" + "".join(parts) + "</body></html>"

    def to_json(self) -> str:
        return json.dumps({
            "started": self.started.isoformat(),
            "overall": self.overall.value,
            "counts": self.counts(),
            "results": [r.to_dict() for r in self.results],
        }, indent=2)
