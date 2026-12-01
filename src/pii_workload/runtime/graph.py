"""Canonical workload order, shared by schedulers and local execution."""

STAGES = (
    "prepare", "ingest", "generate_documents", "ocr", "load", "dbt_run", "dbt_test",
    "ml_evaluation", "preliminary_review", "triage", "summary", "final_review",
)
DEPENDENCIES = {stage: (() if index == 0 else (STAGES[index - 1],))
                for index, stage in enumerate(STAGES)}


def validate_stage(stage: str) -> None:
    if stage not in DEPENDENCIES:
        raise ValueError(f"unknown workload stage: {stage}")
