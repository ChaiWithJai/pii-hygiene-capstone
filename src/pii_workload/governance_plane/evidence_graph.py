"""Read-only verification of workspace artifact graph bindings."""

from pii_workload.data_plane.policies import verify_policy_measurement
from pii_workload.data_plane.splits import verified_split_documents
from pii_workload.workspace.manifest import content_hash


def inspect_artifact(workspace, store, artifact_sha256):
    expected = {"workspace_id": workspace.workspace_id,
                "workspace_manifest_sha256": workspace.manifest_sha256}

    def scoped(digest, kind):
        value = store.get(digest)
        if not isinstance(value, dict) or value.get("kind") != kind or any(value.get(k) != v for k, v in expected.items()):
            raise ValueError(f"{kind} workspace scope mismatch")
        return value

    report = store.get(artifact_sha256)
    kind = report.get("kind") if isinstance(report, dict) else None
    if kind not in {"privacy_utility_frontier", "policy_simulation"}:
        raise ValueError("select a policy simulation or privacy utility frontier artifact")
    report = scoped(artifact_sha256, kind)
    refs = [point["simulation_sha256"] for point in report["points"]] if kind == "privacy_utility_frontier" else [artifact_sha256]
    rows, links = [], []
    for ref in refs:
        simulation = scoped(ref, "policy_simulation")
        verify_policy_measurement(store, simulation)
        for key in ("dataset_release", "split_manifest_sha256", "scored_partition"):
            if simulation[key] != report[key]:
                raise ValueError("frontier contains incomparable inputs")
        evaluation_ref = simulation["detector_evaluation_sha256"]
        evaluation = scoped(evaluation_ref, "detector_evaluation")
        if evaluation.get("metric_scope") != "detector" or simulation.get("metric_scope") != "detector_plus_policy":
            raise ValueError("metric attribution mismatch")
        if any(evaluation[key] != simulation[key] for key in ("dataset_release", "split_manifest_sha256")):
            raise ValueError("evaluation and simulation input mismatch")
        partitions = verified_split_documents(store, evaluation["dataset_release"], evaluation["split_manifest_sha256"],
                                              workspace.workspace_id, workspace.manifest_sha256)
        predictions = scoped(evaluation["predictions_sha256"], "detector_predictions")
        for key in ("dataset_release", "split_manifest_sha256", "eval_run_id", "scored_partition"):
            if predictions[key] != evaluation[key]:
                raise ValueError("prediction scope mismatch")
        members = {doc["document_key"]: doc for doc in predictions["documents"]}
        test_docs = partitions[evaluation["scored_partition"]]
        if len(members) != len(predictions["documents"]) or set(members) != {doc["document_key"] for doc in test_docs}:
            raise ValueError("prediction membership mismatch")
        if any(members[doc["document_key"]]["input_sha256"] != content_hash(doc) for doc in test_docs):
            raise ValueError("prediction input identity mismatch")
        if evaluation["detector"] not in [dict(item) for item in workspace.detectors] or simulation["policy"] not in [dict(item) for item in workspace.policies]:
            raise ValueError("implementation registry identity mismatch")
        rows.append({"policy": simulation["policy"]["id"], "detector": evaluation["detector"]["id"],
                     "scored_partition": evaluation["scored_partition"], "scored_documents": len(test_docs),
                     "residual_annotated_character_rate": simulation["residual_annotated_character_rate"],
                     "unannotated_masking_rate": simulation["unannotated_masking_rate"],
                     "simulation_sha256": ref})
        links.extend({"kind": name, "sha256": digest, "local_path": str(store.path(digest))}
                     for name, digest in (("simulation", ref), ("detector_evaluation", evaluation_ref),
                                          ("predictions", evaluation["predictions_sha256"]),
                                          ("dataset", evaluation["dataset_release"]),
                                          ("split", evaluation["split_manifest_sha256"])))
    return {"workspace_id": workspace.workspace_id, "artifact_sha256": artifact_sha256,
            "rows": rows, "evidence_links": links, "artifact_graph": "VERIFIED",
            "measurement_reexecution": "DETECTOR_NOT_PERFORMED",
            "policy_character_coverage_recomputation": "VERIFIED", "source_files_reverified": False,
            "human_disposition": "NOT_VERIFIED", "release_certification": "NOT_VERIFIED",
            "unmet_requirements": ["Authenticated release-scoped human disposition",
                                   "Source rights review", "Downstream training utility",
                                   "Complete PRD/RFC workspace certification"]}
