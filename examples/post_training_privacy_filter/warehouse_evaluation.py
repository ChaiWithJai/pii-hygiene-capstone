"""PostgreSQL capstone evaluation adapter; reusable calculations live in pii_workload."""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
from collections import Counter, defaultdict
from collections.abc import Sequence
from typing import Any

from pii_workload.data_plane.evaluation import (
    _ACCOUNT as _ACCOUNT,
)
from pii_workload.data_plane.evaluation import (
    _ADDRESS_CUES as _ADDRESS_CUES,
)
from pii_workload.data_plane.evaluation import (
    _CAPITALIZED as _CAPITALIZED,
)
from pii_workload.data_plane.evaluation import (
    _CREDIT_CARD as _CREDIT_CARD,
)
from pii_workload.data_plane.evaluation import (
    _DATE as _DATE,
)
from pii_workload.data_plane.evaluation import (
    _DIRECT_IDENTIFIER_LABELS as _DIRECT_IDENTIFIER_LABELS,
)
from pii_workload.data_plane.evaluation import (
    _EMAIL as _EMAIL,
)
from pii_workload.data_plane.evaluation import (
    _IPV4 as _IPV4,
)
from pii_workload.data_plane.evaluation import (
    _LABEL_ALIASES as _LABEL_ALIASES,
)
from pii_workload.data_plane.evaluation import (
    _LOCATION_CUES as _LOCATION_CUES,
)
from pii_workload.data_plane.evaluation import (
    _NAME_CUES as _NAME_CUES,
)
from pii_workload.data_plane.evaluation import (
    _ORG_CUES as _ORG_CUES,
)
from pii_workload.data_plane.evaluation import (
    _PHI_LABELS as _PHI_LABELS,
)
from pii_workload.data_plane.evaluation import (
    _PHONE as _PHONE,
)
from pii_workload.data_plane.evaluation import (
    _PRIVACY_TIER_RANK as _PRIVACY_TIER_RANK,
)
from pii_workload.data_plane.evaluation import (
    _QUASI_LABELS as _QUASI_LABELS,
)
from pii_workload.data_plane.evaluation import (
    _REGEX_SPECS as _REGEX_SPECS,
)
from pii_workload.data_plane.evaluation import (
    _SPACY_TO_CANONICAL as _SPACY_TO_CANONICAL,
)
from pii_workload.data_plane.evaluation import (
    _SSN as _SSN,
)
from pii_workload.data_plane.evaluation import (
    _URL as _URL,
)
from pii_workload.data_plane.evaluation import (
    CANONICAL_LABELS as CANONICAL_LABELS,
)
from pii_workload.data_plane.evaluation import (
    HANDLING_RULES as HANDLING_RULES,
)
from pii_workload.data_plane.evaluation import (
    VALID_HANDLING as VALID_HANDLING,
)
from pii_workload.data_plane.evaluation import (
    DocScore as DocScore,
)
from pii_workload.data_plane.evaluation import (
    EvaluatedDoc as EvaluatedDoc,
)
from pii_workload.data_plane.evaluation import (
    EvaluationError as EvaluationError,
)
from pii_workload.data_plane.evaluation import (
    MatchCounts as MatchCounts,
)
from pii_workload.data_plane.evaluation import (
    MissingnessRecord as MissingnessRecord,
)
from pii_workload.data_plane.evaluation import (
    NerRuntime as NerRuntime,
)
from pii_workload.data_plane.evaluation import (
    Span as Span,
)
from pii_workload.data_plane.evaluation import (
    _dedupe_overlaps as _dedupe_overlaps,
)
from pii_workload.data_plane.evaluation import (
    _language_slice as _language_slice,
)
from pii_workload.data_plane.evaluation import (
    _luhn_valid as _luhn_valid,
)
from pii_workload.data_plane.evaluation import (
    _model_size_mb as _model_size_mb,
)
from pii_workload.data_plane.evaluation import (
    _ner_spans_from_doc as _ner_spans_from_doc,
)
from pii_workload.data_plane.evaluation import (
    _slug as _slug,
)
from pii_workload.data_plane.evaluation import (
    assert_no_group_overlap as assert_no_group_overlap,
)
from pii_workload.data_plane.evaluation import (
    average_precision as average_precision,
)
from pii_workload.data_plane.evaluation import (
    bootstrap_f1_ci as bootstrap_f1_ci,
)
from pii_workload.data_plane.evaluation import (
    build_confusion_rows as build_confusion_rows,
)
from pii_workload.data_plane.evaluation import (
    build_metric_rows as build_metric_rows,
)
from pii_workload.data_plane.evaluation import (
    canonicalize_label as canonicalize_label,
)
from pii_workload.data_plane.evaluation import (
    count_matches as count_matches,
)
from pii_workload.data_plane.evaluation import (
    detect_contextual_lexicon as detect_contextual_lexicon,
)
from pii_workload.data_plane.evaluation import (
    detect_regex as detect_regex,
)
from pii_workload.data_plane.evaluation import (
    doc_slices as doc_slices,
)
from pii_workload.data_plane.evaluation import (
    dominant_privacy_tier as dominant_privacy_tier,
)
from pii_workload.data_plane.evaluation import (
    greedy_match_spans as greedy_match_spans,
)
from pii_workload.data_plane.evaluation import (
    grouped_split_indices as grouped_split_indices,
)
from pii_workload.data_plane.evaluation import (
    groups_for_documents as groups_for_documents,
)
from pii_workload.data_plane.evaluation import (
    handling_for_column as handling_for_column,
)
from pii_workload.data_plane.evaluation import (
    infer_privacy_tier as infer_privacy_tier,
)
from pii_workload.data_plane.evaluation import (
    load_ner_runtime as load_ner_runtime,
)
from pii_workload.data_plane.evaluation import (
    match_by_entity as match_by_entity,
)
from pii_workload.data_plane.evaluation import (
    missingness_record as missingness_record,
)
from pii_workload.data_plane.evaluation import (
    operational_metrics as operational_metrics,
)
from pii_workload.data_plane.evaluation import (
    run_detector as run_detector,
)
from pii_workload.data_plane.evaluation import (
    run_regex_detector as run_regex_detector,
)
from pii_workload.data_plane.evaluation import (
    score_documents as score_documents,
)
from pii_workload.data_plane.evaluation import (
    split_documents as split_documents,
)

