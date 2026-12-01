"""Explicit local operator execution; never dataset-release authorization."""

from time import perf_counter

from pii_workload.agent_plane.plans import prepare_plan
from pii_workload.data_plane.experiments import evaluate_workspace
from pii_workload.data_plane.policies import privacy_utility_frontier, simulate_policy


def execute_plan(workspace, store, plan_ref, *, approved_plan):
    if approved_plan != plan_ref:
        raise ValueError("operator must confirm the exact plan hash")
    plan = store.get(plan_ref)
    if not isinstance(plan, dict) or plan.get("kind") != "experiment_plan":
        raise ValueError("experiment plan required")
    proposal = {"rationale": plan["rationale"], "experiments": [
        {"detector": e["detector"]["id"], "policy": e["policy"]["id"], "bootstrap": e["bootstrap"]}
        for e in plan["experiments"]]}
    verified = prepare_plan(workspace, store, plan["corpus_profile_sha256"], plan["dataset_release"],
                            plan["split_manifest_sha256"], proposal)
    if verified != plan_ref:
        raise ValueError("plan differs from revalidated inputs, implementations or budget")
    results, timings, evaluations = [], [], {}
    started = perf_counter()
    frontier, failure = None, None
    try:
        for index, experiment in enumerate(plan["experiments"]):
            tick = perf_counter()
            key = (experiment["detector"]["id"], experiment["bootstrap"])
            reused = key in evaluations
            if not reused:
                evaluations[key] = evaluate_workspace(
                    workspace, store, plan["dataset_release"], plan["split_manifest_sha256"], key[0],
                    f"plan_{plan_ref[:32]}_{index}", bootstrap=key[1], partition="validation")
            evaluation = evaluations[key]
            simulation = simulate_policy(workspace, store, evaluation, experiment["policy"]["id"])
            results.append({"experiment_index": index, "evaluation_sha256": evaluation,
                            "simulation_sha256": simulation})
            timings.append({"experiment_index": index, "elapsed_seconds": perf_counter() - tick,
                            "evaluation_reused_within_attempt": reused})
        frontier = privacy_utility_frontier(store, [r["simulation_sha256"] for r in results])
    except Exception as error:
        # Preserve completed immutable artifacts without recording exception text that could contain corpus values.
        failure = type(error).__name__
    return store.put({"schema_version": 1, "kind": "experiment_execution",
                      "workspace_id": workspace.workspace_id,
                      "workspace_manifest_sha256": workspace.manifest_sha256,
                      "plan_sha256": plan_ref, "operator_confirmed_plan_sha256": approved_plan,
                      "operator_identity": "NOT_VERIFIED", "results": results,
                      "privacy_utility_frontier_sha256": frontier,
                      "status": "FAILED" if failure else "COMPLETED", "failure_type": failure,
                      "timings": timings, "elapsed_seconds": perf_counter() - started,
                      "telemetry_scope": "local execution after plan revalidation; not build or human review",
                      "release_approval": "NOT_VERIFIED"})
