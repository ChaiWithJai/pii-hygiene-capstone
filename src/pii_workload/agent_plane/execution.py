"""Explicit local operator execution; never dataset-release authorization."""

from time import perf_counter, process_time

from pii_workload.agent_plane.plans import prepare_plan
from pii_workload.data_plane.experiments import evaluate_workspace
from pii_workload.data_plane.policies import privacy_utility_frontier, simulate_policy


def execute_plan(workspace, store, plan_ref, *, approved_plan):
    if approved_plan != plan_ref:
        raise ValueError("operator must confirm the exact plan hash")
    attempt_started, cpu_started = perf_counter(), process_time()
    stages = []

    def measured(stage, operation, *args, **kwargs):
        tick, cpu = perf_counter(), process_time()
        status = "FAILED"
        try:
            value = operation(*args, **kwargs)
            status = "COMPLETED"
            return value
        finally:
            stages.append({"stage": stage, "status": status,
                           "elapsed_seconds": perf_counter() - tick,
                           "cpu_seconds": process_time() - cpu})
    plan = store.get(plan_ref)
    if not isinstance(plan, dict) or plan.get("kind") != "experiment_plan":
        raise ValueError("experiment plan required")

    def revalidate():
        proposal = {"rationale": plan["rationale"], "experiments": [
            {"detector": e["detector"]["id"], "policy": e["policy"]["id"], "bootstrap": e["bootstrap"]}
            for e in plan["experiments"]]}
        verified = prepare_plan(workspace, store, plan["corpus_profile_sha256"],
                                plan["dataset_release"], plan["split_manifest_sha256"], proposal)
        if verified != plan_ref:
            raise ValueError("plan differs from revalidated inputs, implementations or budget")

    results, timings, evaluations = [], [], {}
    started = None
    frontier, failure = None, None
    try:
        measured("plan_revalidation", revalidate)
        started = perf_counter()
        for index, experiment in enumerate(plan["experiments"]):
            tick = perf_counter()
            key = (experiment["detector"]["id"], experiment["bootstrap"])
            reused = key in evaluations
            if not reused:
                evaluations[key] = measured(f"experiment_{index}_evaluation", evaluate_workspace,
                    workspace, store, plan["dataset_release"], plan["split_manifest_sha256"], key[0],
                    f"plan_{plan_ref[:32]}_{index}", bootstrap=key[1], partition="validation")
            evaluation = evaluations[key]
            simulation = measured(f"experiment_{index}_simulation", simulate_policy,
                                  workspace, store, evaluation, experiment["policy"]["id"])
            results.append({"experiment_index": index, "evaluation_sha256": evaluation,
                            "simulation_sha256": simulation})
            timings.append({"experiment_index": index, "elapsed_seconds": perf_counter() - tick,
                            "evaluation_reused_within_attempt": reused})
        frontier = measured("frontier", privacy_utility_frontier, store, [r["simulation_sha256"] for r in results])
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
                      "timings": timings, "elapsed_seconds": perf_counter() - started if started is not None else 0.0,
                      "telemetry_scope": "local execution after plan revalidation; not build or human review",
                      "attempt_profile": {
                          "stages": stages, "elapsed_seconds": perf_counter() - attempt_started,
                          "cpu_seconds": process_time() - cpu_started, "peak_ram_bytes": None,
                          "scope": "current process from confirmed-plan loading through execution; "
                                   "excludes receipt publication, build, remote services, GPU and human review",
                          "revalidation_failure_receipt": "RECORDED",
                          "limits": "Workspace loading, missing/corrupt plan artifacts and mismatched confirmation "
                                    "fail before this receipt; storage failures may prevent publication."},
                      "release_approval": "NOT_VERIFIED"})