EVAL_JOB_NAME = "ml_evaluate_pii_detectors"

MART_DOCUMENTS = "marts.fct_pii_documents"

MART_SPANS = "marts.fct_pii_spans"

MART_UNSTRUCTURED = "marts.fct_unstructured_extractions"

STAGING_DOCUMENTS = "staging.stg_pii_documents"

RAW_DOCUMENTS = "raw.pii_documents_raw"

def _require_relation(conn: Any, relation: str, hint: str) -> None:
    from common.db import table_exists

    schema, _, table = relation.partition(".")
    if not table_exists(conn, schema, table):
        raise EvaluationError(
            f"required relation {relation} does not exist. {hint}"
        )

def _relation_columns(conn: Any, relation: str) -> set[str]:
    schema, _, table = relation.partition(".")
    with conn.cursor() as cur:
        cur.execute(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_schema = %s AND table_name = %s",
            (schema, table),
        )
        return {row[0] for row in cur.fetchall()}

def _safe_float(value: Any) -> float | None:
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None

def _load_structured_documents(conn: Any, max_docs: int, batch_id: str) -> list[EvaluatedDoc]:
    """Load validated documents, joining text/template from staging or raw."""
    from common.db import read_sql, table_exists

    doc_columns = _relation_columns(conn, MART_DOCUMENTS)
    if "document_key" not in doc_columns:
        raise EvaluationError(f"{MART_DOCUMENTS} is missing document_key")

    def doc_col(name: str) -> str:
        return f"d.{name}" if name in doc_columns else "NULL"

    join_clause = ""
    text_expr = "NULL"
    template_expr = "NULL"
    language_expr = doc_col("language")
    domain_expr = doc_col("domain")

    has_staging = table_exists(conn, "staging", "stg_pii_documents")
    if has_staging:
        stg_columns = _relation_columns(conn, STAGING_DOCUMENTS)
        if "raw_text" in stg_columns:
            join_clause = (
                f"LEFT JOIN {STAGING_DOCUMENTS} s ON s.document_key = d.document_key "
                "AND s.batch_id = d.batch_id"
            )
            text_expr = "s.raw_text"
            if "template_hash" in stg_columns:
                template_expr = "s.template_hash"
            if "language" in stg_columns:
                language_expr = "COALESCE(d.language, s.language)"
            if "domain" in stg_columns:
                domain_expr = "COALESCE(d.domain, s.domain)"
    if text_expr == "NULL" and table_exists(conn, "raw", "pii_documents_raw"):
        raw_columns = _relation_columns(conn, RAW_DOCUMENTS)
        if "raw_text" in raw_columns:
            join_clause = (
                "LEFT JOIN (SELECT DISTINCT ON (batch_id, document_key) batch_id, document_key, "
                "raw_text, template_hash, language, domain "
                f"FROM {RAW_DOCUMENTS} "
                "ORDER BY batch_id, document_key, ingested_at DESC) r "
                "ON r.document_key = d.document_key AND r.batch_id = d.batch_id"
            )
            text_expr = "r.raw_text"
            template_expr = "r.template_hash"
            language_expr = "COALESCE(d.language, r.language)"
            domain_expr = "COALESCE(d.domain, r.domain)"

    sql = f"""
        SELECT
            d.document_key,
            {doc_col("source_dataset")} AS source_dataset,
            {language_expr} AS language,
            {domain_expr} AS domain,
            {template_expr} AS template_hash,
            {text_expr} AS raw_text,
            {doc_col("text_char_length")} AS text_char_length,
            {doc_col("span_count")} AS span_count,
            {doc_col("entity_density")} AS entity_density,
            {doc_col("batch_id")} AS batch_id
        FROM {MART_DOCUMENTS} d
        {join_clause}
        WHERE d.batch_id = %s
        ORDER BY md5(d.document_key)
        LIMIT %s
    """
    rows = read_sql(conn, sql, (batch_id, int(max_docs)))
    documents: list[EvaluatedDoc] = []
    for row in rows:
        (
            document_key,
            source_dataset,
            language,
            domain,
            template_hash,
            raw_text,
            text_char_length,
            span_count,
            entity_density,
            batch_id,
        ) = row
        if raw_text is None:
            continue
        documents.append(
            EvaluatedDoc(
                document_key=str(document_key),
                raw_text=str(raw_text),
                language=language,
                domain=domain,
                template_hash=template_hash,
                modality="clean_structured_text",
                source_dataset=source_dataset,
                batch_id=batch_id,
                text_char_length=(
                    int(text_char_length)
                    if text_char_length is not None
                    else len(str(raw_text))
                ),
                span_count=int(span_count) if span_count is not None else None,
                entity_density=_safe_float(entity_density),
            )
        )
    return documents

