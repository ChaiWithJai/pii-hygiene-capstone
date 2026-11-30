"""Legacy warehouse adapter for the shared deterministic dbt test gate."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from common.db import connect
from pii_workload.runtime.dbt_gate import classify_tests
from pii_workload.workspace.manifest import identifier


def record(run_id, batch_id, started, result):
    with connect() as conn, conn.cursor() as cursor:
        cursor.execute(
            """INSERT INTO governance.dbt_run_metadata
            (run_id,batch_id,dbt_run_started_at,dbt_run_finished_at,test_status,
             tests_passed,tests_failed,failure_detail)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s)
            ON CONFLICT (run_id) DO UPDATE SET
              test_status=EXCLUDED.test_status, dbt_run_finished_at=EXCLUDED.dbt_run_finished_at,
              tests_passed=EXCLUDED.tests_passed, tests_failed=EXCLUDED.tests_failed,
              failure_detail=EXCLUDED.failure_detail
            WHERE governance.dbt_run_metadata.batch_id=EXCLUDED.batch_id""",
            (run_id, batch_id, started, datetime.now(UTC), result["status"],
             result.get("tests_passed", 0), result.get("tests_failed", 0), json.dumps(result)),
        )
        if cursor.rowcount != 1:
            raise ValueError("run id belongs to another batch")
        conn.commit()


def run_gate(run_id: str, batch_id: str, command: list[str], target: Path) -> dict:
    identifier(batch_id)
    # Airflow run IDs contain punctuation; use an opaque attempt directory instead.
    attempt_target = target.resolve() / uuid4().hex
    started = datetime.now(UTC)
    record(run_id, batch_id, started, {"status": "RUNNING"})
    try:
        result = subprocess.run([*command, "--target-path", str(attempt_target),
                                 "--log-path", str(attempt_target / "logs")], check=False,
                                env={**os.environ, "PII_BATCH_ID": batch_id})
        finding = classify_tests(result.returncode, attempt_target / "run_results.json", started.timestamp())
        finding["artifact_path"] = str(attempt_target / "run_results.json")
    except Exception as exc:
        record(run_id, batch_id, started, {"status": "FAIL", "reason": type(exc).__name__})
        raise
    record(run_id, batch_id, started, finding)
    if finding["status"] != "PASS":
        raise RuntimeError(f"dbt gate failed: {finding['reason']}")
    return finding


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--batch-id", required=True)
    parser.add_argument("--target-path", required=True, type=Path)
    parser.add_argument("command", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    command = args.command[1:] if args.command[:1] == ["--"] else args.command
    if not command:
        parser.error("dbt command is required")
    print(json.dumps(run_gate(args.run_id, args.batch_id, command, args.target_path)))


if __name__ == "__main__":
    main()
