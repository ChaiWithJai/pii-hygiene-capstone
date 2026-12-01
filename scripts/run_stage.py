"""PostgreSQL adapter for durable shared workload-stage execution."""

import argparse
import json
from pathlib import Path

from common.db import connect
from pii_workload.runtime.stages import execute_stage
from scripts.profile_workload import git_identity


def persist_stage(record):
    with connect() as conn, conn.cursor() as cursor:
        cursor.execute(
            """INSERT INTO governance.pipeline_runs
            (run_id,batch_id,stage,status,started_at,finished_at,detail)
            VALUES (%s,%s,%s,%s,%s,%s,%s)
            ON CONFLICT (run_id) DO UPDATE SET status=EXCLUDED.status,
            finished_at=EXCLUDED.finished_at, detail=EXCLUDED.detail
            WHERE governance.pipeline_runs.batch_id=EXCLUDED.batch_id
            AND governance.pipeline_runs.stage=EXCLUDED.stage""",
            (record["attempt_id"], record["batch_id"], record["stage"], record["status"],
             record["started_at"], record.get("finished_at"), json.dumps(record)),
        )
        if cursor.rowcount != 1:
            raise ValueError("stage attempt scope conflict")
        conn.commit()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("run-id", "batch-id", "eval-run-id", "stage"):
        parser.add_argument(f"--{name}", required=True)
    parser.add_argument("--evidence-root", type=Path, required=True)
    parser.add_argument("command", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    command = args.command[1:] if args.command[:1] == ["--"] else args.command
    root = Path.cwd()
    record = execute_stage(root=args.evidence_root, run_id=args.run_id, batch_id=args.batch_id,
                           eval_run_id=args.eval_run_id, stage=args.stage, command=command,
                           cwd=root, build=git_identity(root), persist=persist_stage)
    print(json.dumps(record, sort_keys=True))
    return max(0, record["exit_code"]) if record["exit_code"] >= 0 else 128 - record["exit_code"]


if __name__ == "__main__":
    raise SystemExit(main())
