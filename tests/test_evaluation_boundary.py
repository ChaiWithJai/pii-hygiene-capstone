"""Keep warehouse orchestration outside the installable detector/scoring core."""

import ast
from pathlib import Path

from examples.post_training_privacy_filter import warehouse_evaluation
from ml import evaluate_pii_detectors
from pii_workload.data_plane import evaluation


def test_core_has_no_capstone_runtime_imports_or_relation_constants():
    source = Path(evaluation.__file__).read_text()
    tree = ast.parse(source)
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            assert (node.module or "").split(".")[0] not in {"common", "examples", "ml", "agent"}
        elif isinstance(node, ast.Import):
            assert all(alias.name.split(".")[0] not in {"common", "examples", "ml", "agent"}
                       for alias in node.names)
    assert not hasattr(evaluation, "MART_DOCUMENTS")
    assert not hasattr(evaluation, "_run_evaluation")


def test_legacy_entrypoint_shares_core_types_and_warehouse_globals():
    assert evaluate_pii_detectors is warehouse_evaluation
    for name in ("Span", "EvaluatedDoc", "MatchCounts", "EvaluationError", "detect_regex", "bootstrap_f1_ci"):
        assert getattr(evaluate_pii_detectors, name) is getattr(evaluation, name)
    assert warehouse_evaluation._load_structured_documents.__globals__ is vars(warehouse_evaluation)
    args = warehouse_evaluation.build_parser().parse_args(["--batch-id", "batch", "--eval-run-id", "run"])
    assert args.batch_id == "batch" and args.eval_run_id == "run"
