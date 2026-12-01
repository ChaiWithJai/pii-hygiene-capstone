"""Immutable, scoped evaluation inputs and completion receipts (no raw text)."""

import json
import os
from pathlib import Path

from pii_workload.data_plane.artifacts import ArtifactStore
from pii_workload.workspace.manifest import content_hash, identifier


def read_receipts(root: Path, batch_id: str, eval_run_id: str):
    directory = root / identifier(batch_id) / identifier(eval_run_id)
    if not (directory / "completion.json").exists():
        return None
    store = ArtifactStore(directory / "objects")
    receipts = {}
    for name, kind in (("split_manifest", "evaluation_split_manifest"),
                       ("completion", "evaluation_completion")):
        payload = json.loads((directory / f"{name}.json").read_bytes())
        digest = content_hash(payload)
        if store.get(digest) != payload:
            raise ValueError("evaluation receipt integrity failure")
        if (payload.get("batch_id"), payload.get("eval_run_id"), payload.get("kind")) != (batch_id, eval_run_id, kind):
            raise ValueError("evaluation receipt scope mismatch")
        receipts[name] = {"sha256": digest, "payload": payload}
    if receipts["completion"]["payload"]["split_manifest_sha256"] != receipts["split_manifest"]["sha256"]:
        raise ValueError("evaluation receipt linkage mismatch")
    return receipts


def split_manifest(documents, splits, groups, *, batch_id, eval_run_id):
    if len(groups) != len(documents) or not documents:
        raise ValueError("nonempty documents require one group each")
    positions = {id(doc): index for index, doc in enumerate(documents)}
    if len(positions) != len(documents):
        raise ValueError("duplicate document objects")
    assignments = {}
    group_splits = {}
    for split, members in splits.items():
        if split not in {"train", "validation", "test"}:
            raise ValueError("unknown split")
        for doc in members:
            index = positions.get(id(doc))
            if index is None or index in assignments:
                raise ValueError("split membership must be exact and unique")
            group = groups[index]
            if group in group_splits and group_splits[group] != split:
                raise ValueError("group crosses splits")
            group_splits[group] = split
            assignments[index] = split
    if len(assignments) != len(documents):
        raise ValueError("split membership is incomplete")
    members = []
    keys = set()
    for index, doc in enumerate(documents):
        if doc.batch_id != batch_id or doc.document_key in keys:
            raise ValueError("document scope mismatch or duplicate identity")
        keys.add(doc.document_key)
        members.append({
            "document_key": doc.document_key, "source_dataset": doc.source_dataset,
            "modality": doc.modality, "split": assignments[index],
            "group_sha256": content_hash(groups[index]),
            "input_sha256": content_hash({
                "text": doc.raw_text, "language": doc.language, "domain": doc.domain,
                "spans": [{"start": span.start, "end": span.end, "label": span.label,
                           "privacy_tier": span.privacy_tier} for span in doc.spans],
            }),
        })
    return {
        "kind": "evaluation_split_manifest", "schema_version": 1,
        "batch_id": identifier(batch_id), "eval_run_id": identifier(eval_run_id),
        "seed": 42, "members": members, "scored_split": "test",
        "metric_attribution": "detector_only",
        "preprocessing_before_split": "label canonicalization and OCR reconstruction",
        "split_before_preprocessing": "NOT_VERIFIED", "k_fold": "NOT_VERIFIED",
        "source_snapshot_completeness": "NOT_VERIFIED",
    }


def publish_receipt(root: Path, payload: dict, name: str) -> tuple[str, Path]:
    """A run/name cannot be rebound to changed content, including on retry."""
    directory = root / identifier(payload["batch_id"]) / identifier(payload["eval_run_id"])
    store = ArtifactStore(directory / "objects")
    digest = store.put(payload)
    target = directory / f"{identifier(name)}.json"
    try:
        os.link(store.path(digest), target)
    except FileExistsError:
        if target.read_bytes() != store.path(digest).read_bytes():
            raise ValueError("evaluation receipt conflict; use a new eval_run_id") from None
    descriptor = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)
    return digest, target
