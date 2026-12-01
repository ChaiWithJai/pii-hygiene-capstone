"""Tests for the pure RFC Architecture Agent."""

from __future__ import annotations

import pytest

from agent.rfc_architecture_agent import (
    RFC_REQUIREMENTS,
    build_rfc_review,
    evaluate_rfc,
    profile_workload,
)


def _complete_evidence() -> dict:
    return {
        "architecture": {"components": ["airflow", "warehouse", "dbt", "ml_evaluator", "triage_agent", "streamlit"]},
        "runtime": {"stages": [
            {"name": "ingest", "duration_seconds": 2, "status": "PASS"},
            {"name": "ocr", "duration_seconds": 10, "status": "PASS"},
            {"name": "load", "duration_seconds": 3, "status": "PASS"},
            {"name": "dbt_run", "duration_seconds": 4, "status": "PASS"},
            {"name": "dbt_test", "duration_seconds": 1, "status": "PASS"},
            {"name": "ml_evaluation", "duration_seconds": 5, "status": "PASS"},
            {"name": "triage", "duration_seconds": 1, "status": "PASS"},
            {"name": "summary", "duration_seconds": 1, "status": "PASS"},
        ], "resumed": False, "fresh_run": True},
        "trust_boundaries": {"raw_is_untrusted": True, "validated_marts_only": True, "quarantine_excluded_from_agent": True},
        "data_model": {"grains": ["document", "span", "unstructured_extraction"], "grain_tests_passed": True},
        "quality": {"dbt_test_status": "PASS", "downstream_blocked_on_failure": True},
        "agent": {"idempotency_scheme": "sha256(document|task|batch)", "retry_duplicates": 0, "allowed_actions": ["insert_review_queue"], "observed_actions": ["insert_review_queue"]},
        "observability": {"trace_ids": ["abc"], "stage_timings": True, "cpu": 1, "memory": 10},
        "artifacts": {"durable": True, "versioned": True, "temporary_only": False, "hashes": {"report": "abc"}},
        "deployment": {"verified_targets": ["postgresql", "docker-compose"], "claimed_targets": ["postgresql", "docker-compose"], "unverified_claims_marked": True},
        "human_review": {"status": "APPROVED", "duration_seconds": 20},
    }


def _by_id(findings: list) -> dict:
    return {item.requirement_id: item for item in findings}


def test_inventory_retains_unverified_workspace_obligations() -> None:
    assert len({req.requirement_id for req in RFC_REQUIREMENTS}) == len(RFC_REQUIREMENTS)
    findings = evaluate_rfc(_complete_evidence())
    assert len(findings) == len(RFC_REQUIREMENTS) == 13
    pending = {"RFC-WORKSPACE-001", "RFC-IDENTITY-001", "RFC-HUMAN-001"}
    assert {item.requirement_id for item in findings if item.result == "NOT_VERIFIED"} == pending
    assert all(item.result == "PASS" for item in findings if item.requirement_id not in pending)
    assert all(finding.source_reference for finding in findings)


def test_missing_evidence_is_not_inferred_as_success() -> None:
    findings = evaluate_rfc({})
    assert {finding.result for finding in findings} == {"NOT_VERIFIED"}


def test_document_count_does_not_imply_trust_boundary_failure_or_success():
    findings = _by_id(evaluate_rfc({"data_quality": {"validated_documents": 100}}))
    assert findings["RFC-TRUST-001"].result == "NOT_VERIFIED"


@pytest.mark.parametrize("field", ["cpu", "memory"])
@pytest.mark.parametrize("value", [True, False, "1", None, -1, float("nan"), float("inf"), {"peak": 1}, 10**400])
def test_observability_rejects_invalid_resource_measurements(field, value) -> None:
    evidence = _complete_evidence()
    evidence["observability"][field] = value
    finding = _by_id(evaluate_rfc(evidence))["RFC-OBS-001"]
    assert finding.result == "WARNING"
    assert field in finding.explanation


@pytest.mark.parametrize("fallback", [False, True])
def test_observability_accepts_measured_zero_resources(fallback) -> None:
    evidence = _complete_evidence()
    evidence["observability"].update(cpu=0, memory=0.0)
    if fallback:
        del evidence["observability"]
        evidence["runtime"].update(observability_present=True, trace_ids=["abc"])
        evidence["resource_metrics"] = {"cpu": 0, "peak_ram_mb": 0.0}
    assert _by_id(evaluate_rfc(evidence))["RFC-OBS-001"].result == "PASS"


def test_runtime_sequence_and_trust_boundary_fail_closed() -> None:
    evidence = _complete_evidence()
    evidence["runtime"]["stages"] = ["ingest", "triage", "dbt_test"]
    evidence["trust_boundaries"]["quarantine_excluded_from_agent"] = False
    findings = _by_id(evaluate_rfc(evidence))
    assert findings["RFC-SEQ-001"].result == "FAIL"
    assert findings["RFC-TRUST-001"].result == "FAIL"


