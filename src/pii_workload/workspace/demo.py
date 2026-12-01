"""Offline first-value path using the normal workspace contracts and executor."""

import html
import json
from pathlib import Path
from time import perf_counter

from pii_workload.agent_plane.execution import execute_plan
from pii_workload.agent_plane.plans import prepare_plan
from pii_workload.data_plane.artifacts import ArtifactStore
from pii_workload.data_plane.experiments import builtin_detectors
from pii_workload.data_plane.policies import builtin_policies
from pii_workload.data_plane.profiling import profile_corpus
from pii_workload.data_plane.splits import freeze_split
from pii_workload.governance_plane.experiment_review import execution_review
from pii_workload.workspace.manifest import Workspace, file_hash


def run_demo(directory: Path):
    from pii_workload.__main__ import ingest

    started = perf_counter()
    directory = directory.resolve()
    directory.mkdir(parents=True, exist_ok=False)  # Never overwrite a user's workspace.
    source = directory / "corpus.jsonl"
    rows = []
    for index in range(100):
        text = f"Synthetic example {index}: contact person{index}@example.com about this request."
        start = text.index("person")
        rows.append({"id": str(index), "text": text,
                     "spans": [{"start": start, "end": text.index(" about"), "label": "email"}]})
    rows.append({"id": "invalid", "text": "Deliberate bad annotation",
                 "spans": [{"start": -1, "end": 999, "label": "email"}]})
    source.write_text("\n".join(json.dumps(row) for row in rows) + "\n")
    manifest = directory / "workspace.json"
    manifest.write_text(json.dumps({
        "schema_version": 1, "workspace_id": "offline-demo", "intended_use": "Synthetic local onboarding only",
        "human_approval_required": True,
        "sources": [{"id": "synthetic", "path": source.name, "format": "jsonl", "sha256": file_hash(source),
                     "rights": "Generated synthetic demo", "fields": {"id": "id", "text": "text", "spans": "spans"}}],
        "taxonomy": {"email": "Email address"}, "detectors": builtin_detectors(), "policies": builtin_policies(),
        "risk": {"max_leakage_rate": 0.01, "max_utility_loss": 0.3, "max_quarantine_rate": 0.05},
    }, indent=2))
    workspace = Workspace.load(manifest)
    store = ArtifactStore(directory / ".pii/artifacts")
    profile = profile_corpus(workspace, store)
    dataset = ingest(manifest)
    split = freeze_split(workspace, store, dataset["dataset_release"])
    proposal = {"rationale": "Offline demo: compare deterministic baselines and masking costs on validation only.",
                "experiments": [{"detector": detector, "policy": policy, "bootstrap": 100}
                                for detector in ("regex", "contextual")
                                for policy in ("mask_detected_spans", "mask_flagged_document")]}
    plan = prepare_plan(workspace, store, profile, dataset["dataset_release"], split, proposal)
    execution_ref = execute_plan(workspace, store, plan, approved_plan=plan)
    execution = store.get(execution_ref)
    if execution["status"] != "COMPLETED":
        raise RuntimeError(f"demo execution failed; inspect artifact {execution_ref}")
    review = execution_review(workspace, store, execution_ref)
    review_ref = store.put(review)
    frontier = store.get(review["frontier_sha256"])
    summary = {"workspace": str(manifest), "dataset_sha256": dataset["dataset_release"],
               "validated_documents": dataset["accepted_documents"], "quarantined_records": dataset["quarantined_records"],
               "profile_sha256": profile, "split_sha256": split, "plan_sha256": plan,
               "execution_sha256": execution_ref, "experiment_review_sha256": review_ref,
               "open_review_tasks": len(review["review_tasks"]), "release_approval": "NOT_VERIFIED",
               "report": str(directory / "review.html")}
    cells = []
    detector_scores, policy_losses = {}, {}
    for point in frontier["points"]:
        simulation = store.get(point["simulation_sha256"])
        evaluation = store.get(simulation["detector_evaluation_sha256"])
        metrics = evaluation["metrics"]
        detector_scores[evaluation["detector"]["id"]] = metrics["f1"]
        policy_losses[simulation["policy"]["id"]] = simulation["unannotated_masking_rate"]
        values = [evaluation["detector"]["id"], simulation["policy"]["id"], evaluation["documents_scored"],
                  metrics["f1"], metrics["f1_ci95"], f'{metrics["tp"]}/{metrics["fp"]}/{metrics["fn"]}',
                  simulation["residual_annotated_character_rate"], simulation["unannotated_masking_rate"]]
        cells.append("<tr>" + "".join(f"<td>{html.escape(str(v))}</td>" for v in values) + "</tr>")
    tasks = "".join(f"<li>{html.escape(task['detector'])} / {html.escape(task['policy'])}: "
                    f"{html.escape(task['reason'])} — OPEN</li>" for task in review["review_tasks"])
    links = "".join(f'<li><a href=".pii/artifacts/{digest[:2]}/{digest}">{html.escape(key)}</a></li>'
                    for key, digest in summary.items() if key.endswith("_sha256"))
    profile_data = store.get(profile)
    tied = len(set(detector_scores.values())) == 1
    interpretation = ("The detectors tie on this fixture." if tied else "The detectors differ on this fixture.")
    interpretation += " This narrow email template does not test language, OCR or domain robustness."
    interpretation += " Measured unannotated masking by policy: " + json.dumps(policy_losses) + "."
    interpretation += " Use this to inspect masking cost, not to select a production detector."
    (directory / "review.html").write_text(
        '<!doctype html><html lang="en"><meta charset="utf-8"><title>PII workload demo</title>'
        '<style>body{font:18px system-ui;max-width:1000px;margin:3rem auto;padding:1rem}td,th{padding:.6rem;text-align:left;border-bottom:1px solid #ccc}</style>'
        '<h1>Corpus → comparison → review tasks</h1>'
        f'<p>{dataset["accepted_documents"]} valid documents; {dataset["quarantined_records"]} deliberately invalid record quarantined.</p>'
        '<p>Synthetic demo, deterministic baseline detectors, validation partition only. No network, model download, credentials or database needed.</p>'
        '<p><strong>Not a release approval or reproduction of the original checkpoint benchmark.</strong> '
        'Residual annotated PII is not total privacy risk. Unannotated masking is a utility proxy, not downstream training quality. Demo thresholds are illustrative.</p>'
        '<h2>Understand the data</h2><p>The id/text/spans fields represent one document and its annotated offsets. '
        'Missing-field counts below are measured before normalization. The out-of-bounds annotation was quarantined, '
        'not repaired or imputed; the raw source is preserved. Zero missingness here does not establish completeness in your corpus.</p><pre>'
        + html.escape(json.dumps(profile_data["sources"], indent=2)) + '</pre>'
        '<h2>Compare on the same frozen validation documents</h2>'
        '<table><tr><th>Detector</th><th>Policy</th><th>Documents</th><th>Detector F1</th><th>95% bootstrap CI</th><th>TP/FP/FN</th><th>Residual annotated rate</th><th>Unannotated masking rate</th></tr>'
        + "".join(cells) + '</table><p>' + html.escape(interpretation) + '</p>'
        '<p>Confidence intervals use 100 document-bootstrap iterations for this fast demo, not a significance claim. '
        'K-fold, representative slices, calibration, PR-AUC and pretrained-model comparison: NOT_PERFORMED. '
        'No preprocessing is fitted; test data are not scored. RAM, GPU and downstream training utility: NOT_VERIFIED.</p>'
        '<h2>Review tasks</h2><ul>' + tasks
        + '</ul><h2>Measured workload</h2><pre>' + html.escape(json.dumps(execution["attempt_profile"], indent=2))
        + '</pre><h2>Evidence</h2><ul>' + links + '</ul></html>')
    summary["elapsed_seconds_to_report"] = perf_counter() - started
    summary["timing_scope"] = "local demo through HTML generation; excludes installation and human review"
    (directory / "run.json").write_text(json.dumps(summary, indent=2))
    return summary
