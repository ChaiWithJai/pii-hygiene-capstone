"""Build durable, content-addressed evidence bundles for contract reviews."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from common.config import Settings, get_settings, project_root
from common.db import connect
from pii_workload.runtime.evaluation_evidence import read_receipts
from pii_workload.runtime.evidence_metrics import summarize_stages

EVIDENCE_SCHEMA_VERSION = "2.0.0"


def canonical_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), default=str)


def sha256_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def file_sha256(path: Path) -> str | None:
    if not path.is_file():
        return None
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _git_sha(root: Path) -> str:
    result = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=root, capture_output=True, text=True, check=False
    )
    return result.stdout.strip() if result.returncode == 0 else "UNKNOWN"


def _scalar(cur: Any, sql: str, params: tuple[Any, ...] = ()) -> Any:
    cur.execute(sql, params)
    row = cur.fetchone()
    return row[0] if row else None


def _rows(cur: Any, sql: str, params: tuple[Any, ...] = ()) -> list[tuple[Any, ...]]:
    cur.execute(sql, params)
    return list(cur.fetchall())


def _directory_profile(path: Path) -> dict[str, Any]:
    files = [item for item in path.rglob("*") if item.is_file()] if path.exists() else []
    return {"file_count": len(files), "bytes": sum(item.stat().st_size for item in files)}


def _artifact_hashes(paths: list[Path]) -> list[dict[str, Any]]:
    return [
        {"path": str(path), "sha256": file_sha256(path), "bytes": path.stat().st_size}
        for path in sorted(set(paths))
        if path.is_file()
    ]


def _unstructured_profile(path: Path) -> dict[str, Any]:
    extensions = {".pdf", ".png", ".jpg", ".jpeg", ".tif", ".tiff"}
    files = (
        [item for item in path.rglob("*") if item.is_file() and item.suffix.lower() in extensions]
        if path.exists()
        else []
    )
    return {"file_count": len(files), "bytes": sum(item.stat().st_size for item in files)}


def _policy_profile(root: Path) -> dict[str, Any]:
    strategy = root / "ml" / "PII_STRATEGY.md"
    configured = [Path(value) for value in os.getenv("PII_MODEL_ARTIFACTS", "").split(os.pathsep) if value]
    return {
        "strategy_present": strategy.is_file(),
        "strategy_sha256": file_sha256(strategy),
        "model_metric_separated_from_policy_metric": None,
        "model_artifacts": _artifact_hashes(configured),
        "durable_prediction_artifact": None,
        "external_transfer_set": None,
    }


def collect_evidence(
    batch_id: str,
    eval_run_id: str,
    phase: str,
    settings: Settings | None = None,
) -> dict[str, Any]:
    settings = settings or get_settings()
    root = project_root()
    prd_path, rfc_path = root / "prd.md", root / "rfc.md"
    data_artifacts = _artifact_hashes(
        list(settings.staged_dir.glob(f"**/{batch_id}/*manifest*.json"))
        + list(settings.staged_dir.glob(f"**/{batch_id}/*.parquet"))
        + list(settings.unstructured_dir.glob(f"**/{batch_id}/*manifest*.json"))
    )
    bundle: dict[str, Any] = {
        "schema_version": EVIDENCE_SCHEMA_VERSION,
        "phase": phase,
        "batch_id": batch_id,
        "eval_run_id": eval_run_id,
        "generated_at": datetime.now(UTC).isoformat(),
        "build": {
            "git_sha": _git_sha(root),
            "prd_sha256": file_sha256(prd_path),
            "rfc_sha256": file_sha256(rfc_path),
            "warehouse_runtime": "postgresql",
            "verified_deployments": ["postgresql"],
        },
        "source_volumes": {
            "raw": {"scope": "shared_source_inventory", **_directory_profile(settings.raw_dir)},
            "staged": _directory_profile(settings.staged_dir / batch_id),
            "unstructured": _unstructured_profile(settings.unstructured_dir / batch_id),
        },
        "data_artifacts": data_artifacts,
        "policy": _policy_profile(root),
        "resource_metrics": {"cpu": None, "peak_ram_mb": None},
        "reviewer_visible": None,
        "scope": {"data": "surviving_mart_rows_for_batch", "eval_run_id": eval_run_id,
                  "evaluation_batch_link": "NOT_VERIFIED", "historical_batch_completeness": "NOT_VERIFIED"},
    }

    with connect(settings) as conn, conn.cursor() as cur:
        dbt = _rows(
            cur,
            "SELECT test_status, tests_passed, tests_failed, failure_detail "
            "FROM governance.dbt_run_metadata WHERE batch_id=%s "
            "ORDER BY created_at DESC LIMIT 1",
            (batch_id,),
        )
        dbt_row = dbt[0] if dbt else (None, None, None, None)
        stage_rows = _rows(
            cur,
            "SELECT stage,status,started_at,finished_at,detail FROM governance.pipeline_runs "
            "WHERE batch_id=%s AND detail->>'eval_run_id'=%s ORDER BY started_at",
            (batch_id, eval_run_id),
        )
        queue_rows = _rows(
            cur,
            "SELECT status,COUNT(*) FROM governance.agent_review_queue "
            "WHERE batch_id=%s GROUP BY status",
            (batch_id,),
        )
        source_rows = _rows(
            cur,
            "SELECT source_dataset,source_format,COUNT(DISTINCT document_key) "
            "FROM raw.pii_documents_raw WHERE batch_id=%s GROUP BY 1,2",
            (batch_id,),
        )
        slice_rows = _rows(
            cur,
            "SELECT model_name,slice_type,COUNT(*),MIN(ci_low_f1),MAX(ci_high_f1) "
            "FROM raw.ml_eval_slices_raw WHERE eval_run_id=%s GROUP BY 1,2",
            (eval_run_id,),
        )
        operational = _rows(
            cur,
            "SELECT model_name,median_latency_ms,p95_latency_ms,docs_per_sec,peak_ram_mb,"
            "artifact_size_mb,docs_evaluated FROM raw.ml_operational_raw "
            "WHERE eval_run_id=%s",
            (eval_run_id,),
        )
        split_manifests = [
            item for item in data_artifacts if "split" in Path(item["path"]).name.lower()
        ]
        audit_count = _scalar(
            cur, "SELECT COUNT(*) FROM governance.agent_action_log WHERE batch_id=%s", (batch_id,)
        )
        observed_actions = _rows(
            cur,
            "SELECT DISTINCT action_taken FROM governance.agent_action_log WHERE batch_id=%s",
            (batch_id,),
        )
        trace_count = _scalar(
            cur,
            "SELECT COUNT(DISTINCT otel_trace_id) FROM governance.agent_action_log "
            "WHERE batch_id=%s AND otel_trace_id IS NOT NULL AND otel_trace_id <> ''",
            (batch_id,),
        )
        provenance_missing = _scalar(
            cur,
            "SELECT COUNT(*) FROM marts.fct_unstructured_extractions "
            "WHERE batch_id=%s AND (source_file_uri IS NULL OR page_number IS NULL "
            "OR bbox_json IS NULL OR ocr_confidence IS NULL OR extracted_value IS NULL)",
            (batch_id,),
        )
        undispositioned = _scalar(
            cur,
            "SELECT COUNT(*) FROM governance.agent_review_queue WHERE batch_id=%s "
            "AND (status IN ('OPEN','ESCALATED') OR reviewed_at IS NULL "
            "OR reviewed_by IS NULL OR reviewed_by='')",
            (batch_id,),
        )
        ocr_extractions = _scalar(
            cur,
            "SELECT COUNT(*) FROM marts.fct_unstructured_extractions WHERE batch_id=%s",
            (batch_id,),
        )
        bundle.update(
            {
                "data_quality": {
                    "dbt_status": dbt_row[0],
                    "tests_passed": dbt_row[1],
                    "tests_failed": dbt_row[2],
                    "failure_detail": dbt_row[3],
                    "validated_documents": _scalar(
                        cur, "SELECT COUNT(DISTINCT document_key) FROM marts.fct_pii_documents WHERE batch_id=%s", (batch_id,)
                    ),
                    "document_rows": _scalar(cur, "SELECT COUNT(*) FROM marts.fct_pii_documents WHERE batch_id=%s", (batch_id,)),
                    "validated_spans": _scalar(cur, "SELECT COUNT(*) FROM marts.fct_pii_spans WHERE batch_id=%s", (batch_id,)),
                    "quarantined": _scalar(
                        cur,
                        "SELECT COUNT(*) FROM quarantine.pii_quarantined_documents "
                        "WHERE batch_id=%s",
                        (batch_id,),
                    ),
                    "quarantine_leaks": _scalar(
                        cur,
                        "SELECT COUNT(*) FROM quarantine.pii_quarantined_documents q "
                        "JOIN marts.fct_pii_documents m ON m.document_key=q.document_key "
                        "AND m.batch_id=q.batch_id WHERE q.batch_id=%s",
                        (batch_id,),
                    ),
                    "source_datasets": [
                        {"name": row[0], "format": row[1], "documents": row[2]}
                        for row in source_rows
                    ],
                    "ocr_extractions": ocr_extractions,
                },
                "ml": {
                    "evaluation_present": bool(slice_rows),
                    "missingness_audit": bool(
                        _scalar(
                            cur,
                            "SELECT COUNT(*) FROM raw.ml_data_audit_raw WHERE eval_run_id=%s",
                            (eval_run_id,),
                        )
                    ),
                    "split_before_preprocessing": None,
                    "fixed_identical_splits": None,
                    "group_aware_split": None,
                    "split_manifests": split_manifests,
                    "k_fold_cross_validation": None,
                    "scope": "legacy_global_mart_sample_not_batch_bound",
                    "confidence_intervals": any(row[3] is not None and row[4] is not None for row in slice_rows),
                    "slice_analysis": len({row[1] for row in slice_rows}) >= 3,
                    "confusion_analysis": bool(
                        _scalar(
                            cur,
                            "SELECT COUNT(*) FROM raw.ml_confusion_raw WHERE eval_run_id=%s",
                            (eval_run_id,),
                        )
                    ),
                    "operational_tradeoffs": bool(operational),
                    "models": sorted({row[0] for row in slice_rows}),
                    "slice_summary": [list(row) for row in slice_rows],
                    "operational": [list(row) for row in operational],
                },
                "runtime": {
                    "stages": [
                        {
                            "stage": row[0],
                            "status": row[1],
                            "started_at": row[2],
                            "finished_at": row[3],
                            "detail": row[4],
                        }
                        for row in stage_rows
                    ],
                    "resumed_or_failed": any(row[1] in {"FAIL", "FAILED", "PERSISTENCE_FAILED"} for row in stage_rows),
                    "observability_present": bool(stage_rows),
                    "trace_ids": bool(trace_count),
                },
                "actions": {
                    "audit_count": audit_count,
                    "queue_by_status": {row[0]: row[1] for row in queue_rows},
                    "state_change_present": bool(audit_count),
                    "observed_actions": [row[0] for row in observed_actions],
                    "human_disposition_complete": bool(queue_rows)
                    and undispositioned == 0,
                },
                "agent": {
                    "idempotency_scheme": "unique governance.agent_action_log.idempotency_key",
                    "retry_duplicates": _scalar(
                        cur,
                        "SELECT COUNT(*) - COUNT(DISTINCT idempotency_key) "
                        "FROM governance.agent_action_log WHERE batch_id=%s",
                        (batch_id,),
                    ),
                    "allowed_actions": [
                        "INSERT_REVIEW_QUEUE", "INSERT_SLICE_ALERT", "NO_STATE_CHANGE"
                    ],
                    "observed_actions": [row[0] for row in observed_actions],
                },
                "architecture": {
                    "dbt_gate_present": dbt_row[0] is not None,
                    "idempotency_present": None,
                    "allowlist_present": None,
                    "document_span_grain_isolated": None,
                    "ocr_provenance_present": (
                        provenance_missing == 0
                        if provenance_missing is not None
                        and ocr_extractions is not None
                        and ocr_extractions > 0
                        else None
                    ),
                    "quarantine_circuit_breaker_verified": None,
                    "components": ["warehouse"],
                    "artifact_registry_present": None,
                    "snowflake_verified": False,
                    "gcp_verified": False,
                    "kubernetes_verified": False,
                },
                "artifacts": {
                    "durable": None,
                    "versioned": None,
                    "temporary_only": None,
                    "hashes": [
                        value
                        for value in (
                            file_sha256(prd_path),
                            file_sha256(rfc_path),
                            *[item["sha256"] for item in data_artifacts],
                            *[item["sha256"] for item in bundle["policy"]["model_artifacts"]],
                        )
                        if value
                    ],
                },
            }
        )

    telemetry = summarize_stages(
        [row[4] for row in stage_rows if isinstance(row[4], dict)], batch_id, eval_run_id
    )
    bundle["resource_metrics"] = {
        **telemetry,
        "cpu": telemetry["cpu_seconds"],
        "peak_ram_mb": (
            telemetry["max_child_peak_rss_kib"] / 1024
            if telemetry["max_child_peak_rss_kib"] is not None else None
        ),
    }
    receipts = read_receipts(settings.data_dir / "evidence" / "evaluations", batch_id, eval_run_id)
    bundle["evaluation_receipts"] = receipts
    if receipts:
        bundle["scope"]["evaluation_batch_link"] = "VERIFIED"
        bundle["ml"]["scope"] = "batch_bound_sample_with_frozen_membership"
        bundle["ml"]["split_manifests"] = [receipts["split_manifest"]]
    bundle["jtbd"] = {
        "validated_data": bundle["data_quality"]["dbt_status"] == "PASS",
        "evaluation_complete": True if receipts else None,
        "triage_complete": any(row[0] == "triage" and row[1] == "SUCCEEDED" for row in stage_rows),
        "reviewer_visible": bundle["reviewer_visible"],
        "human_disposition": bundle["actions"]["human_disposition_complete"],
    }
    hashable = {key: value for key, value in bundle.items() if key != "generated_at"}
    bundle["evidence_hash"] = sha256_text(canonical_json(hashable))
    return bundle


def persist_evidence(bundle: dict[str, Any], settings: Settings | None = None) -> Path:
    settings = settings or get_settings()
    directory = (
        settings.data_dir
        / "evidence"
        / "contract_reviews"
        / str(bundle["batch_id"])
        / str(bundle["eval_run_id"])
        / str(bundle["phase"])
    )
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{bundle['evidence_hash']}.json"
    payload = json.dumps(bundle, indent=2, sort_keys=True, default=str) + "\n"
    if not path.exists():
        path.write_text(payload)
    return path