def _load_structured_spans(
    conn: Any, document_keys: Sequence[str], batch_id: str
) -> dict[str, list[Span]]:
    """Load gold spans for the sampled documents."""
    from common.db import read_sql

    if not document_keys:
        return {}
    columns = _relation_columns(conn, MART_SPANS)
    required = {"document_key", "raw_entity_label", "start_offset", "end_offset"}
    if not required.issubset(columns):
        missing = sorted(required - columns)
        raise EvaluationError(f"{MART_SPANS} is missing columns: {missing}")
    tier_expr = "privacy_tier" if "privacy_tier" in columns else "NULL"
    sql = f"""
        SELECT document_key, raw_entity_label, start_offset, end_offset,
               {tier_expr} AS privacy_tier
        FROM {MART_SPANS}
        WHERE document_key = ANY(%s) AND batch_id = %s
    """
    rows = read_sql(conn, sql, (list(document_keys), batch_id))
    grouped: dict[str, list[Span]] = defaultdict(list)
    for document_key, raw_label, start, end, tier in rows:
        if start is None or end is None:
            continue
        label = canonicalize_label(raw_label)
        grouped[str(document_key)].append(
            Span(
                start=int(start),
                end=int(end),
                label=label,
                value="",
                privacy_tier=infer_privacy_tier(label, tier),
            )
        )
    return grouped

