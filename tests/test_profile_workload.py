import json
import sys

import pytest

from scripts.profile_workload import measure


def test_exit_and_measurement_scope_survive(tmp_path, monkeypatch):
    monkeypatch.setattr("scripts.profile_workload.git_identity", lambda root: {"code_sha": "test"})
    output = tmp_path / "attempt.jsonl"
    assert measure([sys.executable, "-c", "raise SystemExit(7)"], output, "before", tmp_path) == 7
    start, finish = [json.loads(line) for line in output.read_text().splitlines()]
    assert start["status"] == "RUNNING"
    assert finish["status"] == "FAIL"
    assert finish["exit_code"] == 7
    assert finish["elapsed_seconds"] > 0
    assert finish["peak_rss_kib"] > 0
    assert finish["external_services"] == "NOT_VERIFIED"
    with pytest.raises(FileExistsError):
        measure([sys.executable, "-c", "pass"], output, "retry", tmp_path)


def test_empty_command_rejected(tmp_path):
    with pytest.raises(ValueError):
        measure([], tmp_path / "empty.jsonl", "before", tmp_path)


def test_spawn_failure_is_persisted(tmp_path, monkeypatch):
    monkeypatch.setattr("scripts.profile_workload.git_identity", lambda root: {})
    output = tmp_path / "missing.jsonl"
    assert measure([str(tmp_path / "absent")], output, "before", tmp_path) == 127
    final = json.loads(output.read_text().splitlines()[-1])
    assert final["status"] == "ERROR"
    assert final["error_type"] == "FileNotFoundError"
