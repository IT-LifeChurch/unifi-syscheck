from __future__ import annotations

from typing import Callable

from ..models import CheckResult, Status


def run_plan(section: str, plan: list[tuple[str, Callable[[], CheckResult]]]) -> list[CheckResult]:
    """Run each check; a failure in one never stops the others."""
    out = []
    for name, fn in plan:
        try:
            out.append(fn())
        except Exception as e:
            out.append(CheckResult(section, name, Status.ERROR, f"Check could not run: {e}"))
    return out
