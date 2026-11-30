"""Airflow adapter for the same measured workload plan used by host and CI.

Only local PostgreSQL execution is verified. Scheduler portability is a target,
not runtime evidence. Contract verdicts are advisory; execution failures are not.
"""

from __future__ import annotations

import hashlib
import os
import subprocess
import sys
from datetime import UTC, datetime, timedelta

from airflow import DAG
from airflow.models.param import Param
from airflow.operators.python import PythonOperator
from pii_workload.runtime.graph import STAGES


def execute(stage: str, **context):
    params = context["params"]
    run_id = "airflow_" + hashlib.sha256(context["run_id"].encode()).hexdigest()[:24]
    command = [sys.executable, "-m", "scripts.pipeline", "--stage", stage,
               "--run-id", run_id, "--eval-run-id", "eval_" + run_id,
               "--batch-id", params["batch_id"], "--limit", str(params["limit_per_source"]),
               "--doc-count", str(params["doc_count"]), "--eval-max-docs", str(params["eval_max_docs"]),
               "--max-actions", str(params["max_agent_actions"])]
    if params["deterministic_only"]:
        command.append("--deterministic-only")
    subprocess.run(command, cwd=os.getenv("PII_PROJECT_DIR", "/opt/pii"), check=True)


with DAG(
    dag_id="pii_hygiene_pipeline",
    description="Measured dataset workload with two advisory contract checkpoints",
    start_date=datetime(2024, 1, 1, tzinfo=UTC), schedule=None, catchup=False,
    max_active_runs=1, default_args={"owner": "capstone", "retries": 0},
    params={
        "batch_id": Param("local_dev_001", type="string", pattern=r"^[A-Za-z0-9_-]{1,80}$"),
        "limit_per_source": Param(0, type="integer", minimum=0),
        "doc_count": Param(1000, type="integer", minimum=1),
        "eval_max_docs": Param(4000, type="integer", minimum=1),
        "max_agent_actions": Param(40, type="integer", minimum=1),
        "deterministic_only": Param(False, type="boolean"),
    },
) as dag:
    tasks = [PythonOperator(task_id=stage, python_callable=execute, op_kwargs={"stage": stage},
                            execution_timeout=timedelta(hours=2)) for stage in STAGES]
    for parent, child in zip(tasks, tasks[1:], strict=False):
        parent >> child