def _load_unstructured_documents(
    conn: Any, limit: int, batch_id: str
) -> tuple[list[EvaluatedDoc], list[float]]:
    """Build page-level OCR documents from the unstructured marts."""
    from common.db import read_sql, table_exists

    if not table_exists(conn, "marts", "fct_unstructured_extractions"):
        return [], []
    columns = _relation_columns(conn, MART_UNSTRUCTURED)
    if not {"document_key", "extracted_text"}.issubset(columns):
        return [], []
    page_expr = "page_number" if "page_number" in columns else "1"
    value_expr = "extracted_value" if "extracted_value" in columns else "NULL"
    label_expr = "raw_entity_label" if "raw_entity_label" in columns else "NULL"
    tier_expr = "privacy_tier" if "privacy_tier" in columns else "NULL"
    confidence_expr = (
        "ocr_confidence" if "ocr_confidence" in columns else "NULL"
    )
    language_expr = "language" if "language" in columns else "NULL"
    domain_expr = "domain" if "domain" in columns else "NULL"
    source_expr = (
        "source_dataset_key" if "source_dataset_key" in columns else "NULL"
    )

    sql = f"""
        SELECT document_key, {page_expr} AS page_number,
               extracted_text, {value_expr} AS extracted_value,
               {label_expr} AS raw_entity_label,
               {tier_expr} AS privacy_tier,
               {confidence_expr} AS ocr_confidence,
               {language_expr} AS language,
               {domain_expr} AS domain,
               {source_expr} AS source_dataset
        FROM {MART_UNSTRUCTURED}
        WHERE batch_id = %s
        ORDER BY md5(document_key || ':' || {page_expr}::text)
        LIMIT %s
    """
    rows = read_sql(conn, sql, (batch_id, max(100, int(limit) * 8)))
    grouped: dict[tuple[str, int], dict[str, Any]] = {}
    confidences: list[float] = []
    for row in rows:
        (
            document_key,
            page_number,
            extracted_text,
            extracted_value,
            raw_entity_label,
            privacy_tier,
            ocr_confidence,
            language,
            domain,
            source_dataset,
        ) = row
        if extracted_text is None:
            continue
        confidence = _safe_float(ocr_confidence)
        if confidence is not None:
            confidences.append(confidence)
        key = (str(document_key), int(page_number or 1))
        entry = grouped.setdefault(
            key,
            {
                "text": str(extracted_text),
                "language": language,
                "domain": domain,
                "source_dataset": source_dataset,
                "spans": [],
            },
        )
        if extracted_value is None or raw_entity_label is None:
            continue
        value = str(extracted_value)
        start = entry["text"].find(value)
        if start < 0:
            continue
        label = canonicalize_label(raw_entity_label)
        entry["spans"].append(
            Span(
                start=start,
                end=start + len(value),
                label=label,
                value=value,
                privacy_tier=infer_privacy_tier(label, privacy_tier),
            )
        )

    documents: list[EvaluatedDoc] = []
    for (document_key, page_number), entry in list(grouped.items())[:limit]:
        spans = _dedupe_overlaps(entry["spans"])
        documents.append(
            EvaluatedDoc(
                document_key=f"{document_key}:page:{page_number}",
                raw_text=entry["text"],
                language=entry["language"],
                domain=entry["domain"],
                template_hash=hashlib.sha256(
                    json.dumps(["ocr-source-document", batch_id, document_key]).encode()
                ).hexdigest(),
                modality="ocr_perturbed_pdf",
                source_dataset=entry["source_dataset"],
                batch_id=batch_id,
                spans=spans,
                text_char_length=len(entry["text"]),
                span_count=len(spans),
                entity_density=_safe_float(
                    len(spans) / max(1, len(entry["text"]) / 1000)
                ),
            )
        )
    return documents, confidences

def build_documents(
    conn: Any,
    *,
    max_docs: int,
    batch_id: str = "",
) -> tuple[list[EvaluatedDoc], list[float], Counter[str]]:
    """Load structured + unstructured evaluation documents."""
    if max_docs <= 0:
        raise EvaluationError("--max-docs must be a positive integer")
    if not batch_id:
        raise EvaluationError("A batch_id is required for evaluation")
    checkpoint = max(1, min(int(max_docs), int(max_docs * 0.85)))
    documents = _load_structured_documents(conn, checkpoint, batch_id)
    spans = _load_structured_spans(
        conn, [doc.document_key for doc in documents], batch_id
    )
    unknown = Counter()
    for document in documents:
        document.spans = spans.get(document.document_key, [])
        for span in document.spans:
            if span.label == "other":
                unknown[str(span.label)] += 1
        document.dominant_tier = dominant_privacy_tier(
            span.privacy_tier for span in document.spans
        )
        if document.span_count is None:
            document.span_count = len(document.spans)
        if document.entity_density is None:
            document.entity_density = len(document.spans) / max(
                1.0, len(document.raw_text) / 1000
            )

    remaining = max(0, int(max_docs) - len(documents))
    unstructured: list[EvaluatedDoc] = []
    confidences: list[float] = []
    if remaining:
        unstructured, confidences = _load_unstructured_documents(
            conn, remaining, batch_id
        )
    for document in unstructured:
        document.dominant_tier = dominant_privacy_tier(
            span.privacy_tier for span in document.spans
        )
        for span in document.spans:
            if span.label == "other":
                unknown[str(span.label)] += 1
    return [*documents, *unstructured], confidences, unknown

