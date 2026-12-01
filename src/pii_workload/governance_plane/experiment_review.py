"""Turn a completed exploratory comparison into traceable local review tasks."""

from pii_workload.governance_plane.evidence_graph import inspect_artifact
from pii_workload.workspace.manifest import content_hash


def execution_review(workspace, store, execution_ref):
    execution = store.get(execution_ref)
    expected = {"kind": "experiment_execution", "schema_version": 1,
                "workspace_id": workspace.workspace_id,
                "workspace_manifest_sha256": workspace.manifest_sha256, "status": "COMPLETED"}
    if not isinstance(execution, dict) or any(execution.get(k) != v for k, v in expected.items()):
        raise ValueError("completed workspace execution required")
    frontier_ref = execution["privacy_utility_frontier_sha256"]
    report = inspect_artifact(workspace, store, frontier_ref)
    simulations = [result["simulation_sha256"] for result in execution["results"]]
    if not simulations or len(set(simulations)) != len(simulations) or set(simulations) != {r["simulation_sha256"] for r in report["rows"]}:
        raise ValueError("execution and frontier membership mismatch")
    for result in execution["results"]:
        if store.get(result["simulation_sha256"])["detector_evaluation_sha256"] != result["evaluation_sha256"]:
            raise ValueError("execution evaluation binding mismatch")
    tasks = []
    for row in report["rows"]:
        if row["scored_partition"] != "validation":
            raise ValueError("exploratory review requires validation evidence")
        reasons = ["ANNOTATION_COMPLETENESS_UNVERIFIED", "DOWNSTREAM_TRAINING_UTILITY_UNVERIFIED"]
        for metric, threshold, reason in (
            ("residual_annotated_character_rate", "max_leakage_rate", "PRIVACY_THRESHOLD_EXCEEDED"),
            ("unannotated_masking_rate", "max_utility_loss", "UTILITY_PROXY_THRESHOLD_EXCEEDED"),
        ):
            if row[metric] is None:
                reasons.append(f"{reason}_MEASUREMENT_UNAVAILABLE")
            elif row[metric] > workspace.risk[threshold]:
                reasons.append(reason)
        for reason in reasons:
            identity = {"workspace_manifest_sha256": workspace.manifest_sha256,
                        "simulation_sha256": row["simulation_sha256"], "reason": reason}
            tasks.append({"task_id": content_hash(identity), **identity,
                          "action": "OPEN_EXPERIMENT_REVIEW_TASK", "status": "OPEN",
                          "detector": row["detector"], "policy": row["policy"],
                          "execution_sha256": execution_ref})
    return {"schema_version": 1, "kind": "experiment_review",
            "workspace_id": workspace.workspace_id,
            "workspace_manifest_sha256": workspace.manifest_sha256,
            "execution_sha256": execution_ref, "frontier_sha256": frontier_ref,
            "review_tasks": tasks, "release_approval": "NOT_VERIFIED",
            "scope": "Exploratory validation comparison and local OPEN tasks; not release certification"}