def test_grain_and_dbt_gate_failures_are_explicit() -> None:
    evidence = _complete_evidence()
    evidence["data_model"] = {"grains": ["document", "span"], "grain_tests_passed": False}
    evidence["quality"] = {"dbt_test_status": "FAIL", "downstream_blocked_on_failure": False}
    findings = _by_id(evaluate_rfc(evidence))
    assert findings["RFC-GRAIN-001"].result == "FAIL"
    assert findings["RFC-DBT-001"].result == "FAIL"


def test_failed_dbt_is_compliant_when_agent_is_blocked() -> None:
    evidence = _complete_evidence()
    evidence["quality"] = {"dbt_test_status": "FAIL", "downstream_blocked_on_failure": True}
    finding = _by_id(evaluate_rfc(evidence))["RFC-DBT-001"]
    assert finding.result == "PASS"
    assert "correctly blocked" in finding.explanation


def test_idempotency_allowlist_and_artifact_failures() -> None:
    evidence = _complete_evidence()
    evidence["agent"]["retry_duplicates"] = 1
    evidence["agent"]["observed_actions"] = ["delete_source"]
    evidence["artifacts"] = {"durable": False, "temporary_only": True}
    findings = _by_id(evaluate_rfc(evidence))
    assert findings["RFC-IDEM-001"].result == "FAIL"
    assert findings["RFC-ACTION-001"].result == "FAIL"
    assert findings["RFC-ART-001"].result == "FAIL"


def test_partial_observability_and_honest_portability_are_warnings() -> None:
    evidence = _complete_evidence()
    evidence["observability"] = {"trace_ids": ["abc"], "stage_timings": True}
    evidence["deployment"] = {"verified_targets": ["postgresql"], "claimed_targets": ["postgresql", "snowflake", "gcp"], "unverified_claims_marked": True}
    findings = _by_id(evaluate_rfc(evidence))
    assert findings["RFC-OBS-001"].result == "WARNING"
    assert findings["RFC-PORT-001"].result == "WARNING"
    assert "design-only" in findings["RFC-PORT-001"].explanation


def test_unsupported_unqualified_portability_claim_fails() -> None:
    evidence = _complete_evidence()
    evidence["deployment"] = {"verified_targets": ["postgresql"], "claimed_targets": ["postgresql", "snowflake"]}
    assert _by_id(evaluate_rfc(evidence))["RFC-PORT-001"].result == "FAIL"


def test_workload_profile_identifies_dominant_stage_and_unknowns() -> None:
    profile = profile_workload(_complete_evidence())
    assert profile["measured_stage_seconds"] == 27
    assert profile["dominant_stage"] == "ocr"
    assert profile["human_disposition"] == "APPROVED"
    sparse = profile_workload({"runtime": {"stages": ["ingest"]}})
    assert sparse["measured_stage_seconds"] is None
    assert sparse["human_review_seconds"] == "NOT_VERIFIED"


@pytest.mark.parametrize("value", [True, False, -1, float("nan"), float("inf"), -float("inf"), "0", None, 10**1000])
def test_invalid_telemetry_cannot_be_verified(value):
    profile = profile_workload({"runtime": {"stages": [{"name": "invalid", "duration_seconds": value}]},
                                "resource_metrics": {"cpu": value, "peak_ram_mb": value}})
    assert profile["measured_stage_seconds"] is None
    assert profile["dominant_stage"] is None
    assert not profile["cpu_verified"]
    assert not profile["memory_verified"]


def test_zero_measurements_are_verified_but_partial_duration_is_unknown():
    profile = profile_workload({"runtime": {"stages": [{"name": "zero", "duration_seconds": 0}]},
                                "resource_metrics": {"cpu": 0, "peak_ram_mb": 0.0}})
    assert profile["measured_stage_seconds"] == 0
    assert profile["cpu_verified"] and profile["memory_verified"]
    partial = profile_workload({"runtime": {"stages": [{"duration_seconds": 5}, {}]}})
    assert partial["measured_stage_seconds"] is None


def test_telemetry_rejects_numeric_subclasses():
    from pii_workload.runtime.evidence_metrics import valid_measurement

    class CustomInt(int):
        pass

    class CustomFloat(float):
        pass

    assert not valid_measurement(CustomInt(1))
    assert not valid_measurement(CustomFloat(1.5))
    assert valid_measurement(1) and valid_measurement(1.5)


def test_review_verdict_uses_worst_result_and_is_structured() -> None:
    evidence = _complete_evidence()
    evidence["artifacts"] = {"durable": False, "temporary_only": True}
    review = build_rfc_review(evidence)
    assert review["agent"] == "rfc_architecture_agent"
    assert review["inventory_version"]
    assert review["verdict"] == "CONDITIONAL"
    assert review["workload_profile"]["dominant_stage"] == "ocr"


def test_declared_grains_without_test_are_not_verified() -> None:
    evidence = _complete_evidence()
    evidence["data_model"].pop("grain_tests_passed")
    assert _by_id(evaluate_rfc(evidence))["RFC-GRAIN-001"].result == "NOT_VERIFIED"
