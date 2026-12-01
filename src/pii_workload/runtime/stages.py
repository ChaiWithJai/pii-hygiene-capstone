"""Durable process-level stage observations; exit zero is not a JTBD verdict."""

from __future__ import annotations

import fcntl
import json
import os
import subprocess
import time
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from pii_workload.runtime.graph import DEPENDENCIES, validate_stage
from pii_workload.workspace.manifest import identifier


def _append(stream, record: dict) -> None:
    stream.write(json.dumps(record, sort_keys=True) + "\n")
    stream.flush()
    os.fsync(stream.fileno())


def execute_stage(*, root: Path, run_id: str, batch_id: str, eval_run_id: str,
                  stage: str, command: list[str], cwd: Path, build: dict,
                  persist=None) -> dict:
    """Serialize one run, check predecessors, append start and terminal events.

    A crashed attempt remains RUNNING rather than becoming an inferred success.
    Durable local events survive a database outage, which still fails the call.
    Retries get distinct attempt IDs. This function never silently resumes work.
    """
    for value in (run_id, batch_id, eval_run_id):
        identifier(value)
    validate_stage(stage)
    if not command:
        raise ValueError("stage command required")
    directory = root / run_id
    directory.mkdir(parents=True, exist_ok=True)
    with (directory / ".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        journal = directory / "events.jsonl"
        prior = [json.loads(line) for line in journal.read_text().splitlines()] if journal.exists() else []
        latest = {}
        for event in prior:
            if (event["batch_id"], event["eval_run_id"], event["build"]) != (batch_id, eval_run_id, build):
                raise ValueError("run scope or code identity changed; start a new run")
            latest[event["stage"]] = event
        for dependency in DEPENDENCIES[stage]:
            if latest.get(dependency, {}).get("status") != "SUCCEEDED":
                raise ValueError(f"predecessor has not succeeded: {dependency}")
        # Re-executing a predecessor invalidates the entire suffix. Require a new
        # run rather than leaving old downstream successes attached to new inputs.
        if any(stage in DEPENDENCIES[completed] for completed in latest):
            raise ValueError("downstream stages already observed; start a new run")
        record = {"schema_version": 1, "run_id": run_id, "attempt_id": uuid4().hex,
                  "batch_id": batch_id, "eval_run_id": eval_run_id, "stage": stage,
                  "build": build, "started_at": datetime.now(UTC).isoformat(),
                  "status": "RUNNING", "measurement_scope": "waited child process and descendants",
                  "warehouse_resources": "NOT_VERIFIED", "gpu_resources": "NOT_VERIFIED"}
        with journal.open("a", encoding="utf-8") as stream:
            _append(stream, record)
            if persist:
                try:
                    persist(record)
                except Exception:
                    record = {**record, "status": "PERSISTENCE_FAILED"}
                    _append(stream, record)
                    raise
            started = time.monotonic()
            try:
                process = subprocess.Popen(command, cwd=cwd)
                _, status, usage = os.wait4(process.pid, 0)
                process.returncode = os.waitstatus_to_exitcode(status)
                record.update(exit_code=process.returncode,
                              status="SUCCEEDED" if process.returncode == 0 else "FAILED",
                              cpu_user_seconds=usage.ru_utime, cpu_system_seconds=usage.ru_stime,
                              peak_rss_kib=usage.ru_maxrss)
            except OSError as exc:
                record.update(status="FAILED", exit_code=127, error_type=type(exc).__name__)
            record.update(finished_at=datetime.now(UTC).isoformat(), elapsed_seconds=time.monotonic() - started)
            _append(stream, record)
            if persist:
                try:
                    persist(record)
                except Exception:
                    record = {**record, "observed_process_status": record["status"],
                              "status": "PERSISTENCE_FAILED"}
                    _append(stream, record)
                    raise
        return record
