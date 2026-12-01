import json
from types import SimpleNamespace

import pytest

from pii_workload.runtime.dbt_gate import classify_tests
from scripts.dbt_gate import run_gate


@pytest.mark.parametrize("statuses,exit_code,expected", [
    (["pass"], 0, "PASS"), (["warn"], 0, "FAIL"), (["error"], 0, "FAIL"),
    (["pass"], 1, "FAIL"), ([], 0, "FAIL"), (["skipped"], 0, "FAIL"),
])
def test_status_requires_measured_test_results(tmp_path, statuses, exit_code, expected):
    path = tmp_path / "results.json"
    path.write_text(json.dumps({"metadata": {"invocation_id": "id"}, "results": [
        {"unique_id": f"test.project.{i}", "status": status} for i, status in enumerate(statuses)
    ]}))
    assert classify_tests(exit_code, path, 0)["status"] == expected
    assert classify_tests(exit_code, path, path.stat().st_mtime + 1)["status"] == "FAIL"


def test_missing_artifact_is_not_pass(tmp_path):
    assert classify_tests(0, tmp_path / "absent", 0)["status"] == "FAIL"


def test_adapter_records_running_then_failure(tmp_path, monkeypatch):
    records = []
    monkeypatch.setattr("scripts.dbt_gate.record", lambda *args: records.append(args[-1]))
    monkeypatch.setattr("scripts.dbt_gate.subprocess.run", lambda *args, **kwargs: SimpleNamespace(returncode=0))
    with pytest.raises(RuntimeError):
        run_gate("run", "batch", ["dbt", "test"], tmp_path)
    assert [r["status"] for r in records] == ["RUNNING", "FAIL"]


def test_duplicate_unique_id_rejected(tmp_path):
    # Bonsai draft, reviewed: dbt's status is 'pass', not 'passed'.
    artifact = tmp_path / "artifact.json"
    artifact.write_text(json.dumps({
        "metadata": {"invocation_id": "inv-1"},
        "results": [{"unique_id": "test.foo", "status": "pass"},
                    {"unique_id": "test.foo", "status": "pass"}],
    }))
    result = classify_tests(0, artifact, 0.0)
    assert result["status"] == "FAIL"
    assert result["reason"] == "malformed_test_artifact"


def test_non_test_id_rejected(tmp_path):
    artifact = tmp_path / "artifact.json"
    artifact.write_text(json.dumps({
        "metadata": {"invocation_id": "inv-1"},
        "results": [{"unique_id": "model.foo", "status": "pass"}],
    }))
    result = classify_tests(0, artifact, 0.0)
    assert result["status"] == "FAIL"
    assert result["reason"] == "malformed_test_artifact"
