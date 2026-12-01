from dataclasses import replace
from types import SimpleNamespace

import pytest

from pii_workload.data_plane.artifacts import ArtifactStore
from pii_workload.data_plane.splits import freeze_split
from pii_workload.governance_plane.release import ReleaseTuple, review_readiness, verify_tuple


@pytest.fixture
def release(tmp_path):
    store = ArtifactStore(tmp_path)

    def put(kind, **fields):
        return store.put({"schema_version": 1, "workspace_id": "one", "kind": kind,
                          "workspace_manifest_sha256": "a" * 64, **fields})

    documents = put("documents", documents=[{"document_key": "doc", "text": "hello", "spans": []}])
    dataset = put("dataset", documents_sha256=documents, quality_gate="PASS")
    split = freeze_split(SimpleNamespace(workspace_id="one", manifest_sha256="a" * 64), store, dataset)
    model = put("model", dataset_release=dataset, split_manifest_sha256=split)
    policy = put("policy", model_release=model)
    workload = put("workload")
    fields = {"dataset_release": dataset, "split_manifest_sha256": split,
              "model_release": model, "policy_release": policy, "workload_release": workload,
              "eval_run_id": "eval1"}
    evidence = put("evidence", **fields)
    return ReleaseTuple(workspace_id="one", workspace_manifest_sha256="a" * 64,
                        evidence_sha256=evidence, **fields), store


def test_complete_integrity_graph_is_not_approval(release):
    candidate, store = release
    assert all(f["result"] == "PASS" for f in verify_tuple(candidate, store))
    result = review_readiness(candidate, store, [])
    assert result["status"] == "ELIGIBLE_FOR_REVIEW"
    assert result["human_approval"] == "NOT_VERIFIED"
    assert result["queue_completeness"] == "NOT_VERIFIED"


@pytest.mark.parametrize("field,value", [("workspace_id", "two"), ("eval_run_id", "eval2"),
                                       ("workspace_manifest_sha256", "b" * 64)])
def test_scope_mixing_rejected(release, field, value):
    candidate, store = release
    assert any(f["result"] == "FAIL" for f in verify_tuple(replace(candidate, **{field: value}), store))


def test_missing_artifact_is_not_success(release):
    candidate, store = release
    result = verify_tuple(replace(candidate, model_release="0" * 64), store)
    assert any(f["result"] == "NOT_VERIFIED" for f in result)
    assert any(f["result"] == "FAIL" for f in result)


@pytest.mark.parametrize("status,expected", [("OPEN", "NOT_VERIFIED"), ("ESCALATED", "NOT_VERIFIED"),
                                           ("APPROVED", "ELIGIBLE_FOR_REVIEW"), ("DISMISSED", "ELIGIBLE_FOR_REVIEW")])
def test_human_task_states(release, status, expected):
    candidate, store = release
    tasks = [{"id": "task1", "workspace_id": "one", "release_sha256": candidate.sha256, "status": status}]
    assert review_readiness(candidate, store, tasks)["status"] == expected
    tasks[0]["workspace_id"] = "two"
    assert review_readiness(candidate, store, tasks)["status"] == "NOT_VERIFIED"


def test_version_label_cannot_replace_hash(release):
    candidate, _ = release
    with pytest.raises(ValueError):
        replace(candidate, model_release="best-model-v1")
