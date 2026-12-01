"""Assemble measured experiment artifacts into an advisory release candidate."""

from dataclasses import asdict

from pii_workload.governance_plane.evidence_graph import inspect_artifact
from pii_workload.governance_plane.release import ReleaseTuple, review_readiness, verify_tuple
from pii_workload.workspace.manifest import content_hash


def inspect_candidate(workspace, store, candidate_ref):
    """Recompute findings; saved candidate verdicts and task states are not authority."""
    candidate = store.get(candidate_ref)
    expected = {"kind": "release_candidate", "schema_version": 1,
                "workspace_id": workspace.workspace_id,
                "workspace_manifest_sha256": workspace.manifest_sha256}
    if not isinstance(candidate, dict) or any(candidate.get(k) != v for k, v in expected.items()):
        raise ValueError("release candidate workspace mismatch")
    release = ReleaseTuple(**candidate["release_tuple"])
    if (candidate.get("release_sha256") != release.sha256
            or release.workspace_id != workspace.workspace_id
            or release.workspace_manifest_sha256 != workspace.manifest_sha256):
        raise ValueError("release candidate identity mismatch")
    readiness = review_readiness(release, store, candidate["review_tasks"], workspace=workspace)
    evidence = store.get(release.evidence_sha256)
    report = inspect_artifact(workspace, store, evidence["policy_simulation_sha256"])
    report.update({"artifact_sha256": candidate_ref, "release_sha256": release.sha256,
                   "release_tuple": candidate["release_tuple"], "findings": readiness["findings"],
                   "review_readiness": readiness["status"],
                   "review_tasks": [{k: task.get(k) for k in ("id", "requirement", "status", "release_sha256")}
                                    for task in candidate["review_tasks"]],
                   "human_disposition": "NOT_VERIFIED",
                   "queue_completeness": "NOT_VERIFIED"})
    return report


def prepare_candidate(workspace, store, simulation_ref):
    inspect_artifact(workspace, store, simulation_ref)
    simulation = store.get(simulation_ref)
    if simulation["kind"] != "policy_simulation":
        raise ValueError("select one policy simulation for a release candidate")
    evaluation_ref = simulation["detector_evaluation_sha256"]
    evaluation = store.get(evaluation_ref)
    if evaluation.get("scored_partition") != "test":
        raise ValueError("release candidate requires final test evaluation, not exploratory validation")
    scope = {"schema_version": 1, "workspace_id": workspace.workspace_id,
             "workspace_manifest_sha256": workspace.manifest_sha256}
    component_workloads = {}
    for component, report in (("detector", evaluation), ("policy", simulation)):
        digest = report.get("workload_release")
        if not digest:
            raise ValueError("execution workload identity absent; rerun the experiment")
        artifact = store.get(digest)
        if artifact.get("kind") != "workload" or any(artifact.get(k) != v for k, v in scope.items()):
            raise ValueError("workload scope mismatch")
        if not artifact.get("source_sha256"):
            raise ValueError("workload source identities absent")
        component_workloads[component] = digest
    workload_ref = store.put({**scope, "kind": "workload", "components": component_workloads,
                              "container_digest": "NOT_VERIFIED"})
    dataset_ref, split_ref = evaluation["dataset_release"], evaluation["split_manifest_sha256"]
    model_ref = store.put({**scope, "kind": "model", "dataset_release": dataset_ref,
                           "split_manifest_sha256": split_ref, "detector": evaluation["detector"],
                           "artifact_type": "detector_implementation", "trained_checkpoint": "NOT_APPLICABLE"})
    policy_ref = store.put({**scope, "kind": "policy", "model_release": model_ref,
                            "definition": simulation["policy"], "simulation_sha256": simulation_ref})
    bindings = {"dataset_release": dataset_ref, "split_manifest_sha256": split_ref,
                "model_release": model_ref, "policy_release": policy_ref,
                "workload_release": workload_ref, "eval_run_id": evaluation["eval_run_id"]}
    evidence_ref = store.put({**scope, **bindings, "kind": "evidence",
                              "detector_evaluation_sha256": evaluation_ref,
                              "policy_simulation_sha256": simulation_ref,
                              "metric_scopes": ["detector", "detector_plus_policy"],
                              "human_approval": "NOT_VERIFIED"})
    release = ReleaseTuple(workspace_id=workspace.workspace_id,
                           workspace_manifest_sha256=workspace.manifest_sha256,
                           evidence_sha256=evidence_ref, **bindings)
    findings = verify_tuple(release, store, workspace=workspace)
    if any(finding["result"] != "PASS" for finding in findings):
        raise ValueError("assembled release compatibility graph failed verification")
    obligations = ["source-rights", "annotation-coverage", "privacy-thresholds",
                   "downstream-training-utility", "prd-rfc-contracts", "final-dataset-disposition"]
    tasks = [{"id": content_hash([release.sha256, obligation]), "requirement": obligation,
              "status": "OPEN", "workspace_id": workspace.workspace_id,
              "release_sha256": release.sha256, "evidence_sha256": evidence_ref}
             for obligation in obligations]
    return store.put({**scope, "kind": "release_candidate", "release_tuple": asdict(release),
                      "release_sha256": release.sha256, "findings": findings, "review_tasks": tasks,
                      "status": "AWAITING_HUMAN_REVIEW", "authority": "ADVISORY",
                      "human_identity": "NOT_VERIFIED", "release_approval": "NOT_VERIFIED"})