def _replace_run_rows(
    conn: Any,
    table: str,
    eval_run_id: str,
    columns: Sequence[str],
    rows: Sequence[Sequence[Any]],
) -> int:
    """Idempotently replace one run's rows in a single transaction."""
    from common.db import execute_values

    with conn:
        with conn.cursor() as cur:
            cur.execute(
                f"DELETE FROM {table} WHERE eval_run_id = %s", (eval_run_id,)
            )
        if not rows:
            return 0
        sql = f"INSERT INTO {table} ({', '.join(columns)}) VALUES %s"
        execute_values(conn, sql, rows)
        return len(rows)

def write_audit_rows(
    conn: Any, eval_run_id: str, records: Sequence[MissingnessRecord]
) -> int:
    """Write the missingness audit, replacing this run's prior rows."""
    columns = (
        "eval_run_id",
        "table_name",
        "column_name",
        "null_count",
        "total_count",
        "null_fraction",
        "handling",
    )
    rows = [
        (
            eval_run_id,
            record.table_name,
            record.column_name,
            record.null_count,
            record.total_count,
            record.null_fraction,
            record.handling,
        )
        for record in records
    ]
    return _replace_run_rows(
        conn, "raw.ml_data_audit_raw", eval_run_id, columns, rows
    )

def write_slice_rows(
    conn: Any, eval_run_id: str, rows: Sequence[tuple[Any, ...]]
) -> int:
    """Write metric rows to ``raw.ml_eval_slices_raw``."""
    columns = (
        "eval_run_id",
        "model_name",
        "split",
        "slice_type",
        "slice_value",
        "entity_type",
        "precision",
        "recall",
        "f1",
        "pr_auc",
        "support",
        "tp",
        "fp",
        "fn",
        "ci_low_f1",
        "ci_high_f1",
    )
    return _replace_run_rows(
        conn, "raw.ml_eval_slices_raw", eval_run_id, columns, rows
    )

def write_confusion_rows(
    conn: Any, eval_run_id: str, rows: Sequence[tuple[Any, ...]]
) -> int:
    """Write confusion rows to ``raw.ml_confusion_raw``."""
    columns = (
        "eval_run_id",
        "model_name",
        "split",
        "slice_type",
        "slice_value",
        "entity_type",
        "tp",
        "fp",
        "fn",
        "tn",
    )
    return _replace_run_rows(
        conn, "raw.ml_confusion_raw", eval_run_id, columns, rows
    )

def write_operational_rows(
    conn: Any, eval_run_id: str, rows: Sequence[tuple[Any, ...]]
) -> int:
    """Write operational trade-off rows to ``raw.ml_operational_raw``."""
    columns = (
        "eval_run_id",
        "model_name",
        "median_latency_ms",
        "p95_latency_ms",
        "docs_per_sec",
        "peak_ram_mb",
        "artifact_size_mb",
        "docs_evaluated",
    )
    return _replace_run_rows(
        conn, "raw.ml_operational_raw", eval_run_id, columns, rows
    )

def _audit_records(
    documents: Sequence[EvaluatedDoc],
    ocr_confidences: Sequence[float],
) -> list[MissingnessRecord]:
    """Build the audit for document and unstructured feature columns."""
    table = STAGING_DOCUMENTS
    records = [
        missingness_record(table, "raw_text", [doc.raw_text for doc in documents]),
        missingness_record(
            table, "language", [doc.language for doc in documents]
        ),
        missingness_record(table, "domain", [doc.domain for doc in documents]),
        missingness_record(
            table, "template_hash", [doc.template_hash for doc in documents]
        ),
        missingness_record(
            table,
            "text_char_length",
            [doc.text_char_length for doc in documents],
        ),
        missingness_record(
            table, "span_count", [doc.span_count for doc in documents]
        ),
        missingness_record(
            table, "entity_density", [doc.entity_density for doc in documents]
        ),
        missingness_record(
            MART_UNSTRUCTURED,
            "ocr_confidence",
            list(ocr_confidences),
        ),
    ]
    return records

