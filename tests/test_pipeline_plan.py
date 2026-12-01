from types import SimpleNamespace

from pii_workload.runtime.graph import DEPENDENCIES, STAGES
from scripts.pipeline import stage_commands


def test_shared_plan_keeps_checkpoints_and_scope(tmp_path):
    args = SimpleNamespace(batch_id="batch", run_id="run", eval_run_id="eval",
                           evidence_root=tmp_path, dbt="dbt", dbt_target="postgres",
                           deterministic_only=True, limit=20, doc_count=5,
                           eval_max_docs=100, max_actions=2)
    commands = stage_commands(args)
    assert tuple(commands) == STAGES
    assert DEPENDENCIES["preliminary_review"] == ("ml_evaluation",)
    assert DEPENDENCIES["triage"] == ("preliminary_review",)
    assert DEPENDENCIES["final_review"] == ("summary",)
    for stage in ("preliminary_review", "final_review"):
        command = commands[stage]
        assert command[command.index("--batch-id") + 1] == "batch"
        assert command[command.index("--eval-run-id") + 1] == "eval"
        assert "--deterministic-only" in command
    assert "scripts.dbt_gate" in commands["dbt_test"]
    assert "scripts.dbt_models" in commands["dbt_run"]
    assert commands["triage"][-1] == "2"
    command = commands["ml_evaluation"]
    assert command[command.index("--batch-id") + 1] == "batch"
