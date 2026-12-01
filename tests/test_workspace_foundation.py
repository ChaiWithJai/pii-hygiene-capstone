import hashlib
import json

import pytest

from pii_workload.data_plane.artifacts import ArtifactStore
from pii_workload.data_plane.connectors import normalize
from pii_workload.workspace.manifest import Workspace, scoped_path


@pytest.fixture
def manifest(tmp_path):
    source = b'{"key":"1","body":"synthetic fixture","labels":[]}\n'
    (tmp_path / "input.jsonl").write_bytes(source)
    payload = {
        "schema_version": 1,
        "workspace_id": "second-corpus",
        "intended_use": "Evaluate synthetic fixture redaction for post-training",
        "human_approval_required": True,
        "sources": [{"id": "fixture", "path": "input.jsonl", "format": "jsonl",
                     "sha256": hashlib.sha256(source).hexdigest(), "rights": "synthetic-owned",
                     "fields": {"id": "key", "text": "body", "spans": "labels"}}],
        "taxonomy": {"EMAIL": "Email address"},
        "risk": {"max_leakage_rate": 0.01, "max_utility_loss": 0.3, "max_quarantine_rate": 0.05},
        "detectors": [], "policies": [],
    }
    path = tmp_path / "workspace.json"
    path.write_text(json.dumps(payload))
    return path, payload


def test_workspace_binds_source_and_contract(manifest):
    path, _ = manifest
    workspace = Workspace.load(path)
    assert workspace.workspace_id == "second-corpus"
    assert len(workspace.manifest_sha256) == 64
    (path.parent / "input.jsonl").write_text("changed")
    with pytest.raises(ValueError, match="hash mismatch"):
        Workspace.load(path)


def test_workspace_nested_state_is_frozen(manifest):
    path, _ = manifest
    workspace = Workspace.load(path)
    with pytest.raises(TypeError):
        workspace.risk["max_quarantine_rate"] = 1
    with pytest.raises(TypeError):
        workspace.sources[0]["fields"]["text"] = "different"
    with pytest.raises(TypeError):
        Workspace()
    assert workspace.sources_verified is True
    assert Workspace.load(path, verify_sources=False).sources_verified is False


@pytest.mark.parametrize("field,value", [
    ("human_approval_required", False), ("schema_version", True),
    ("workspace_id", "../escape"), ("intended_use", ""),
    ("sources", []), ("taxonomy", {}),
    ("risk", {"max_leakage_rate": float("nan"), "max_utility_loss": 0, "max_quarantine_rate": 0}),
])
def test_invalid_contract_rejected(manifest, field, value):
    path, payload = manifest
    payload[field] = value
    path.write_text(json.dumps(payload))
    with pytest.raises(ValueError):
        Workspace.load(path)


def test_path_escape_and_symlink_rejected(tmp_path):
    with pytest.raises(ValueError):
        scoped_path(tmp_path, "../external")
    (tmp_path / "outside").symlink_to(tmp_path.parent, target_is_directory=True)
    with pytest.raises(ValueError):
        scoped_path(tmp_path, "outside/file")


def test_artifacts_idempotent_and_verified(tmp_path):
    store = ArtifactStore(tmp_path)
    digest = store.put({"a": 1, "b": 2})
    assert store.put({"b": 2, "a": 1}) == digest
    assert store.get(digest) == {"a": 1, "b": 2}
    store.path(digest).write_text("corrupt")
    with pytest.raises(ValueError, match="hash mismatch"):
        store.get(digest)
    with pytest.raises(ValueError, match="corrupt"):
        store.put({"a": 1, "b": 2})
    assert not list(tmp_path.rglob(".pending-*"))


def test_artifacts_reject_nonfinite_and_path_injection(tmp_path):
    store = ArtifactStore(tmp_path)
    with pytest.raises(ValueError):
        store.put({"metric": float("nan")})
    with pytest.raises(ValueError):
        store.get("../secret")


@pytest.mark.parametrize("raw", [b'{"x":NaN}', b'{ "x": 1 }', b'{"x":1,"x":2}'])
def test_noncanonical_artifacts_fail_even_with_matching_digest(tmp_path, raw):
    store = ArtifactStore(tmp_path)
    digest = hashlib.sha256(raw).hexdigest()
    target = store.path(digest)
    target.parent.mkdir(parents=True)
    target.write_bytes(raw)
    with pytest.raises(ValueError):
        store.get(digest)


def test_manifest_mapping_ingests_unfamiliar_corpus(manifest):
    path, _ = manifest
    accepted, rejected = normalize(Workspace.load(path))
    assert len(accepted) == 1
    assert accepted[0]["text"] == "synthetic fixture"
    assert rejected == []


def test_duplicate_and_invalid_rows_never_enter_accepted(manifest):
    path, payload = manifest
    rows = [
        {"key": "a", "body": "fake", "labels": []},
        {"key": "a", "body": "fake", "labels": []},
        {"key": "b", "body": "fake", "labels": [{"start": 0, "end": 9, "label": "EMAIL"}]},
        {"key": "c", "body": "fake", "labels": [{"start": 0, "end": 1, "label": "UNKNOWN"}]},
        {"key": "d", "body": "fake"},
    ]
    data = ("\n".join(json.dumps(row) for row in rows) + "\nnot-json\n").encode()
    (path.parent / "input.jsonl").write_bytes(data)
    payload["sources"][0]["sha256"] = hashlib.sha256(data).hexdigest()
    path.write_text(json.dumps(payload))
    accepted, rejected = normalize(Workspace.load(path))
    assert accepted == []
    assert len(rejected) == 6
    assert all(set(row) == {"source_id", "source_sha256", "row", "reason"} for row in rejected)


def test_ingestion_publishes_stable_scoped_artifacts(manifest):
    from pii_workload.__main__ import ingest, main

    path, _ = manifest
    first = ingest(path)
    assert first == ingest(path)
    assert first["quality_gate"] == "PASS"
    assert first["release_approval"] == "NOT_VERIFIED"
    store = ArtifactStore(path.parent / ".pii/artifacts")
    dataset = store.get(first["dataset_release"])
    documents = store.get(dataset["documents_sha256"])
    assert documents["workspace_id"] == "second-corpus"
    assert len(documents["documents"]) == 1
    assert main(["validate", "--workspace", str(path)]) == 0
    assert main(["ingest", "--workspace", str(path)]) == 0


def test_empty_corpus_holds_not_passes(manifest):
    from pii_workload.__main__ import ingest, main

    path, payload = manifest
    (path.parent / "input.jsonl").write_bytes(b"")
    payload["sources"][0]["sha256"] = hashlib.sha256(b"").hexdigest()
    path.write_text(json.dumps(payload))
    assert ingest(path)["quality_gate"] == "HOLD"
    assert main(["ingest", "--workspace", str(path)]) == 2
