from types import SimpleNamespace

import pytest

from pii_workload.data_plane.artifacts import ArtifactStore
from pii_workload.data_plane.splits import freeze_split, template_group, verified_split_documents


def test_templates_are_isolated_across_sources_and_stable(tmp_path):
    store = ArtifactStore(tmp_path)
    workspace = SimpleNamespace(workspace_id="one", manifest_sha256="a" * 64)
    docs = [
        {"document_key": "source-a", "text": "Dear Alice, hello", "spans": [{"start": 5, "end": 10}]},
        {"document_key": "source-b", "text": "Dear Bob, hello", "spans": [{"start": 5, "end": 8}]},
    ]
    assert template_group(docs[0]) == template_group(docs[1])
    document_ref = store.put({"kind": "documents", "workspace_id": "one", "documents": docs})
    dataset_ref = store.put({"kind": "dataset", "workspace_id": "one",
                             "workspace_manifest_sha256": "a" * 64,
                             "quality_gate": "PASS", "documents_sha256": document_ref})
    digest = freeze_split(workspace, store, dataset_ref)
    assert freeze_split(workspace, store, dataset_ref) == digest
    split = store.get(digest)
    partitions = verified_split_documents(store, dataset_ref, digest, "one", "a" * 64)
    assert sum(map(len, partitions.values())) == 2
    for mutation in ("foreign", "missing", "duplicate", "wrong_group", "leak", "wrong_count"):
        changed = store.get(digest)
        if mutation == "foreign":
            changed["members"][0]["document_key"] = "not-in-dataset"
        elif mutation == "missing":
            changed["members"].pop()
        elif mutation == "duplicate":
            changed["members"].append(changed["members"][0])
        elif mutation == "wrong_group":
            changed["members"][0]["group_sha256"] = "0" * 64
        elif mutation == "leak":
            changed["members"][0]["partition"] = (
                "test" if changed["members"][1]["partition"] != "test" else "validation"
            )
            changed["members"][0]["training_fold"] = None
        else:
            changed["partition_counts"]["test"] += 1
        with pytest.raises(ValueError):
            verified_split_documents(store, dataset_ref, store.put(changed), "one", "a" * 64)
    first, second = split["members"]
    assert first["partition"] == second["partition"]
    assert first["training_fold"] == second["training_fold"]
    assert split["k_fold_evaluation"] == "NOT_VERIFIED"
    workspace.manifest_sha256 = "b" * 64
    with pytest.raises(ValueError, match="workspace contract"):
        freeze_split(workspace, store, dataset_ref)


def test_hold_cannot_be_split(tmp_path):
    store = ArtifactStore(tmp_path)
    workspace = SimpleNamespace(workspace_id="one", manifest_sha256="a" * 64)
    digest = store.put({"kind": "dataset", "workspace_id": "one",
                        "workspace_manifest_sha256": "a" * 64, "quality_gate": "HOLD"})
    with pytest.raises(ValueError):
        freeze_split(workspace, store, digest)
