"""Reproducible redaction simulations; annotation coverage is not a safety claim."""

from pathlib import Path

from pii_workload.data_plane.splits import verified_split_documents
from pii_workload.runtime.provenance import workload_identity
from pii_workload.workspace.manifest import content_hash, file_hash


def builtin_policies():
    digest = file_hash(Path(__file__))
    return [{"id": name, "version": "1", "implementation": name, "sha256": digest}
            for name in ("mask_detected_spans", "mask_flagged_document")]


def character_cost(text, gold, predictions, implementation):
    """Union overlapping spans. Zero denominators remain unknown, not perfect."""
    if implementation not in {entry["implementation"] for entry in builtin_policies()}:
        raise ValueError("unsupported policy")
    def coverage(spans):
        covered = set()
        for span in spans:
            start, end = span["start"], span["end"]
            if type(start) is not int or type(end) is not int or not 0 <= start < end <= len(text):
                raise ValueError("invalid span bounds")
            covered.update(range(start, end))
        return covered
    annotated = coverage(gold)
    masked = coverage(predictions)
    if implementation == "mask_flagged_document" and masked:
        masked = set(range(len(text)))
    return {"annotated_characters": len(annotated), "residual_annotated_characters": len(annotated - masked),
            "unannotated_characters": len(text) - len(annotated),
            "masked_unannotated_characters": len(masked - annotated), "masked_characters": len(masked),
            "total_characters": len(text)}


def simulate_policy(workspace, store, evaluation_ref, policy_id):
    registered = [dict(entry) for entry in workspace.policies if entry["id"] == policy_id]
    if len(registered) != 1:
        raise ValueError("policy must be declared in workspace registry")
    policy = registered[0]
    implementations = {entry["implementation"]: entry for entry in builtin_policies()}
    if policy["implementation"] not in implementations or policy["sha256"] != implementations[policy["implementation"]]["sha256"]:
        raise ValueError("policy unavailable or implementation hash mismatch")
    evaluation = store.get(evaluation_ref)
    expected = {"workspace_id": workspace.workspace_id,
                "workspace_manifest_sha256": workspace.manifest_sha256, "metric_scope": "detector"}
    if evaluation.get("kind") != "detector_evaluation" or any(evaluation.get(k) != v for k, v in expected.items()):
        raise ValueError("detector evaluation scope mismatch")
    partition = evaluation["scored_partition"]
    if partition not in {"validation", "test"}:
        raise ValueError("invalid evaluation partition")
    docs = verified_split_documents(store, evaluation["dataset_release"], evaluation["split_manifest_sha256"],
                                     workspace.workspace_id, workspace.manifest_sha256)[partition]
    predictions = store.get(evaluation["predictions_sha256"])
    bindings = {**expected, "kind": "detector_predictions", "dataset_release": evaluation["dataset_release"],
                "split_manifest_sha256": evaluation["split_manifest_sha256"], "eval_run_id": evaluation["eval_run_id"],
                "scored_partition": partition}
    if any(predictions.get(k) != v for k, v in bindings.items()):
        raise ValueError("prediction artifact scope mismatch")
    by_key = {item["document_key"]: item for item in predictions["documents"]}
    if len(by_key) != len(predictions["documents"]) or set(by_key) != {doc["document_key"] for doc in docs}:
        raise ValueError("prediction membership mismatch")
    rows = []
    for doc in docs:
        prediction = by_key[doc["document_key"]]
        if prediction["input_sha256"] != content_hash(doc):
            raise ValueError("prediction input hash mismatch")
        rows.append({"document_key": doc["document_key"], **character_cost(
            doc["text"], doc["spans"], prediction["predictions"], policy["implementation"]
        )})
    if not rows:
        raise ValueError("cannot simulate an empty test set")
    counts = {key: sum(row[key] for row in rows) for key in rows[0] if key != "document_key"}
    leakage = counts["residual_annotated_characters"] / counts["annotated_characters"] if counts["annotated_characters"] else None
    utility = counts["masked_unannotated_characters"] / counts["unannotated_characters"] if counts["unannotated_characters"] else None
    workload = store.put({**expected, "kind": "workload", "schema_version": 1,
                          **workload_identity("policy_simulation", {"policy_runner": __file__})})
    return store.put({**expected, "kind": "policy_simulation", "schema_version": 1,
                      "workload_release": workload,
                      "scored_partition": partition,
                      "metric_scope": "detector_plus_policy", "policy": policy,
                      "detector_evaluation_sha256": evaluation_ref,
                      "dataset_release": evaluation["dataset_release"],
                      "split_manifest_sha256": evaluation["split_manifest_sha256"],
                      "counts": counts, "documents": rows,
                      "residual_annotated_character_rate": leakage,
                      "unannotated_masking_rate": utility,
                      "measurement_contract": "character-coverage-v1",
                      "limitations": "Annotations may omit PII. Unannotated masking is a utility proxy, not downstream training utility.",
                      "downstream_utility": "NOT_VERIFIED", "human_approval": "NOT_VERIFIED"})


