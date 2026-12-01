import json

import pytest

from pii_workload.data_plane.artifacts import ArtifactStore
from pii_workload.workspace.demo import run_demo


def test_offline_demo_reaches_first_value(tmp_path, monkeypatch):
    import socket
    monkeypatch.setattr(socket, "create_connection", lambda *a, **k: pytest.fail("demo must be offline"))
    directory = tmp_path / "demo"
    result = run_demo(directory)
    assert result["validated_documents"] == 100
    assert result["quarantined_records"] == 1
    assert result["release_approval"] == "NOT_VERIFIED"
    assert result["open_review_tasks"] >= 8
    assert (directory / "review.html").is_file()
    assert json.loads((directory / "run.json").read_text()) == result
    store = ArtifactStore(directory / ".pii/artifacts")
    execution = store.get(result["execution_sha256"])
    assert len(execution["results"]) == 4
    split_ids = set()
    for experiment in execution["results"]:
        evaluation = store.get(experiment["evaluation_sha256"])
        assert evaluation["scored_partition"] == "validation"
        split_ids.add(evaluation["split_manifest_sha256"])
    assert split_ids == {result["split_sha256"]}
    page = (directory / "review.html").read_text()
    assert "utility proxy" in page and "OPEN" in page
    assert "95% bootstrap CI" in page and "TP/FP/FN" in page
    assert "Missing-field counts" in page and "NOT_PERFORMED" in page
    assert result["elapsed_seconds_to_report"] > 0
    assert "person0@example.com" not in page


def test_demo_refuses_existing_directory(tmp_path):
    sentinel = tmp_path / "keep.txt"
    sentinel.write_text("user work")
    with pytest.raises(FileExistsError):
        run_demo(tmp_path)
    assert sentinel.read_text() == "user work"
    assert not (tmp_path / "workspace.json").exists()
