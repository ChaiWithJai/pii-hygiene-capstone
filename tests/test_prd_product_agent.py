"""Tests for the pure PRD product-contract evaluator."""

from agent.prd_product_agent import (
    INVENTORY_VERSION,
    PRD_REQUIREMENTS,
    build_prd_review,
    evaluate_prd,
    requirement_inventory,
)


def _bundle() -> dict:
    return {
        "source_volumes": {"unstructured": {"file_count": 500}},
        "data_quality": {"validated_documents": 1_000_001, "source_datasets": [
            {"name": "a", "format": "parquet"}, {"name": "b", "format": "csv"},
            {"name": "c", "format": "jsonl"}, {"name": "d", "format": "parquet"}],
            "ocr_extractions": 5980, "quarantine_leaks": 0},
        "architecture": {"document_span_grain_isolated": True, "ocr_provenance_present": True, "quarantine_circuit_breaker_verified": True},
        "ml": {"missingness_audit": True, "split_before_preprocessing": True, "group_aware_split": True,
            "fixed_identical_splits": True, "k_fold_cross_validation": True, "confidence_intervals": True,
            "slice_analysis": True, "confusion_analysis": True, "operational_tradeoffs": True},
        "policy": {"strategy_present": True, "strategy_sha256": "abc", "model_metric_separated_from_policy_metric": True},
        "phase": "final",
        "actions": {"state_change_present": True, "human_disposition_complete": True}, "reviewer_visible": True,
        "build": {"verified_deployments": ["snowflake", "gcp", "kubernetes"]},
    }


def _get(findings, rid):
    return next(item for item in findings if item.requirement_id == rid)


def test_inventory_is_versioned_unique_and_cited() -> None:
    assert INVENTORY_VERSION and requirement_inventory() is PRD_REQUIREMENTS
    assert len({r.requirement_id for r in PRD_REQUIREMENTS}) == len(PRD_REQUIREMENTS)
    assert all(r.source_reference.startswith("prd.md#") for r in PRD_REQUIREMENTS)


def test_capstone_evidence_does_not_certify_new_workspace_contract() -> None:
    findings = evaluate_prd(_bundle())
    pending = {"PRD-WORKSPACE-001", "PRD-RELEASE-001", "PRD-DOGFOOD-001"}
    assert {item.requirement_id for item in findings if item.result == "NOT_VERIFIED"} == pending
    assert all(item.result == "PASS" for item in findings if item.requirement_id not in pending)
    review = build_prd_review(_bundle())
    assert review["verdict"] == "CONDITIONAL"
    assert review["model_policy_attribution"] == {"separated": True, "strategy_sha256": "abc"}
    assert isinstance(review["findings"][0]["evidence"], list)


def test_missing_evidence_is_not_inferred_as_success() -> None:
    assert all(item.result == "NOT_VERIFIED" for item in evaluate_prd({}))
    assert build_prd_review({})["verdict"] == "CONDITIONAL"


def test_quarantine_leak_is_critical_failure() -> None:
    bundle = _bundle()
    bundle["data_quality"]["quarantine_leaks"] = 2
    assert _get(evaluate_prd(bundle), "PRD-1.3-LEAKAGE").result == "FAIL"
    assert build_prd_review(bundle)["verdict"] == "FAIL"


def test_ml_best_practices_are_atomic() -> None:
    ids = {item.requirement_id for item in evaluate_prd(_bundle())}
    assert {"PRD-2.1-MISSINGNESS", "PRD-2.1-SPLIT-FIRST", "PRD-2.1-FIXED-SPLITS", "PRD-2.1-KFOLD", "PRD-2.1-CI", "PRD-2.1-SLICES", "PRD-2.1-ERRORS", "PRD-2.1-OPS"} <= ids


def test_single_fold_and_local_deployment_warn() -> None:
    bundle = _bundle()
    bundle["ml"]["k_fold_cross_validation"] = False
    bundle["build"]["verified_deployments"] = ["postgresql-local"]
    findings = evaluate_prd(bundle)
    assert _get(findings, "PRD-2.1-KFOLD").result == "WARNING"
    assert _get(findings, "PRD-3.2-TARGETS").result == "WARNING"
    assert build_prd_review(bundle)["verdict"] == "CONDITIONAL"


def test_model_policy_conflation_is_critical() -> None:
    bundle = _bundle()
    bundle["policy"]["model_metric_separated_from_policy_metric"] = False
    item = _get(evaluate_prd(bundle), "PRD-2.1-ATTRIBUTION")
    assert item.result == "FAIL" and item.severity == "CRITICAL"
    assert build_prd_review(bundle)["verdict"] == "FAIL"


def test_human_disposition_changes_final_certification() -> None:
    bundle = _bundle()
    bundle["actions"]["human_disposition_complete"] = False
    assert _get(evaluate_prd(bundle), "PRD-3.1-DISPOSITION").result == "NOT_VERIFIED"
    bundle["phase"] = "preliminary"
    assert _get(evaluate_prd(bundle), "PRD-3.1-DISPOSITION").result == "WARNING"
    bundle["actions"]["human_disposition_complete"] = True
    assert _get(evaluate_prd(bundle), "PRD-3.1-DISPOSITION").result == "PASS"