def _sql_missingness_records(
    conn: Any,
    relation: str,
    columns: Sequence[str],
    batch_id: str,
) -> list[MissingnessRecord]:
    """Count nulls directly in the warehouse for the named columns."""
    from common.db import table_exists

    schema, _, table = relation.partition(".")
    if not table_exists(conn, schema, table):
        return []
    available = _relation_columns(conn, relation)
    selected = [column for column in columns if column in available]
    if not selected:
        return []
    filters = ", ".join(
        f"COUNT(*) FILTER (WHERE {column} IS NULL)" for column in selected
    )
    with conn.cursor() as cur:
        cur.execute(f"SELECT COUNT(*), {filters} FROM {relation} WHERE batch_id=%s", (batch_id,))
        row = cur.fetchone()
    total = int(row[0])
    records: list[MissingnessRecord] = []
    for index, column in enumerate(selected, start=1):
        nulls = int(row[index])
        records.append(
            MissingnessRecord(
                table_name=relation,
                column_name=column,
                null_count=nulls,
                total_count=total,
                null_fraction=(nulls / total) if total else 0.0,
                handling=handling_for_column(column),
            )
        )
    return records

def _collect_audit_records(
    conn: Any,
    documents: Sequence[EvaluatedDoc],
    ocr_confidences: Sequence[float],
    batch_id: str,
) -> list[MissingnessRecord]:
    """Prefer batch-scoped null counts; fall back to the sampled documents."""
    from common.db import table_exists

    columns = (
        "raw_text",
        "language",
        "domain",
        "template_hash",
        "text_char_length",
        "span_count",
        "entity_density",
    )
    records: list[MissingnessRecord] = []
    if table_exists(conn, "staging", "stg_pii_documents"):
        records.extend(
            _sql_missingness_records(conn, STAGING_DOCUMENTS, columns, batch_id)
        )
    elif table_exists(conn, "raw", "pii_documents_raw"):
        records.extend(
            _sql_missingness_records(conn, RAW_DOCUMENTS, columns, batch_id)
        )
    present = {record.column_name for record in records}
    if present != set(columns):
        fallback = _audit_records(documents, [])
        records.extend(
            record for record in fallback if record.column_name not in present
        )
    records.extend(
        _sql_missingness_records(
            conn, MART_UNSTRUCTURED, ("ocr_confidence",), batch_id
        )
    )
    if not any(record.column_name == "ocr_confidence" for record in records):
        records.append(
            missingness_record(
                MART_UNSTRUCTURED,
                "ocr_confidence",
                list(ocr_confidences),
            )
        )
    return records

def _print_headline(
    slice_rows: Sequence[tuple[Any, ...]],
    model_names: Sequence[str],
) -> None:
    print("\nHeadline test-split metrics (canonical entity level)")
    header = (
        f"{'model':<24}{'slice':<28}{'entity':<20}"
        f"{'F1':>7}{'95% CI':>18}{'P':>8}{'R':>8}{'AUC':>8}{'n':>7}"
    )
    print(header)
    print("-" * len(header))
    for row in slice_rows:
        (
            _run,
            model,
            _split,
            slice_type,
            slice_value,
            entity,
            precision,
            recall,
            f1,
            pr_auc,
            support,
            _tp,
            _fp,
            _fn,
            low,
            high,
        ) = row
        if slice_type != "overall":
            continue
        print(
            f"{model:<24}{slice_type + ':' + slice_value:<28}{entity:<20}"
            f"{f1:>7.3f}{f'[{low:.3f},{high:.3f}]':>18}"
            f"{precision:>8.3f}{recall:>8.3f}{pr_auc:>8.3f}{support:>7}"
        )
    for model in model_names:
        print(f"  model: {model}")

