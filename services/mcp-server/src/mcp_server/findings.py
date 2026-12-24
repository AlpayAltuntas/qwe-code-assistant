"""The one shape every validator reports in."""

from dataclasses import dataclass


@dataclass
class Finding:
    level: str  # "error" | "warning" | "info"
    code: str
    message: str


def has_errors(findings: list[Finding]) -> bool:
    return any(f.level == "error" for f in findings)
