"""Manifest-driven document normalization with explicit rejected-record evidence."""

from __future__ import annotations

import csv
import json
from collections.abc import Iterator
from typing import Any

from pii_workload.workspace.manifest import Workspace, content_hash, file_hash, scoped_path


def records(workspace: Workspace, source: dict) -> Iterator[tuple[int, Any]]:
    path = scoped_path(workspace.root, source["path"])
    if file_hash(path) != source["sha256"]:
        raise ValueError("source changed after workspace validation")
    if source["format"] == "parquet":
        import pyarrow.parquet as pq
        index = 0
        for batch in pq.ParquetFile(path).iter_batches(batch_size=1000):
            for row in batch.to_pylist():
                index += 1
                yield index, row
    else:
        with path.open(encoding="utf-8", newline="") as stream:
            if source["format"] == "csv":
                yield from enumerate(csv.DictReader(stream), 1)
            else:
                for index, line in enumerate(stream, 1):
                    try:
                        yield index, json.loads(line)
                    except json.JSONDecodeError:
                        yield index, None
    if file_hash(path) != source["sha256"]:
        raise ValueError("source changed during ingestion; discard output")


def normalize(workspace: Workspace) -> tuple[list[dict], list[dict]]:
    """Return accepted documents and metadata-only quarantine entries.

    A duplicate invalidates every occurrence; the first copy cannot leak into
    accepted output. Unknown labels are quarantined, never silently negatives.
    Callers publish only after this function returns and all hashes reverify.
    """
    accepted: dict[str, dict] = {}
    quarantine = []
    seen: dict[str, dict] = {}
    for source in workspace.sources:
        fields = source["fields"]
        for index, row in records(workspace, source):
            provenance = {"source_id": source["id"], "source_sha256": source["sha256"], "row": index}
            try:
                if not isinstance(row, dict):
                    raise ValueError("malformed_record")
                raw_id, text = row.get(fields["id"]), row.get(fields["text"])
                if type(raw_id) not in (str, int) or str(raw_id) == "":
                    raise ValueError("missing_record_id")
                key = content_hash([workspace.workspace_id, source["id"], str(raw_id)])
                if key in seen:
                    if key in accepted:
                        prior = accepted.pop(key)
                        quarantine.append({**prior["provenance"], "reason": "duplicate_record_id"})
                    raise ValueError("duplicate_record_id")
                seen[key] = provenance
                if not isinstance(text, str) or not text.strip():
                    raise ValueError("missing_text")
                spans = row.get(fields["spans"])
                if isinstance(spans, str):
                    try:
                        spans = json.loads(spans)
                    except json.JSONDecodeError as exc:
                        raise ValueError("invalid_annotations") from exc
                if not isinstance(spans, list):
                    raise ValueError("missing_annotations")
                normalized = []
                for span in spans:
                    if not isinstance(span, dict):
                        raise ValueError("invalid_span")
                    start, end, label = span.get("start"), span.get("end"), span.get("label")
                    if type(start) is not int or type(end) is not int or not 0 <= start < end <= len(text):
                        raise ValueError("invalid_span_bounds")
                    if not isinstance(label, str) or label not in workspace.taxonomy:
                        raise ValueError("unknown_label")
                    normalized.append({"start": start, "end": end, "label": label})
                accepted[key] = {"document_key": key, "text": text, "spans": normalized,
                                 "provenance": provenance}
            except ValueError as exc:
                quarantine.append({**provenance, "reason": str(exc)})
    return list(accepted.values()), quarantine