def verify_policy_measurement(store, report):
    """Recompute character-coverage-v1 from frozen inputs; do not rerun detectors."""
    if report.get("kind") != "policy_simulation" or report.get("measurement_contract") != "character-coverage-v1":
        raise ValueError("unsupported policy measurement contract")
    evaluation = store.get(report["detector_evaluation_sha256"])
    scope_keys = ("workspace_id", "workspace_manifest_sha256", "dataset_release", "split_manifest_sha256", "scored_partition")
    if evaluation.get("kind") != "detector_evaluation" or evaluation.get("metric_scope") != "detector" or any(evaluation.get(k) != report[k] for k in scope_keys):
        raise ValueError("policy evaluation scope mismatch")
    if report["scored_partition"] not in {"validation", "test"}:
        raise ValueError("invalid evaluation partition")
    docs = verified_split_documents(store, report["dataset_release"], report["split_manifest_sha256"],
                                     report["workspace_id"], report["workspace_manifest_sha256"])[report["scored_partition"]]
    predictions = store.get(evaluation["predictions_sha256"])
    if predictions.get("kind") != "detector_predictions" or predictions.get("metric_scope") != "detector" or any(predictions.get(k) != evaluation[k] for k in (*scope_keys, "eval_run_id")):
        raise ValueError("prediction scope mismatch")
    by_key = {item["document_key"]: item for item in predictions["documents"]}
    if not docs or len(by_key) != len(predictions["documents"]) or set(by_key) != {doc["document_key"] for doc in docs}:
        raise ValueError("prediction membership mismatch")
    rows = []
    for doc in docs:
        prediction = by_key[doc["document_key"]]
        if prediction["input_sha256"] != content_hash(doc):
            raise ValueError("prediction input hash mismatch")
        rows.append({"document_key": doc["document_key"], **character_cost(
            doc["text"], doc["spans"], prediction["predictions"], report["policy"]["implementation"]
        )})
    counts = {key: sum(row[key] for row in rows) for key in rows[0] if key != "document_key"}
    expected = {"documents": rows, "counts": counts,
                "residual_annotated_character_rate": counts["residual_annotated_characters"] / counts["annotated_characters"] if counts["annotated_characters"] else None,
                "unannotated_masking_rate": counts["masked_unannotated_characters"] / counts["unannotated_characters"] if counts["unannotated_characters"] else None}
    if content_hash({key: report.get(key) for key in expected}) != content_hash(expected):
        raise ValueError("policy measurement does not match recomputed bound inputs")
    return expected


def privacy_utility_frontier(store, simulation_refs):
    if not simulation_refs or len(set(simulation_refs)) != len(simulation_refs):
        raise ValueError("nonempty unique simulation references required")
    reports = [store.get(ref) for ref in simulation_refs]
    scope_keys = ("workspace_id", "workspace_manifest_sha256", "dataset_release",
                  "split_manifest_sha256", "measurement_contract", "scored_partition")
    scope = {key: reports[0][key] for key in scope_keys}
    points = []
    for ref, report in zip(simulation_refs, reports, strict=True):
        if report.get("kind") != "policy_simulation" or report.get("metric_scope") != "detector_plus_policy" or any(report.get(k) != v for k, v in scope.items()):
            raise ValueError("incomparable policy simulations")
        verify_policy_measurement(store, report)
        points.append({"simulation_sha256": ref, "leakage": report["residual_annotated_character_rate"],
                       "utility_proxy_loss": report["unannotated_masking_rate"]})
    measured = [p for p in points if p["leakage"] is not None and p["utility_proxy_loss"] is not None]
    frontier = [point["simulation_sha256"] for point in measured if not any(
        other["leakage"] <= point["leakage"] and other["utility_proxy_loss"] <= point["utility_proxy_loss"]
        and (other["leakage"] < point["leakage"] or other["utility_proxy_loss"] < point["utility_proxy_loss"])
        for other in measured)]
    return store.put({**scope, "kind": "privacy_utility_frontier", "schema_version": 1,
                      "points": points, "nondominated_simulations": frontier,
                      "human_approval": "NOT_VERIFIED", "authority": "ADVISORY"})
