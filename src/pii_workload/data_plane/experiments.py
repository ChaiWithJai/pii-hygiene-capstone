"""Bounded offline detector experiments against authoritative frozen splits."""

from pathlib import Path

from pii_workload.data_plane import evaluation
from pii_workload.data_plane.artifacts import ArtifactStore
from pii_workload.data_plane.splits import verified_split_documents
from pii_workload.runtime.provenance import workload_identity
from pii_workload.workspace.manifest import Workspace, content_hash, file_hash, identifier


def builtin_detectors():
    """Explicit implementations; no dynamic imports or downloaded code execution."""
    digest = file_hash(Path(evaluation.__file__))
    return [{"id": name, "version": "1", "implementation": implementation, "sha256": digest}
            for name, implementation in (("regex", "regex_baseline"),
                                         ("contextual", "regex_contextual_lexicon"))]


def evaluate_workspace(workspace: Workspace, store: ArtifactStore, dataset_ref: str,
                       split_ref: str, detector_id: str, eval_run_id: str,
                       *, bootstrap: int = 1000, partition: str = "test") -> str:
    identifier(eval_run_id)
    if partition not in {"validation", "test"}:
        raise ValueError("evaluation partition must be validation or test")
    if type(bootstrap) is not int or not 1 <= bootstrap <= 10000:
        raise ValueError("bootstrap iterations must be between 1 and 10000")
    registry = [entry for entry in workspace.detectors if entry["id"] == detector_id]
    if len(registry) != 1:
        raise ValueError("detector must be declared in workspace registry")
    detector = dict(registry[0])
    builtins = {entry["implementation"]: entry for entry in builtin_detectors()}
    builtin = builtins.get(detector["implementation"])
    if builtin is None or detector["sha256"] != builtin["sha256"]:
        raise ValueError("detector implementation unavailable or content hash mismatch")
    partitions = verified_split_documents(store, dataset_ref, split_ref,
                                          workspace.workspace_id, workspace.manifest_sha256)
    test_documents = partitions[partition]
    if not test_documents:
        raise ValueError("frozen split contains no test documents; do not resplit after seeing outcomes")
    label_map = {label: evaluation.canonicalize_label(label) for label in workspace.taxonomy}
    if any(value == "other" for value in label_map.values()):
        raise ValueError("builtin detector requires an explicitly supported taxonomy")
    texts = [doc["text"] for doc in test_documents]
    if detector["implementation"] == "regex_baseline":
        predictions, _ = evaluation.run_regex_detector(texts)
    else:
        predictions, _ = evaluation.run_detector(
            evaluation.NerRuntime(name="regex_contextual_lexicon"), texts
        )
    counts, results = [], []
    for document, predicted in zip(test_documents, predictions, strict=True):
        truth = [evaluation.Span(start=s["start"], end=s["end"], label=label_map[s["label"]])
                 for s in document["spans"]]
        count = evaluation.count_matches(predicted, truth)
        counts.append(count)
        results.append({"document_key": document["document_key"],
                        "input_sha256": content_hash(document),
                        "tp": count.tp, "fp": count.fp, "fn": count.fn,
                        "predictions": [{"start": s.start, "end": s.end, "label": s.label}
                                        for s in predicted]})
    total = evaluation.MatchCounts(sum(c.tp for c in counts), sum(c.fp for c in counts), sum(c.fn for c in counts))
    interval = evaluation.bootstrap_f1_ci([c.tp for c in counts], [c.fp for c in counts],
                                          [c.fn for c in counts], n_iterations=bootstrap)
    common = {"schema_version": 1, "workspace_id": workspace.workspace_id,
              "workspace_manifest_sha256": workspace.manifest_sha256,
              "dataset_release": dataset_ref, "split_manifest_sha256": split_ref,
              "eval_run_id": eval_run_id, "metric_scope": "detector", "scored_partition": partition}
    workload = store.put({**common, "kind": "workload",
                          **workload_identity("detector_evaluation", {
                              "experiment_runner": __file__, "detector_and_metrics": evaluation.__file__
                          })})
    predictions_ref = store.put({**common, "kind": "detector_predictions", "documents": results})
    return store.put({**common, "kind": "detector_evaluation", "detector": detector,
                      "workload_release": workload,
                      "predictions_sha256": predictions_ref,
                      "documents_scored": len(results), "label_mapping": label_map,
                      "metrics": {"tp": total.tp, "fp": total.fp, "fn": total.fn,
                                  "precision": total.precision, "recall": total.recall,
                                  "f1": total.f1, "f1_ci95": list(interval)},
                      "bootstrap": {"iterations": bootstrap, "seed": 42, "unit": "document"},
                      "detector_family": "deterministic_reference_baseline",
                      "policy_metrics": "NOT_PERFORMED", "k_fold_evaluation": "NOT_VERIFIED",
                      "release_approval": "NOT_VERIFIED"})
