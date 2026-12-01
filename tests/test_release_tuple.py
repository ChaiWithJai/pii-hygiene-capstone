import hashlib
import json
from dataclasses import replace

import pytest

from pii_workload.data_plane.artifacts import ArtifactStore
from pii_workload.data_plane.splits import freeze_split
from pii_workload.governance_plane.release import ReleaseTuple, review_readiness, verify_tuple
from pii_workload.workspace.manifest import Workspace


@pytest.fixture
def release(tmp_path):
    store = ArtifactStore(tmp_path)
    source = b'{"id":"doc","text":"hello","spans":[]}\n'
    (tmp_path / "source.jsonl").write_bytes(source)
    manifest = {"schema_version": 1, "workspace_id": "one", "intended_use": "synthetic test",
                "sources": [{"id": "fixture", "path": "source.jsonl", "format": "jsonl",
                             "sha256": hashlib.sha256(source).hexdigest(), "rights": "synthetic",
                             "fields": {"id": "id", "text": "text", "spans": "spans"}}],
                "taxonomy": {"email": "Email"}, "risk": {"max_leakage_rate": 0.1,
                "max_utility_loss": 0.1, "max_quarantine_rate": 0.1},
                "detectors": [], "policies": [], "human_approval_required": True}
    path = tmp_path / "workspace.json"
    path.write_text(json.dumps(manifest))
    workspace = Workspace.load(path)

    def put(kind, **fields):
        return store.put({"schema_version": 1, "workspace_id": "one", "kind": kind,
                          "workspace_manifest_sha256": workspace.manifest_sha256, **fields})

    documents = put("documents", documents=[{"document_key": "doc", "text": "hello", "spans": []}])
    dataset = put("dataset", documents_sha256=documents, quality_gate="PASS")
    split = freeze_split(workspace, store, dataset)
    model = put("model", dataset_release=dataset, split_manifest_sha256=split)
    policy = put("policy", model_release=model)
    workload = put("workload")
    fields = {"dataset_release": dataset, "split_manifest_sha256": split,
              "model_release": model, "policy_release": policy, "workload_release": workload,
              "eval_run_id": "eval1"}
    evidence = put("evidence", **fields)
    return ReleaseTuple(workspace_id="one", workspace_manifest_sha256=workspace.manifest_sha256,
                        evidence_sha256=evidence, **fields), store, workspace


def test_complete_integrity_graph_is_not_approval(release):
    candidate, store, workspace = release
    findings = verify_tuple(candidate, store, workspace=workspace)
    assert findings[-1]["requirement_id"] == "RELEASE-MEASURED-EXPERIMENT"
    assert findings[-1]["result"] == "NOT_VERIFIED"
    assert all(f["result"] == "PASS" for f in findings[:-1])
    result = review_readiness(candidate, store, [], workspace=workspace)
    assert result["status"] == "NOT_VERIFIED"
    assert result["human_approval"] == "NOT_VERIFIED"
    assert result["queue_completeness"] == "NOT_VERIFIED"


@pytest.mark.parametrize("field,value", [("workspace_id", "two"), ("eval_run_id", "eval2"),
                                       ("workspace_manifest_sha256", "b" * 64)])
def test_scope_mixing_rejected(release, field, value):
    candidate, store, workspace = release
    assert any(f["result"] == "FAIL" for f in verify_tuple(replace(candidate, **{field: value}), store, workspace=workspace))


def test_missing_artifact_is_not_success(release):
    candidate, store, workspace = release
    result = verify_tuple(replace(candidate, model_release="0" * 64), store, workspace=workspace)
    assert any(f["result"] == "NOT_VERIFIED" for f in result)
    assert any(f["result"] == "FAIL" for f in result)


@pytest.mark.parametrize("status,expected", [("OPEN", "NOT_VERIFIED"), ("ESCALATED", "NOT_VERIFIED"),
                                           ("APPROVED", "ELIGIBLE_FOR_REVIEW"), ("DISMISSED", "ELIGIBLE_FOR_REVIEW")])
def test_human_task_states(release, status, expected):
    candidate, store, workspace = release
    tasks = [{"id": "task1", "workspace_id": "one", "release_sha256": candidate.sha256, "status": status}]
    readiness = review_readiness(candidate, store, tasks, workspace=workspace)
    assert readiness["status"] == "NOT_VERIFIED"  # Synthetic envelopes lack measured evidence.
    assert readiness["findings"][-1]["result"] == ("PASS" if expected == "ELIGIBLE_FOR_REVIEW" else "NOT_VERIFIED")
    tasks[0]["workspace_id"] = "two"
    assert review_readiness(candidate, store, tasks, workspace=workspace)["status"] == "NOT_VERIFIED"


def test_version_label_cannot_replace_hash(release):
    candidate, _, _ = release
    with pytest.raises(ValueError):
        replace(candidate, model_release="best-model-v1")


def test_manifest_hash_without_loaded_workspace_is_not_verified(release):
    candidate, store, _ = release
    findings = {f["requirement_id"]: f["result"] for f in verify_tuple(candidate, store)}
    assert findings["RELEASE-WORKSPACE-MANIFEST"] == "NOT_VERIFIED"
    assert findings["RELEASE-SOURCE-IDENTITY"] == "NOT_VERIFIED"
    assert review_readiness(candidate, store, [])["status"] == "NOT_VERIFIED"


def test_source_bytes_are_rechecked_after_loading(release):
    candidate, store, workspace = release
    (workspace.root / "source.jsonl").write_text("changed")
    findings = {f["requirement_id"]: f["result"] for f in verify_tuple(candidate, store, workspace=workspace)}
    assert findings["RELEASE-WORKSPACE-MANIFEST"] == "PASS"
    assert findings["RELEASE-SOURCE-IDENTITY"] == "FAIL"


def test_metadata_only_workspace_does_not_verify_sources(release):
    candidate, store, workspace = release
    metadata = Workspace.load(workspace.root / "workspace.json", verify_sources=False)
    findings = {f["requirement_id"]: f["result"] for f in verify_tuple(candidate, store, workspace=metadata)}
    assert findings["RELEASE-WORKSPACE-MANIFEST"] == "PASS"
    assert findings["RELEASE-SOURCE-IDENTITY"] == "NOT_VERIFIED"
