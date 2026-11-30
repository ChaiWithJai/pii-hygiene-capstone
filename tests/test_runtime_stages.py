import json
import sys

import pytest

from pii_workload.runtime.stages import execute_stage


def run(tmp_path, stage="prepare", code="pass", **overrides):
    args = {"root": tmp_path / "events", "run_id": "run1", "batch_id": "batch1",
            "eval_run_id": "eval1", "stage": stage, "cwd": tmp_path,
            "build": {"code_sha": "a"}, "command": [sys.executable, "-c", code]}
    return execute_stage(**{**args, **overrides})


def test_real_process_metrics_and_dependencies(tmp_path):
    with pytest.raises(ValueError, match="predecessor"):
        run(tmp_path, "ingest")
    result = run(tmp_path)
    assert result["status"] == "SUCCEEDED"
    assert result["peak_rss_kib"] > 0
    assert run(tmp_path, "ingest")["status"] == "SUCCEEDED"
    with pytest.raises(ValueError, match="downstream"):
        run(tmp_path)


def test_failure_retry_is_distinct_and_scope_is_fixed(tmp_path):
    failed = run(tmp_path, code="raise SystemExit(8)")
    assert failed["status"] == "FAILED"
    with pytest.raises(ValueError, match="predecessor"):
        run(tmp_path, "ingest")
    retry = run(tmp_path)
    assert retry["attempt_id"] != failed["attempt_id"]
    with pytest.raises(ValueError, match="scope"):
        run(tmp_path, "ingest", eval_run_id="another")
    with pytest.raises(ValueError, match="scope"):
        run(tmp_path, "ingest", build={"code_sha": "b"})


def test_persistence_failure_keeps_durable_local_evidence(tmp_path):
    def unavailable(record):
        raise ConnectionError("warehouse unavailable")

    with pytest.raises(ConnectionError):
        run(tmp_path, persist=unavailable)
    events = [json.loads(line) for line in (tmp_path / "events/run1/events.jsonl").read_text().splitlines()]
    assert events[-1]["status"] == "PERSISTENCE_FAILED"
    with pytest.raises(ValueError, match="predecessor"):
        run(tmp_path, "ingest")


def test_terminal_persistence_failure_cannot_authorize_next_stage(tmp_path):
    def fail_terminal(record):
        if record["status"] == "SUCCEEDED":
            raise ConnectionError("warehouse unavailable")

    with pytest.raises(ConnectionError):
        run(tmp_path, persist=fail_terminal)
    with pytest.raises(ValueError, match="predecessor"):
        run(tmp_path, "ingest")
