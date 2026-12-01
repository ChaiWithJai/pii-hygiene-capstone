"""Warehouse/dogfood adapter for the canonical, measured workload graph."""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from common.config import get_settings, project_root
from pii_workload.runtime.graph import STAGES
from pii_workload.runtime.stages import execute_stage
from pii_workload.workspace.manifest import content_hash
from scripts.profile_workload import git_identity
from scripts.run_stage import persist_stage


def stage_commands(args) -> dict[str, list[str]]:
    python = sys.executable
    module = lambda name: [python, "-m", name]  # noqa: E731
    batch = ["--batch-id", args.batch_id]
    project = str(project_root() / "dbt_pii_hygiene")
    dbt = [args.dbt]
    if (Path(args.dbt).resolve().parent.parent / "pyvenv.cfg").is_file():
        dbt = [str(Path(args.dbt).resolve().with_name("python")), "-I", str(Path(args.dbt).resolve())]
    dbt_flags = ["--project-dir", project, "--profiles-dir", project,
                 "--target", args.dbt_target, "--log-path", str(args.evidence_root / args.run_id / "dbt-logs")]
    review = module("agent.contract_review") + batch + ["--eval-run-id", args.eval_run_id]
    if args.deterministic_only:
        review += ["--deterministic-only"]
    return {
        "prepare": module("scripts.pipeline_preflight"),
        "ingest": module("ingestion.build_batches") + batch + ["--limit-per-source", str(args.limit)],
        "generate_documents": module("ingestion.generate_unstructured_docs") + batch + ["--count", str(args.doc_count)],
        "ocr": module("ingestion.ocr_extract_worker") + batch,
        "load": module("ingestion.load_raw") + batch,
        "dbt_run": module("scripts.dbt_models") + [*dbt, "--dbt-flags", *dbt_flags],
        "dbt_test": module("scripts.dbt_gate") + ["--run-id", args.run_id, *batch,
                     "--target-path", str(args.evidence_root / args.run_id / "dbt-test"),
                     "--", *dbt, "test", *dbt_flags],
        "ml_evaluation": module("ml.evaluate_pii_detectors") + [*batch, "--eval-run-id", args.eval_run_id,
                           "--max-docs", str(args.eval_max_docs)],
        "preliminary_review": [*review, "--phase", "preliminary"],
        "triage": module("agent.triage_agent") + ["--max-actions", str(args.max_actions)],
        "summary": module("scripts.pipeline_summary") + batch,
        "final_review": [*review, "--phase", "final"],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--batch-id", required=True)
    parser.add_argument("--eval-run-id", required=True)
    parser.add_argument("--stage", choices=(*STAGES, "all"), default="all")
    parser.add_argument("--dbt", default=os.getenv("DBT_BINARY", ".venv/bin/dbt"))
    parser.add_argument("--dbt-target", default=os.getenv("DBT_TARGET", "postgres"))
    parser.add_argument("--evidence-root", type=Path)
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--doc-count", type=int, default=1000)
    parser.add_argument("--eval-max-docs", type=int, default=4000)
    parser.add_argument("--max-actions", type=int, default=40)
    parser.add_argument("--deterministic-only", action="store_true")
    args = parser.parse_args()
    if args.limit < 0 or min(args.doc_count, args.eval_max_docs, args.max_actions) < 1:
        parser.error("invalid workload bounds")
    os.environ["PII_BATCH_ID"] = args.batch_id
    args.evidence_root = (args.evidence_root or get_settings().data_dir / "evidence" / "workload_runs").resolve()
    # All stages use the same environment contract, including the src package.
    root = project_root()
    os.environ["PYTHONPATH"] = os.pathsep.join([str(root), str(root / "src"), os.getenv("PYTHONPATH", "")])
    commands = stage_commands(args)
    settings = get_settings()
    plan_hash = content_hash({"commands": commands, "data_dir": str(settings.data_dir.resolve()),
                              "warehouse": [settings.db_host, settings.db_port, settings.db_name]})
    for stage in STAGES if args.stage == "all" else (args.stage,):
        build = {**git_identity(root), "plan_sha256": plan_hash}
        record = execute_stage(root=args.evidence_root, run_id=args.run_id, batch_id=args.batch_id,
                               eval_run_id=args.eval_run_id, stage=stage, command=commands[stage],
                               cwd=root, build=build, persist=persist_stage)
        if record["exit_code"] != 0:
            return record["exit_code"] if record["exit_code"] > 0 else 128 - record["exit_code"]
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
