"""Result types shared by every check."""
from __future__ import annotations

from dataclasses import dataclass, field, asdict
from enum import Enum


class Status(str, Enum):
    PASS = "pass"
    WARN = "warn"
    FAIL = "fail"
    ERROR = "error"  # the check itself could not run

    @property
    def rank(self) -> int:
        return {"pass": 0, "warn": 1, "fail": 2, "error": 2}[self.value]


@dataclass
class CheckResult:
    section: str          # e.g. "Network", "Protect"
    name: str             # e.g. "Offline devices"
    status: Status
    summary: str          # one line
    details: list[str] = field(default_factory=list)
    data: dict = field(default_factory=dict)   # structured extras (e.g. route speeds)

    def to_dict(self) -> dict:
        d = asdict(self)
        d["status"] = self.status.value
        return d


def worst(results: list[CheckResult]) -> Status:
    if not results:
        return Status.PASS
    return max((r.status for r in results), key=lambda s: s.rank)
