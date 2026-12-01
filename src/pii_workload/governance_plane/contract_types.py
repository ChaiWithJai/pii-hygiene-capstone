"""Installable shared types for PRD/RFC contract agents."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any, Literal

FindingResult = Literal["PASS", "FAIL", "WARNING", "NOT_VERIFIED"]
FindingSeverity = Literal["CRITICAL", "HIGH", "MEDIUM", "LOW"]


@dataclass(frozen=True)
class Requirement:
    requirement_id: str
    title: str
    severity: FindingSeverity
    source_reference: str


@dataclass(frozen=True)
class Finding:
    requirement_id: str
    title: str
    severity: FindingSeverity
    result: FindingResult
    explanation: str
    evidence: tuple[str, ...]
    remediation: str
    source_reference: str

    def to_dict(self) -> dict[str, Any]:
        result = asdict(self)
        result["evidence"] = list(self.evidence)
        return result


def overall_verdict(findings: list[Finding]) -> str:
    """Return an advisory verdict without converting warnings into passes."""
    if any(item.result == "FAIL" and item.severity == "CRITICAL" for item in findings):
        return "FAIL"
    if any(item.result in {"FAIL", "NOT_VERIFIED"} for item in findings):
        return "CONDITIONAL"
    if any(item.result == "WARNING" for item in findings):
        return "PASS_WITH_WARNINGS"
    return "PASS"


def nested(bundle: dict[str, Any], path: str, default: Any = None) -> Any:
    value: Any = bundle
    for part in path.split("."):
        if not isinstance(value, dict) or part not in value:
            return default
        value = value[part]
    return value


def finding(
    requirement: Requirement,
    result: FindingResult,
    explanation: str,
    evidence: list[str] | tuple[str, ...],
    remediation: str,
) -> Finding:
    return Finding(
        requirement_id=requirement.requirement_id,
        title=requirement.title,
        severity=requirement.severity,
        result=result,
        explanation=explanation,
        evidence=tuple(evidence),
        remediation=remediation,
        source_reference=requirement.source_reference,
    )
