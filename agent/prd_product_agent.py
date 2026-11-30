"""Pure deterministic product-contract checks derived from ``prd.md``.

Persistence, CLI, and narrative generation belong to the shared orchestrator.
Missing evidence is always ``NOT_VERIFIED`` and never inferred as passing.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from agent.contract_types import Finding, Requirement, finding, nested, overall_verdict

INVENTORY_VERSION = "prd-2026-11-26.v1"


def _req(requirement_id: str, title: str, severity: Any, anchor: str) -> Requirement:
    return Requirement(requirement_id, title, severity, f"prd.md#{anchor}")


_ML = "requirement-21-ml-annotation-and-best-practice-evaluation-loop"
PRD_REQUIREMENTS: tuple[Requirement, ...] = (
    _req("PRD-1.1-SCALE", "One million unique documents", "CRITICAL", "requirement-11-multi-format-ingestion-and-1m-row-grain-verification"),
    _req("PRD-1.1-SOURCES", "Multi-source and multi-format ingestion", "HIGH", "requirement-11-multi-format-ingestion-and-1m-row-grain-verification"),
    _req("PRD-1.1-GRAIN", "Separate document and span grains", "CRITICAL", "requirement-11-multi-format-ingestion-and-1m-row-grain-verification"),
    _req("PRD-1.2-OCR", "At least 500 OCR-processed files", "HIGH", "requirement-12-high-variety-unstructured-document-extraction-and-provenance"),
    _req("PRD-1.2-PROVENANCE", "Page-level OCR provenance", "HIGH", "requirement-12-high-variety-unstructured-document-extraction-and-provenance"),
    _req("PRD-1.3-LEAKAGE", "Zero quarantine leakage", "CRITICAL", "requirement-13-automated-data-quality-gates-and-bad-record-quarantine"),
    _req("PRD-1.3-CIRCUIT", "Batch quarantine circuit breaker", "CRITICAL", "requirement-13-automated-data-quality-gates-and-bad-record-quarantine"),
    _req("PRD-2.1-MISSINGNESS", "Missingness analysis and disposition", "HIGH", _ML),
    _req("PRD-2.1-SPLIT-FIRST", "Split before preprocessing", "CRITICAL", _ML),
    _req("PRD-2.1-FIXED-SPLITS", "Identical fixed group-aware splits", "CRITICAL", _ML),
    _req("PRD-2.1-KFOLD", "K-fold evidence", "MEDIUM", _ML),
    _req("PRD-2.1-CI", "95 percent confidence intervals", "HIGH", _ML),
    _req("PRD-2.1-SLICES", "Required slice analysis", "HIGH", _ML),
    _req("PRD-2.1-ERRORS", "Confusion and error analysis", "MEDIUM", _ML),
    _req("PRD-2.1-OPS", "Operational trade-offs", "MEDIUM", _ML),
    _req("PRD-2.1-ATTRIBUTION", "Model and policy performance attribution", "CRITICAL", _ML),
    _req("PRD-2.2-ACTION", "Audited state-changing triage action", "CRITICAL", "requirement-22-quality-gated-agentic-triage-and-action-execution"),
    _req("PRD-3.1-REVIEW", "Reviewer-visible evidence", "HIGH", "requirement-31-interactive-streamlit-reviewer-app"),
    _req("PRD-3.1-DISPOSITION", "Human review disposition", "HIGH", "requirement-31-interactive-streamlit-reviewer-app"),
    _req("PRD-3.2-TARGETS", "Verified deployment targets", "HIGH", "requirement-32-cncf-aligned-deployment-and-gcp-interoperability-verification"),
)
_BY_ID = {item.requirement_id: item for item in PRD_REQUIREMENTS}


def _emit(rid: str, result: Any, explanation: str, evidence: list[str], remediation: str) -> Finding:
    return finding(_BY_ID[rid], result, explanation, evidence, "" if result == "PASS" else remediation)


def _boolean(bundle: dict[str, Any], rid: str, path: str, passed: str, failed: str, remediation: str) -> Finding:
    value = nested(bundle, path)
    if value is None:
        return _emit(rid, "NOT_VERIFIED", f"No evidence was supplied for {path}.", [], remediation)
    if value is True:
        return _emit(rid, "PASS", passed, [path], remediation)
    if value is False:
        return _emit(rid, "FAIL", failed, [path], remediation)
    return _emit(rid, "WARNING", f"{path} is not an explicit boolean assertion.", [path], remediation)


def _numeric(bundle: dict[str, Any], rid: str, path: str, minimum: int, noun: str, remediation: str) -> Finding:
    value = nested(bundle, path)
    if value is None:
        return _emit(rid, "NOT_VERIFIED", f"No {noun} count was supplied.", [], remediation)
    try:
        count = int(value)
    except (TypeError, ValueError):
        return _emit(rid, "WARNING", f"{path} is not numeric.", [path], remediation)
    return _emit(rid, "PASS" if count >= minimum else "FAIL", f"Observed {count:,} {noun}; required at least {minimum:,}.", [path], remediation)


def _source_coverage(bundle: dict[str, Any]) -> Finding:
    rows = nested(bundle, "data_quality.source_datasets")
    files = nested(bundle, "source_volumes.unstructured.file_count")
    fix = "Record at least four source identities, two structured formats, and unstructured files."
    if rows is None or files is None:
        return _emit("PRD-1.1-SOURCES", "NOT_VERIFIED", "Source-format or unstructured-file evidence is absent.", [], fix)
    if not isinstance(rows, Sequence) or isinstance(rows, str):
        return _emit("PRD-1.1-SOURCES", "WARNING", "Source dataset evidence has an invalid shape.", ["data_quality.source_datasets"], fix)
    sources = {str(row.get("name")) for row in rows if isinstance(row, Mapping)}
    formats = {str(row.get("format")) for row in rows if isinstance(row, Mapping)}
    ok = len(sources) >= 4 and len(formats) >= 2 and int(files) > 0
    return _emit("PRD-1.1-SOURCES", "PASS" if ok else "FAIL", f"Observed {len(sources)} structured sources, {len(formats)} formats, and {int(files)} unstructured files.", ["data_quality.source_datasets", "source_volumes.unstructured.file_count"], fix)


def _ocr_volume(bundle: dict[str, Any]) -> Finding:
    files = nested(bundle, "source_volumes.unstructured.file_count")
    extractions = nested(bundle, "data_quality.ocr_extractions")
    fix = "Process at least 500 files through OCR and persist file and extraction counts."
    if files is None or extractions is None:
        return _emit("PRD-1.2-OCR", "NOT_VERIFIED", "OCR file or extraction evidence is absent.", [], fix)
    ok = int(files) >= 500 and int(extractions) > 0
    return _emit("PRD-1.2-OCR", "PASS" if ok else "FAIL", f"Observed {int(files)} files and {int(extractions)} OCR extractions.", ["source_volumes.unstructured.file_count", "data_quality.ocr_extractions"], fix)


def _fixed_splits(bundle: dict[str, Any]) -> Finding:
    group = nested(bundle, "ml.group_aware_split")
    fixed = nested(bundle, "ml.fixed_identical_splits")
    fix = "Persist one group-aware split manifest and reuse it for every detector."
    if group is None or fixed is None:
        return _emit("PRD-2.1-FIXED-SPLITS", "NOT_VERIFIED", "Group-aware or fixed-split evidence is absent.", [], fix)
    ok = group is True and fixed is True
    return _emit("PRD-2.1-FIXED-SPLITS", "PASS" if ok else "FAIL", "Splits are group-aware and fixed across comparisons." if ok else "Splits are not both group-aware and fixed.", ["ml.group_aware_split", "ml.fixed_identical_splits"], fix)


def _model_policy(bundle: dict[str, Any]) -> Finding:
    separated = nested(bundle, "policy.model_metric_separated_from_policy_metric")
    strategy = nested(bundle, "policy.strategy_present")
    fix = "Publish model-only and detector-plus-policy results independently, with utility cost."
    if separated is None:
        return _emit("PRD-2.1-ATTRIBUTION", "NOT_VERIFIED", "Model-versus-policy attribution evidence is absent.", [], fix)
    ok = separated is True and strategy is True
    return _emit("PRD-2.1-ATTRIBUTION", "PASS" if ok else "FAIL", "The strategy artifact explicitly separates model and policy metrics." if ok else "Model and policy performance are not durably separated.", ["policy.model_metric_separated_from_policy_metric", "policy.strategy_present"], fix)


def _deployment(bundle: dict[str, Any]) -> Finding:
    targets = nested(bundle, "build.verified_deployments")
    fix = "Runtime-verify Snowflake, Kubernetes, and GCP before claiming portability."
    if targets is None:
        return _emit("PRD-3.2-TARGETS", "NOT_VERIFIED", "No verified deployment list was supplied.", [], fix)
    observed = {str(item).lower() for item in targets}
    expected = {"snowflake", "gcp", "kubernetes"}
    if expected <= observed:
        return _emit("PRD-3.2-TARGETS", "PASS", "Snowflake, GCP, and Kubernetes have runtime evidence.", ["build.verified_deployments"], fix)
    return _emit("PRD-3.2-TARGETS", "WARNING", f"Verified deployments are {sorted(observed)}; missing {sorted(expected - observed)}.", ["build.verified_deployments"], fix)


def _human_disposition(bundle: dict[str, Any]) -> Finding:
    complete = nested(bundle, "actions.human_disposition_complete")
    phase = bundle.get("phase")
    fix = "Resolve every OPEN task as APPROVED, DISMISSED, or ESCALATED, then rerun final certification."
    if complete is True:
        return _emit("PRD-3.1-DISPOSITION", "PASS", "Every queued review has a human disposition.", ["actions.queue_by_status", "actions.human_disposition_complete"], fix)
    if phase == "preliminary":
        return _emit("PRD-3.1-DISPOSITION", "WARNING", "Human disposition is pending at the preliminary checkpoint.", ["phase", "actions.human_disposition_complete"], fix)
    return _emit("PRD-3.1-DISPOSITION", "NOT_VERIFIED", "Final certification does not show complete human disposition.", ["actions.queue_by_status", "actions.human_disposition_complete"], fix)


def evaluate_prd(bundle: dict[str, Any]) -> list[Finding]:
    """Return one atomic finding for every versioned PRD requirement."""
    findings = [
        _numeric(bundle, "PRD-1.1-SCALE", "data_quality.validated_documents", 1_000_000, "unique validated documents", "Persist the distinct count at the declared grain."),
        _source_coverage(bundle),
        _boolean(bundle, "PRD-1.1-GRAIN", "architecture.document_span_grain_isolated", "Document and span facts use separate grains.", "Document and span grains are not isolated.", "Separate document- and span-grain facts."),
        _ocr_volume(bundle),
        _boolean(bundle, "PRD-1.2-PROVENANCE", "architecture.ocr_provenance_present", "Page-level OCR provenance is present.", "Required OCR provenance is incomplete.", "Persist URI, page, coordinates, confidence, and value."),
    ]
    leaks = nested(bundle, "data_quality.quarantine_leaks")
    findings.append(_emit("PRD-1.3-LEAKAGE", "NOT_VERIFIED" if leaks is None else ("PASS" if int(leaks) == 0 else "FAIL"), "Quarantine leakage count is absent." if leaks is None else f"Found {int(leaks)} quarantined keys in validated data.", [] if leaks is None else ["data_quality.quarantine_leaks"], "Block quarantined keys and persist the anti-join count."))
    findings += [
        _boolean(bundle, "PRD-1.3-CIRCUIT", "architecture.quarantine_circuit_breaker_verified", "The quarantine circuit breaker was exercised.", "The circuit breaker failed verification.", "Exercise the threshold-based gate."),
        _boolean(bundle, "PRD-2.1-MISSINGNESS", "ml.missingness_audit", "Missingness analysis is recorded.", "Missingness analysis is incomplete.", "Log per-column missingness and dispositions."),
        _boolean(bundle, "PRD-2.1-SPLIT-FIRST", "ml.split_before_preprocessing", "Splits precede fitted preprocessing.", "Preprocessing precedes splitting.", "Split before preprocessing."),
        _fixed_splits(bundle),
    ]
    kfold = nested(bundle, "ml.k_fold_cross_validation")
    findings.append(_emit("PRD-2.1-KFOLD", "NOT_VERIFIED" if kfold is None else ("PASS" if kfold is True else "WARNING"), "K-fold evidence is absent." if kfold is None else ("K-fold evaluation is present." if kfold is True else "Only single-fold evaluation is evidenced."), [] if kfold is None else ["ml.k_fold_cross_validation"], "Run repeated group-aware folds or document the limitation."))
    findings += [
        _boolean(bundle, "PRD-2.1-CI", "ml.confidence_intervals", "Confidence intervals are reported.", "Confidence intervals are absent.", "Persist 95 percent confidence intervals."),
        _boolean(bundle, "PRD-2.1-SLICES", "ml.slice_analysis", "Required slices are present.", "Required slice analysis is incomplete.", "Report entity, language, and OCR-noise slices."),
        _boolean(bundle, "PRD-2.1-ERRORS", "ml.confusion_analysis", "Confusion/error analysis is present.", "Confusion/error analysis is absent.", "Persist confusion matrices and failure classes."),
        _boolean(bundle, "PRD-2.1-OPS", "ml.operational_tradeoffs", "Operational trade-offs are reported.", "Operational trade-offs are absent.", "Record latency, throughput, and memory."),
        _model_policy(bundle),
        _boolean(bundle, "PRD-2.2-ACTION", "actions.state_change_present", "A durable audited action occurred.", "No durable state-changing action occurred.", "Execute and audit an allowlisted durable action."),
        _boolean(bundle, "PRD-3.1-REVIEW", "reviewer_visible", "Evidence is reviewer-visible.", "Evidence is not reviewer-visible.", "Expose run, provenance, metric, action, and review evidence."),
        _human_disposition(bundle),
        _deployment(bundle),
    ]
    return findings


def build_prd_review(bundle: dict[str, Any]) -> dict[str, Any]:
    findings = evaluate_prd(bundle)
    return {
        "agent": "prd_product_agent",
        "inventory_version": INVENTORY_VERSION,
        "verdict": overall_verdict(findings),
        "findings": [item.to_dict() for item in findings],
        "model_policy_attribution": {
            "separated": nested(bundle, "policy.model_metric_separated_from_policy_metric") is True,
            "strategy_sha256": nested(bundle, "policy.strategy_sha256"),
        },
    }


def requirement_inventory() -> tuple[Requirement, ...]:
    return PRD_REQUIREMENTS
