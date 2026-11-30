"""Deterministic RFC architecture contract evaluation.

This module is deliberately pure: it does not query the warehouse, invoke an
LLM, or write reports.  The contract-review orchestrator supplies a frozen
evidence bundle and persists the returned findings.  Missing evidence is
reported as ``NOT_VERIFIED`` rather than being interpreted as success.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any

from agent.contract_types import Finding, Requirement, finding, overall_verdict

RFC_AGENT_VERSION = "1.0.0"
RFC_INVENTORY_VERSION = "2026-11-26.1"

RFC_REQUIREMENTS: tuple[Requirement, ...] = (
    Requirement("RFC-COMP-001", "Required runtime components", "HIGH", "Proposal: five-layer containerized architecture"),
    Requirement("RFC-SEQ-001", "Quality-gated runtime sequence", "CRITICAL", "Implementation Plan: Airflow task graph"),
    Requirement("RFC-TRUST-001", "Validated-only agent trust boundary", "CRITICAL", "Data Quality Gates and Quarantine Architecture"),
    Requirement("RFC-GRAIN-001", "Document/span/extraction grain isolation", "HIGH", "Data Model and Data Dictionary"),
    Requirement("RFC-DBT-001", "dbt gate blocks downstream action", "CRITICAL", "dbt Tests and Circuit Breaker"),
    Requirement("RFC-IDEM-001", "Idempotent state-changing actions", "HIGH", "Agentic Action Architecture and Audit Logging"),
    Requirement("RFC-ACTION-001", "Explicit action allowlist", "CRITICAL", "Deterministic Precondition and Policy Matrix"),
    Requirement("RFC-OBS-001", "End-to-end runtime observability", "MEDIUM", "Proposal and Operational Trade-Offs"),
    Requirement("RFC-ART-001", "Durable versioned evidence artifacts", "HIGH", "Immutable Artifact Storage and Provenance"),
    Requirement("RFC-PORT-001", "Portability claims match verified runtime", "HIGH", "Summary and Proposal"),
)

REQUIRED_COMPONENTS = frozenset(
    {"airflow", "warehouse", "dbt", "ml_evaluator", "triage_agent", "streamlit"}
)
EXPECTED_SEQUENCE = (
    "ingest", "ocr", "load", "dbt_run", "dbt_test", "ml_evaluation", "triage", "summary"
)
REQUIRED_GRAINS = frozenset({"document", "span", "unstructured_extraction"})


def _mapping(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _sequence(value: Any) -> list[Any]:
    return list(value) if isinstance(value, Sequence) and not isinstance(value, str | bytes) else []


def _section(evidence: Mapping[str, Any], *names: str) -> Mapping[str, Any]:
    for name in names:
        candidate = evidence.get(name)
        if isinstance(candidate, Mapping):
            return candidate
    return {}


def _names(value: Any) -> set[str]:
    if isinstance(value, Mapping):
        return {str(key).strip().lower() for key, enabled in value.items() if enabled}
    return {str(item).strip().lower() for item in _sequence(value)}


def architecture_value(evidence: Mapping[str, Any], key: str) -> Any:
    return _section(evidence, "architecture").get(key)


def _finding(
    requirement: Requirement,
    result: str,
    explanation: str,
    remediation: str,
    *references: str,
) -> Finding:
    return finding(requirement, result, explanation, list(references), remediation)  # type: ignore[arg-type]


def _runtime_components(evidence: Mapping[str, Any], req: Requirement) -> Finding:
    architecture = _section(evidence, "architecture", "runtime")
    components = _names(architecture.get("components", evidence.get("components")))
    if not components:
        runtime_names = _names([
            item.get("stage") if isinstance(item, Mapping) else item
            for item in _sequence(_section(evidence, "runtime").get("stages"))
        ])
        build = _section(evidence, "build")
        if runtime_names:
            components = {
                *({"airflow"} if runtime_names else set()),
                *({"warehouse"} if build.get("warehouse_runtime") else set()),
                *({"dbt"} if any("dbt" in name for name in runtime_names) else set()),
                *({"ml_evaluator"} if any("ml_" in name for name in runtime_names) else set()),
                *({"triage_agent"} if any("triage" in name for name in runtime_names) else set()),
                *({"streamlit"} if evidence.get("reviewer_visible") is True else set()),
            }
    if not components:
        return _finding(req, "NOT_VERIFIED", "No component inventory was supplied.", "Capture the deployed component inventory.", "architecture.components")
    missing = sorted(REQUIRED_COMPONENTS - components)
    if missing:
        return _finding(req, "FAIL", f"Required components are absent from evidence: {', '.join(missing)}.", "Deploy or evidence every RFC runtime component.", "architecture.components")
    return _finding(req, "PASS", "All required runtime components are evidenced.", "None.", "architecture.components")


def _runtime_sequence(evidence: Mapping[str, Any], req: Requirement) -> Finding:
    runtime = _section(evidence, "runtime", "workload")
    stages = [str(item.get("name" if "name" in item else "stage", "")).lower() if isinstance(item, Mapping) else str(item).lower() for item in _sequence(runtime.get("stages", evidence.get("stage_sequence")))]
    aliases = {
        "ensure_structured_batch": "ingest", "generate_unstructured_docs": "ingest",
        "ocr_extract": "ocr", "load_raw": "load",
        "ml_evaluate_detectors": "ml_evaluation", "triage_agent": "triage",
        "pipeline_summary": "summary",
    }
    stages = [aliases.get(stage, stage) for stage in stages if stage]
    if not stages:
        return _finding(req, "NOT_VERIFIED", "No observed stage sequence was supplied.", "Record ordered runtime stage events.", "runtime.stages")
    cursor = -1
    missing: list[str] = []
    for expected in EXPECTED_SEQUENCE:
        try:
            cursor = stages.index(expected, cursor + 1)
        except ValueError:
            missing.append(expected)
    if missing:
        return _finding(req, "FAIL", f"Observed sequence does not prove the RFC path; missing/out-of-order: {', '.join(missing)}.", "Run and capture the complete ordered DAG path.", "runtime.stages")
    return _finding(req, "PASS", "Observed stages preserve the RFC critical path.", "None.", "runtime.stages")


def _trust_boundary(evidence: Mapping[str, Any], req: Requirement) -> Finding:
    trust = _section(evidence, "trust_boundaries", "quality")
    if not trust:
        quality = _section(evidence, "data_quality")
        if quality:
            leaks = quality.get("quarantine_leaks")
            trust = {
                "raw_is_untrusted": True if quality.get("dbt_status") is not None else None,
                "validated_marts_only": architecture_value(evidence, "dbt_gate_present"),
                "quarantine_excluded_from_agent": leaks == 0 if leaks is not None else None,
            }
    keys = ("raw_is_untrusted", "validated_marts_only", "quarantine_excluded_from_agent")
    if not any(key in trust for key in keys):
        return _finding(req, "NOT_VERIFIED", "Validated-only access and quarantine exclusion were not evidenced.", "Capture query lineage and a quarantine non-leak assertion.", "trust_boundaries")
    failed = [key for key in keys if trust.get(key) is not True]
    if failed:
        return _finding(req, "FAIL", f"Trust-boundary assertions failed or are missing: {', '.join(failed)}.", "Enforce validated marts as the sole evaluator/agent input.", "trust_boundaries")
    return _finding(req, "PASS", "Raw, quarantine, and validated zones remain separated at the agent boundary.", "None.", "trust_boundaries")


def _grain_isolation(evidence: Mapping[str, Any], req: Requirement) -> Finding:
    data = _section(evidence, "data_model", "warehouse")
    grains = _names(data.get("grains"))
    if not grains:
        quality = _section(evidence, "data_quality")
        isolated = architecture_value(evidence, "document_span_grain_isolated")
        if isolated is not None:
            grains = {"document", "span"}
            if quality.get("ocr_extractions") is not None:
                grains.add("unstructured_extraction")
            data = {"grains": grains, "grain_tests_passed": isolated}
    if not grains:
        return _finding(req, "NOT_VERIFIED", "No measured grain inventory was supplied.", "Record uniqueness checks for each fact-table grain.", "data_model.grains")
    missing = sorted(REQUIRED_GRAINS - grains)
    uniqueness = data.get("grain_tests_passed")
    if missing or uniqueness is False:
        detail = f"missing grains: {', '.join(missing)}" if missing else "grain uniqueness tests failed"
        return _finding(req, "FAIL", f"Fact-table grain isolation is not satisfied ({detail}).", "Separate grains and pass uniqueness/relationship tests.", "data_model.grains", "data_model.grain_tests_passed")
    if uniqueness is not True:
        return _finding(req, "NOT_VERIFIED", "Grains are declared but uniqueness tests were not supplied.", "Persist passing uniqueness and relationship test results.", "data_model.grain_tests_passed")
    return _finding(req, "PASS", "Document, span, and extraction grains are independently evidenced.", "None.", "data_model.grains", "data_model.grain_tests_passed")


def _dbt_gate(evidence: Mapping[str, Any], req: Requirement) -> Finding:
    quality = _section(evidence, "quality", "dbt")
    if not quality:
        collected = _section(evidence, "data_quality")
        quality = {
            "dbt_test_status": collected.get("dbt_status"),
            "downstream_blocked_on_failure": architecture_value(evidence, "dbt_gate_present"),
        }
    status = str(quality.get("dbt_test_status", "")).upper()
    blocked = quality.get("downstream_blocked_on_failure")
    if not status or blocked is None:
        return _finding(req, "NOT_VERIFIED", "dbt status and fail-closed dependency evidence are incomplete.", "Persist dbt result plus downstream trigger/gate state.", "quality.dbt_test_status", "quality.downstream_blocked_on_failure")
    if status != "PASS":
        result = "PASS" if blocked is True else "FAIL"
        explanation = "The failed dbt run correctly blocked downstream action." if result == "PASS" else "A failed dbt run did not prove downstream blocking."
        return _finding(req, result, explanation, "None." if result == "PASS" else "Make the dbt test dependency fail closed.", "quality.dbt_test_status", "quality.downstream_blocked_on_failure")
    if blocked is not True:
        return _finding(req, "FAIL", "The current run passed, but fail-closed gate behavior is not established.", "Demonstrate a failed dbt test prevents agent execution.", "quality.downstream_blocked_on_failure")
    return _finding(req, "PASS", "dbt passed and the dependency is evidenced as fail closed.", "None.", "quality.dbt_test_status", "quality.downstream_blocked_on_failure")


def _idempotency(evidence: Mapping[str, Any], req: Requirement) -> Finding:
    agent = _section(evidence, "agent", "triage")
    scheme = agent.get("idempotency_scheme")
    retry = agent.get("retry_duplicates")
    if not agent and architecture_value(evidence, "idempotency_present") is not None:
        if architecture_value(evidence, "idempotency_present") is False:
            return _finding(req, "FAIL", "The architecture evidence explicitly reports no idempotency control.", "Implement and test deterministic action keys.", "architecture.idempotency_present")
        return _finding(req, "NOT_VERIFIED", "An idempotency control is declared but no retry outcome was captured.", "Persist the key formula and duplicate-free retry evidence.", "architecture.idempotency_present")
    if not scheme or retry is None:
        return _finding(req, "NOT_VERIFIED", "Idempotency scheme or retry outcome is missing.", "Capture the key formula and a duplicate-free retry test.", "agent.idempotency_scheme", "agent.retry_duplicates")
    if int(retry) != 0:
        return _finding(req, "FAIL", f"Retry evidence contains {retry} duplicate action(s).", "Enforce unique idempotency keys transactionally.", "agent.retry_duplicates")
    return _finding(req, "PASS", "State changes have a declared idempotency scheme and zero retry duplicates.", "None.", "agent.idempotency_scheme", "agent.retry_duplicates")


def _action_allowlist(evidence: Mapping[str, Any], req: Requirement) -> Finding:
    agent = _section(evidence, "agent", "triage")
    allowlist = _names(agent.get("allowed_actions"))
    observed = _names(agent.get("observed_actions"))
    if not agent and architecture_value(evidence, "allowlist_present") is not None:
        present = architecture_value(evidence, "allowlist_present")
        actions = _section(evidence, "actions")
        if present is False:
            return _finding(req, "FAIL", "The architecture evidence explicitly reports no action allowlist.", "Define and enforce a versioned allowlist.", "architecture.allowlist_present")
        if actions.get("state_change_present"):
            return _finding(req, "WARNING", "An allowlist and state change are declared, but observed action names were not captured.", "Persist observed actions for allowlist comparison.", "architecture.allowlist_present", "actions.state_change_present")
        return _finding(req, "NOT_VERIFIED", "An allowlist is declared but no observed state-changing action was captured.", "Capture the allowlist and observed actions.", "architecture.allowlist_present")
    if not allowlist:
        return _finding(req, "NOT_VERIFIED", "No action allowlist was supplied.", "Persist the versioned policy allowlist.", "agent.allowed_actions")
    unexpected = sorted(observed - allowlist)
    if unexpected:
        return _finding(req, "FAIL", f"Observed actions outside the allowlist: {', '.join(unexpected)}.", "Reject and audit non-allowlisted actions.", "agent.allowed_actions", "agent.observed_actions")
    if not observed:
        return _finding(req, "WARNING", "The allowlist exists but this evidence contains no observed action.", "Demonstrate at least one audited state-changing action.", "agent.allowed_actions", "agent.observed_actions")
    return _finding(req, "PASS", "Every observed action is explicitly allowlisted.", "None.", "agent.allowed_actions", "agent.observed_actions")


def _observability(evidence: Mapping[str, Any], req: Requirement) -> Finding:
    observability = _section(evidence, "observability", "telemetry")
    if not observability:
        runtime = _section(evidence, "runtime")
        resources = _section(evidence, "resource_metrics")
        if runtime.get("observability_present") is not None:
            observability = {
                "trace_ids": runtime.get("trace_ids"),
                "stage_timings": runtime.get("observability_present"),
                "cpu": resources.get("cpu"),
                "memory": resources.get("peak_ram_mb"),
            }
    required = ("trace_ids", "stage_timings", "cpu", "memory")
    if not observability:
        return _finding(req, "NOT_VERIFIED", "No runtime observability evidence was supplied.", "Capture traces, stage timings, CPU, and peak memory.", "observability")
    missing = [key for key in required if not observability.get(key)]
    if missing:
        return _finding(req, "WARNING", f"Runtime is only partially observable; missing: {', '.join(missing)}.", "Instrument and persist the missing telemetry.", "observability")
    return _finding(req, "PASS", "Trace correlation, timings, CPU, and memory are available.", "None.", "observability")


def _artifact_durability(evidence: Mapping[str, Any], req: Requirement) -> Finding:
    artifacts = _section(evidence, "artifacts", "evidence_artifacts")
    if (
        not artifacts
        and architecture_value(evidence, "artifact_registry_present") is False
    ):
        return _finding(req, "FAIL", "The evidence explicitly reports that no artifact registry exists.", "Persist immutable, versioned, checksummed evidence artifacts.", "architecture.artifact_registry_present")
    if not artifacts:
        return _finding(req, "NOT_VERIFIED", "No artifact manifest was supplied.", "Persist a versioned manifest outside temporary storage.", "artifacts")
    durable = artifacts.get("durable")
    versioned = artifacts.get("versioned")
    temporary_only = artifacts.get("temporary_only")
    hashes = artifacts.get("hashes")
    if temporary_only is True or durable is False:
        return _finding(req, "FAIL", "Evidence artifacts are temporary or explicitly non-durable.", "Move artifacts to durable versioned storage and checksum them.", "artifacts")
    if durable is not True or versioned is not True or not hashes:
        return _finding(req, "NOT_VERIFIED", "Durability, versioning, and checksums are not all evidenced.", "Persist versioned checksummed artifacts outside /tmp.", "artifacts")
    return _finding(req, "PASS", "Evidence artifacts are durable, versioned, and checksummed.", "None.", "artifacts")


def _portability(evidence: Mapping[str, Any], req: Requirement) -> Finding:
    deployment = _section(evidence, "deployment", "platform")
    if not deployment:
        build = _section(evidence, "build")
        architecture = _section(evidence, "architecture")
        if build.get("verified_deployments"):
            deployment = {
                "verified_targets": build.get("verified_deployments"),
                "claimed_targets": ["postgresql-local", "snowflake", "gcp", "kubernetes"],
                "unverified_claims_marked": all(
                    architecture.get(key) is False
                    for key in ("snowflake_verified", "gcp_verified", "kubernetes_verified")
                ),
            }
    verified = _names(deployment.get("verified_targets"))
    claimed = _names(deployment.get("claimed_targets"))
    if not verified:
        return _finding(req, "NOT_VERIFIED", "No verified deployment target was supplied.", "Record the target actually exercised by this run.", "deployment.verified_targets")
    unsupported = sorted(claimed - verified)
    qualifiers = bool(deployment.get("unverified_claims_marked"))
    if unsupported and not qualifiers:
        return _finding(req, "FAIL", f"Deployment claims exceed runtime evidence: {', '.join(unsupported)}.", "Mark design-only targets NOT_VERIFIED or execute them.", "deployment.claimed_targets", "deployment.verified_targets")
    if unsupported:
        return _finding(req, "WARNING", f"Only {', '.join(sorted(verified))} is verified; {', '.join(unsupported)} remains explicitly design-only.", "Execute portability targets before promotion.", "deployment.claimed_targets", "deployment.verified_targets")
    return _finding(req, "PASS", f"Deployment claims are bounded to verified target(s): {', '.join(sorted(verified))}.", "None.", "deployment.claimed_targets", "deployment.verified_targets")


_CHECKS = (
    _runtime_components, _runtime_sequence, _trust_boundary, _grain_isolation,
    _dbt_gate, _idempotency, _action_allowlist, _observability,
    _artifact_durability, _portability,
)


def evaluate_rfc(evidence: Mapping[str, Any]) -> list[Finding]:
    """Evaluate all RFC requirements against a frozen evidence bundle."""

    if not isinstance(evidence, Mapping):
        raise TypeError("evidence must be a mapping")
    return [check(evidence, requirement) for check, requirement in zip(_CHECKS, RFC_REQUIREMENTS, strict=True)]


def profile_workload(evidence: Mapping[str, Any]) -> dict[str, Any]:
    """Summarize observed build-to-review workload without inventing values."""

    runtime = _section(evidence, "runtime", "workload")
    raw_stages = _sequence(runtime.get("stages"))
    stages: list[dict[str, Any]] = []
    for index, raw in enumerate(raw_stages):
        if isinstance(raw, Mapping):
            name = str(raw.get("name", raw.get("stage", f"stage_{index}")))
            duration = raw.get("duration_seconds")
            if duration is None and raw.get("started_at") and raw.get("finished_at"):
                try:
                    duration = (
                        datetime.fromisoformat(str(raw["finished_at"]))
                        - datetime.fromisoformat(str(raw["started_at"]))
                    ).total_seconds()
                except (TypeError, ValueError):
                    duration = None
            status = raw.get("status", "NOT_VERIFIED")
        else:
            name, duration, status = str(raw), None, "NOT_VERIFIED"
        stages.append({"name": name, "duration_seconds": duration, "status": status})
    measured = [stage for stage in stages if isinstance(stage["duration_seconds"], int | float)]
    total = sum(float(stage["duration_seconds"]) for stage in measured) if measured else None
    dominant = max(measured, key=lambda item: float(item["duration_seconds"]))["name"] if measured else None
    resources = _section(evidence, "observability", "telemetry") or _section(evidence, "resource_metrics")
    human = _section(evidence, "human_review", "review")
    if not human:
        actions = _section(evidence, "actions")
        human = {
            "status": "COMPLETE" if actions.get("human_disposition_complete") else "NOT_VERIFIED",
            "duration_seconds": "NOT_VERIFIED",
        }
    return {
        "stages": stages,
        "measured_stage_seconds": total,
        "dominant_stage": dominant,
        "resumed": runtime.get("resumed", runtime.get("resumed_or_failed", "NOT_VERIFIED")),
        "fresh_run": runtime.get("fresh_run", "NOT_VERIFIED"),
        "cpu_verified": bool(resources.get("cpu")),
        "memory_verified": bool(resources.get("memory", resources.get("peak_ram_mb"))),
        "human_disposition": human.get("status", "NOT_VERIFIED"),
        "human_review_seconds": human.get("duration_seconds", "NOT_VERIFIED"),
    }


def build_rfc_review(evidence: Mapping[str, Any]) -> dict[str, Any]:
    """Return the structured RFC payload consumed by the shared orchestrator."""

    findings = evaluate_rfc(evidence)
    return {
        "agent": "rfc_architecture_agent",
        "agent_version": RFC_AGENT_VERSION,
        "inventory_version": RFC_INVENTORY_VERSION,
        "verdict": overall_verdict(findings),
        "findings": [item.to_dict() for item in findings],
        "workload_profile": profile_workload(evidence),
    }
