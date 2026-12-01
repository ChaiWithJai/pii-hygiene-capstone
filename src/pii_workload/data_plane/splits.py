"""Freeze group-isolated membership before any fitted preprocessing or training."""

from __future__ import annotations

import hashlib
import re

from pii_workload.data_plane.artifacts import ArtifactStore
from pii_workload.workspace.manifest import Workspace, content_hash


def verified_split_documents(store: ArtifactStore, dataset_ref: str, split_ref: str,
                             workspace_id: str, manifest_sha256: str) -> dict[str, list[dict]]:
    """Resolve exact dataset membership before any consumer scores or trains."""
    dataset, split = store.get(dataset_ref), store.get(split_ref)
    expected = {"workspace_id": workspace_id, "workspace_manifest_sha256": manifest_sha256}
    for artifact, kind in ((dataset, "dataset"), (split, "split")):
        if not isinstance(artifact, dict) or artifact.get("kind") != kind or any(
            artifact.get(key) != value for key, value in expected.items()
        ):
            raise ValueError("split/dataset workspace scope mismatch")
    if dataset.get("quality_gate") != "PASS" or split.get("dataset_release") != dataset_ref:
        raise ValueError("split requires its exact passing dataset")
    artifact = store.get(dataset["documents_sha256"])
    if artifact.get("kind") != "documents" or artifact.get("workspace_id") != workspace_id:
        raise ValueError("document artifact scope mismatch")
    documents = artifact["documents"]
    by_key = {doc["document_key"]: doc for doc in documents}
    if not by_key or len(by_key) != len(documents):
        raise ValueError("empty or duplicate dataset membership")
    partitions = {name: [] for name in ("train", "validation", "test")}
    seen, groups = set(), {}
    folds = split.get("folds")
    if type(folds) is not int or folds < 2:
        raise ValueError("invalid training fold count")
    for member in split["members"]:
        key, partition = member["document_key"], member["partition"]
        if key not in by_key or key in seen or partition not in partitions:
            raise ValueError("split membership is foreign, duplicate or invalid")
        seen.add(key)
        group = template_group(by_key[key])
        if member.get("group_sha256") != group:
            raise ValueError("split group does not match dataset content")
        fold = member.get("training_fold")
        if partition == "train":
            if type(fold) is not int or not 0 <= fold < folds:
                raise ValueError("invalid training fold")
        elif fold is not None:
            raise ValueError("held-out member cannot have a training fold")
        assignment = (partition, fold)
        if group in groups and groups[group] != assignment:
            raise ValueError("template group leaks across partitions or folds")
        groups[group] = assignment
        partitions[partition].append(by_key[key])
    if seen != set(by_key):
        raise ValueError("split membership is incomplete")
    if split.get("partition_counts") != {key: len(value) for key, value in partitions.items()}:
        raise ValueError("split partition counts mismatch")
    return partitions


def template_group(document: dict) -> str:
    """Conservative cross-source template identity; no corpus-fitted transform.

    Mask annotated characters, collapse runs and whitespace, then hash. This
    groups known templates, not semantic near-duplicates (explicitly unverified).
    """
    text = list(document["text"])
    for span in document["spans"]:
        text[span["start"]:span["end"]] = ["\0"] * (span["end"] - span["start"])
    masked = re.sub("\0+", "<PII>", "".join(text))
    return hashlib.sha256(" ".join(masked.split()).encode()).hexdigest()


def freeze_split(workspace: Workspace, store: ArtifactStore, dataset_ref: str,
                 *, seed: int = 42, folds: int = 5) -> str:
    if type(seed) is not int or type(folds) is not int or folds < 2:
        raise ValueError("integer seed and at least two folds required")
    dataset = store.get(dataset_ref)
    expected = {"kind": "dataset", "workspace_id": workspace.workspace_id,
                "workspace_manifest_sha256": workspace.manifest_sha256, "quality_gate": "PASS"}
    if not isinstance(dataset, dict) or any(dataset.get(k) != v for k, v in expected.items()):
        raise ValueError("dataset is not a passing release for this workspace contract")
    artifact = store.get(dataset["documents_sha256"])
    if artifact.get("kind") != "documents" or artifact.get("workspace_id") != workspace.workspace_id:
        raise ValueError("document artifact scope mismatch")
    members = []
    seen = set()
    for document in artifact["documents"]:
        key = document["document_key"]
        if key in seen:
            raise ValueError("duplicate document in dataset artifact")
        seen.add(key)
        group = template_group(document)
        bucket = int(content_hash(["partition-v1", seed, group])[:16], 16) % 10000
        partition = "train" if bucket < 7000 else "validation" if bucket < 8500 else "test"
        fold = int(content_hash(["fold-v1", seed, group])[:16], 16) % folds if partition == "train" else None
        members.append({"document_key": key, "group_sha256": group, "partition": partition,
                        "training_fold": fold})
    if not members:
        raise ValueError("cannot split an empty dataset")
    return store.put({
        "schema_version": 1, "kind": "split", "workspace_id": workspace.workspace_id,
        "workspace_manifest_sha256": workspace.manifest_sha256, "dataset_release": dataset_ref,
        "algorithm": "masked-template-sha256-v1", "seed": seed, "folds": folds,
        "members": sorted(members, key=lambda member: member["document_key"]),
        "partition_counts": {name: sum(m["partition"] == name for m in members)
                             for name in ("train", "validation", "test")},
        "semantic_near_duplicate_audit": "NOT_VERIFIED",
        "k_fold_evaluation": "NOT_VERIFIED",
        "preprocessing_fit_provenance": "NOT_VERIFIED",
    })