def _run_evaluation(args: argparse.Namespace) -> int:
    from common.config import get_settings
    from common.db import connect
    from common.lineage import emit_event
    from common.telemetry import new_trace_id, traced
    from pii_workload.runtime.evaluation_evidence import (
        publish_receipt,
        read_receipts,
        split_manifest,
    )

    settings = get_settings()
    eval_run_id = str(args.eval_run_id)
    max_docs = int(args.max_docs)
    bootstrap_iterations = int(args.bootstrap)
    if bootstrap_iterations < 0:
        raise EvaluationError("--bootstrap must be >= 0")
    existing = read_receipts(settings.data_dir / "evidence" / "evaluations", args.batch_id, eval_run_id)
    configuration = {"max_docs": max_docs, "bootstrap_iterations": bootstrap_iterations}
    if existing:
        if existing["split_manifest"]["payload"].get("configuration") != configuration:
            raise EvaluationError("Existing evaluation has different configuration; use a new eval_run_id")
        print(f"Evaluation {eval_run_id} already has verified immutable completion receipts.")
        return 0

    trace_id = new_trace_id()
    started = time.perf_counter()
    with traced(  # noqa: SIM117 - one trace wraps the DB connection lifecycle
        EVAL_JOB_NAME,
        trace_id=trace_id,
        attributes={"eval_run_id": eval_run_id, "max_docs": max_docs},
    ):
        with connect(settings) as conn:
            _require_relation(
                conn,
                MART_DOCUMENTS,
                "Run dbt (pipeline -> dbt_run) before evaluating.",
            )
            _require_relation(
                conn,
                MART_SPANS,
                "Run dbt (pipeline -> dbt_run) before evaluating.",
            )
            with conn.cursor() as cur:
                cur.execute(f"SELECT COUNT(*) FROM {MART_DOCUMENTS} WHERE batch_id=%s", (args.batch_id,))
                total_docs = int(cur.fetchone()[0])
                cur.execute(f"SELECT COUNT(*) FROM {MART_SPANS} WHERE batch_id=%s", (args.batch_id,))
                total_spans = int(cur.fetchone()[0])
            if total_docs == 0:
                raise EvaluationError(
                    f"{MART_DOCUMENTS} is empty. Load raw data, then run dbt "
                    "to build the marts before evaluating."
                )
            if total_spans == 0:
                raise EvaluationError(
                    f"{MART_SPANS} is empty. dbt span models must be rebuilt "
                    "before evaluating."
                )

            documents, ocr_confidences, unknown = build_documents(
                conn, max_docs=max_docs, batch_id=args.batch_id
            )
            if not documents:
                raise EvaluationError(
                    "No documents with raw_text were loaded. Check that "
                    f"{STAGING_DOCUMENTS} (or {RAW_DOCUMENTS}) is populated."
                )

            splits = split_documents(documents, seed=42)
            groups = groups_for_documents(documents)
            index_by_id = {id(doc): index for index, doc in enumerate(documents)}
            split_indices = {
                name: [index_by_id[id(doc)] for doc in docs]
                for name, docs in splits.items()
            }
            assert_no_group_overlap(groups, split_indices)
            manifest = split_manifest(documents, splits, groups, batch_id=args.batch_id,
                                      eval_run_id=eval_run_id)
            manifest["configuration"] = configuration
            manifest_hash, manifest_path = publish_receipt(
                settings.data_dir / "evidence" / "evaluations", manifest, "split_manifest"
            )
            print(f"Frozen evaluation membership: {manifest_path} sha256={manifest_hash}")
            train_groups = set(groups_for_documents(splits["train"]))
            test_groups = set(groups_for_documents(splits["test"]))
            val_groups = set(groups_for_documents(splits["validation"]))
            print(
                "Grouped split assertion passed: "
                f"train={len(splits['train'])} "
                f"validation={len(splits['validation'])} "
                f"test={len(splits['test'])} docs; "
                f"train_groups={len(train_groups)} "
                f"val_groups={len(val_groups)} "
                f"test_groups={len(test_groups)}; "
                "template/document group overlap = 0"
            )
            print(
                f"Loaded {total_docs} mart docs / {total_spans} mart spans; "
                f"evaluating on {len(documents)} sampled docs "
                f"(test split is the only scored split)."
            )
            if unknown:
                print(f"Excluded unknown/other gold spans: {dict(unknown)}")

            test_docs = splits["test"]
            test_texts = [doc.raw_text for doc in test_docs]

            audit_records = _collect_audit_records(
                conn, documents, ocr_confidences, args.batch_id
            )
            audit_written = write_audit_rows(conn, eval_run_id, audit_records)
            print(f"Missingness audit rows: {audit_written}")

            regex_predictions, regex_latencies = run_regex_detector(test_texts)
            runtime = load_ner_runtime()
            if runtime.used_fallback:
                print(
                    "spaCy model unavailable; using documented fallback "
                    f"{runtime.name} ({runtime.fallback_reason})"
                )
            ner_predictions, ner_latencies = run_detector(
                runtime, test_texts
            )

            emit_event(
                EVAL_JOB_NAME,
                "START",
                inputs=[MART_DOCUMENTS, MART_SPANS],
                outputs=[
                    "raw.ml_data_audit_raw",
                    "raw.ml_eval_slices_raw",
                    "raw.ml_confusion_raw",
                    "raw.ml_operational_raw",
                ],
                run_id=trace_id,
                facets={"eval_run_id": eval_run_id},
            )

            all_slice_rows: list[tuple[Any, ...]] = []
            all_confusion_rows: list[tuple[Any, ...]] = []
            operational_rows: list[tuple[Any, ...]] = []
            model_names = ["regex_baseline", runtime.name]
            for model_name, predictions, latencies, artifact_size in (
                (
                    "regex_baseline",
                    regex_predictions,
                    regex_latencies,
                    0.0,
                ),
                (
                    runtime.name,
                    ner_predictions,
                    ner_latencies,
                    runtime.artifact_size_mb,
                ),
            ):
                scores = score_documents(test_docs, predictions)
                slice_rows = build_metric_rows(
                    eval_run_id,
                    model_name,
                    scores,
                    bootstrap_iterations=bootstrap_iterations,
                )
                confusion_rows = build_confusion_rows(
                    eval_run_id, model_name, scores
                )
                all_slice_rows.extend(slice_rows)
                all_confusion_rows.extend(confusion_rows)
                operational_rows.append(
                    operational_metrics(
                        eval_run_id,
                        model_name,
                        latencies,
                        len(test_docs),
                        artifact_size,
                    )
                )

            slice_written = write_slice_rows(
                conn, eval_run_id, all_slice_rows
            )
            confusion_written = write_confusion_rows(
                conn, eval_run_id, all_confusion_rows
            )
            operational_written = write_operational_rows(
                conn, eval_run_id, operational_rows
            )
            publish_receipt(settings.data_dir / "evidence" / "evaluations", {
                "kind": "evaluation_completion", "schema_version": 1,
                "batch_id": args.batch_id, "eval_run_id": eval_run_id,
                "split_manifest_sha256": manifest_hash,
                "metric_attribution": "detector_only", "models": model_names,
                "slice_rows": all_slice_rows, "confusion_rows": all_confusion_rows,
                "model_artifact_identity": "NOT_VERIFIED",
                "policy_evaluation": "NOT_PERFORMED",
            }, "completion")

            _print_headline(all_slice_rows, model_names)
            elapsed = time.perf_counter() - started
            print(
                f"\nWrote {slice_written} slice rows, "
                f"{confusion_written} confusion rows, "
                f"{operational_written} operational rows for "
                f"eval_run_id={eval_run_id} in {elapsed:.1f}s "
                f"(trace_id={trace_id})."
            )

            emit_event(
                EVAL_JOB_NAME,
                "COMPLETE",
                inputs=[MART_DOCUMENTS, MART_SPANS],
                outputs=[
                    "raw.ml_data_audit_raw",
                    "raw.ml_eval_slices_raw",
                    "raw.ml_confusion_raw",
                    "raw.ml_operational_raw",
                ],
                run_id=trace_id,
                facets={
                    "eval_run_id": eval_run_id,
                    "slice_rows": slice_written,
                    "docs_evaluated": len(test_docs),
                },
            )
    return 0

def build_parser() -> argparse.ArgumentParser:
    """CLI parser for the evaluation job."""
    parser = argparse.ArgumentParser(
        description="Evaluate regex and local NER PII detectors on dbt marts."
    )
    parser.add_argument("--batch-id", required=True)
    parser.add_argument(
        "--eval-run-id",
        required=True,
        help="Versioned run id, e.g. 20261126T061500Z_ab12cd3",
    )
    parser.add_argument(
        "--max-docs",
        type=int,
        default=None,
        help="Maximum sampled documents (default PII_EVAL_MAX_DOCS=4000)",
    )
    parser.add_argument(
        "--bootstrap",
        type=int,
        default=None,
        help="Bootstrap iterations for F1 CIs (default PII_EVAL_BOOTSTRAP=1000)",
    )
    return parser

def main(argv: Sequence[str] | None = None) -> int:
    """Entry point used by ``python -m ml.evaluate_pii_detectors``."""
    parser = build_parser()
    args = parser.parse_args(argv)
    from common.config import get_settings

    settings = get_settings()
    if args.max_docs is None:
        args.max_docs = settings.eval_max_docs
    if args.bootstrap is None:
        args.bootstrap = settings.eval_bootstrap
    try:
        return _run_evaluation(args)
    except EvaluationError as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 1
    except Exception as error:  # noqa: BLE001 - actionable CLI failure
        print(
            f"ERROR: evaluation failed ({type(error).__name__}): {error}\n"
            "Check PII_DB_HOST/PORT/NAME/USER/PASSWORD and that "
            "`docker compose up -d postgres` plus dbt have run.",
            file=sys.stderr,
        )
        return 1

if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
