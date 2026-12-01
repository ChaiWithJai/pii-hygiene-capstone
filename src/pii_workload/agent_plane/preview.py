"""Bounded convenience-sample diagnostics, deliberately not scored evaluation."""

import hashlib
import html
import json
from time import perf_counter

from pii_workload.agent_plane.sample_review import _write_private
from pii_workload.data_plane import evaluation
from pii_workload.data_plane.experiments import builtin_detectors
from pii_workload.data_plane.policies import builtin_policies


def preview_sample(sample_path, directory, detector_id, policy_id, *, annotations=None):
    started = perf_counter()
    detectors = {entry["id"]: entry for entry in builtin_detectors()}
    policies = {entry["id"]: entry for entry in builtin_policies()}
    if detector_id not in detectors or policy_id not in policies:
        raise ValueError("Choose a built-in detector and masking policy")
    with sample_path.open("rb") as stream:
        raw = stream.read(2 * 1024 * 1024 + 1)
    if len(raw) > 2 * 1024 * 1024:
        raise ValueError("Preview sample exceeds 2 MiB; prepare a smaller local sample")
    sample = json.loads(raw)
    if not isinstance(sample, dict) or sample.get("kind") != "corpus_discovery":
        raise ValueError("Expected a private preparation sample.json")
    rows = sample.get("review_sample")
    if not isinstance(rows, list) or not 1 <= len(rows) <= 12:
        raise ValueError("Preview requires 1–12 inspected examples")
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get("text"), str):
            raise ValueError("Invalid sample record")
        if len(row["text"]) > 100000:
            raise ValueError("An example exceeds the 100,000-character preview budget")
        if hashlib.sha256(row["text"].encode()).hexdigest() != row.get("text_sha256"):
            raise ValueError("Sample text identity mismatch")
    if directory.exists():
        raise FileExistsError("Choose a new preview directory; prior results are never replaced")
    drafts, annotation_ref = None, None
    if annotations is not None:
        from pii_workload.agent_plane.annotation import load_draft
        state, _, annotation_ref, _ = load_draft(sample_path, annotations)
        drafts = state["records"]
    texts = [row["text"] for row in rows]
    if detector_id == "regex":
        predictions, _ = evaluation.run_regex_detector(texts)
    else:
        predictions, _ = evaluation.run_detector(evaluation.NerRuntime(name="regex_contextual_lexicon"), texts)
    results, cards = [], []
    for index, (row, spans) in enumerate(zip(rows, predictions, strict=True), 1):
        covered = set()
        for span in spans:
            if not 0 <= span.start < span.end <= len(row["text"]):
                raise ValueError("Detector returned invalid bounds")
            covered.update(range(span.start, span.end))
        if policy_id == "mask_flagged_document" and covered:
            covered = set(range(len(row["text"])))
        masked = "".join("█" if i in covered else char for i, char in enumerate(row["text"]))
        result = {"text_sha256": row["text_sha256"], "record_number": row.get("record_number"),
                  "predictions": [{"start": s.start, "end": s.end, "label": s.label} for s in spans],
                  "masked_characters": len(covered), "total_characters": len(row["text"]), "preview_text": masked}
        draft_html = ''
        if drafts is not None:
            draft = drafts[index - 1]
            marks = [{**mark, "masked_characters": sum(i in covered for i in range(mark["start"], mark["end"]))}
                     for mark in draft["spans"]]
            result["annotation_draft"] = {"status": draft["status"], "scope": draft["scope"], "marks": marks}
            draft_html = ('<h3>Your annotation draft</h3><p>' + html.escape(draft['status'])
                          + ' — scope: ' + html.escape(str(draft['scope'])) + '</p><pre>'
                          + html.escape(json.dumps(marks, indent=2)) + '</pre><p>Masked-character counts describe policy coverage '
                          'of your marks, not detector label accuracy. Unmarked text is not assumed safe.</p>')
        results.append(result)
        cards.append(f'<section><h2>Example {index}: {len(spans)} predicted spans; {len(covered)} characters masked</h2>'
                     '<h3>Original</h3><pre>' + html.escape(row["text"]) + '</pre><h3>Policy preview</h3><pre>'
                     + html.escape(masked) + '</pre><details><summary>Predicted offsets and labels</summary><pre>'
                     + html.escape(json.dumps(result["predictions"], indent=2)) + '</pre></details>' + draft_html + '</section>')
    receipt = {"schema_version": 1, "kind": "sample_diagnostic_preview",
               "sample_sha256": hashlib.sha256(raw).hexdigest(), "selection": sample.get("sample_method"),
               "detector": detectors[detector_id], "policy": policies[policy_id], "results": results,
               "accuracy": "NOT_MEASURED", "release_approval": "NOT_VERIFIED", "evaluation_eligible": False,
               "elapsed_seconds": perf_counter() - started,
               "timing_scope": "sample loading through predictions and rendering; excludes file publication and human inspection"}
    if annotation_ref:
        receipt["annotation_revision_sha256"] = annotation_ref
    page = ('<!doctype html><html lang="en"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width, initial-scale=1">'
            '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; style-src \'unsafe-inline\'; base-uri \'none\'">'
            '<title>Inspect masking behavior</title><style>body{font:17px system-ui;max-width:900px;margin:2rem auto;padding:1rem;line-height:1.5}'
            'pre{white-space:pre-wrap;overflow-wrap:anywhere;background:#f3f4f6;padding:1rem}section{border-top:1px solid #ccc}</style></head><body>'
            '<h1>Inspect masking behavior</h1><p><strong>Private: original text and previews may contain sensitive data. Do not publish.</strong></p>'
            f'<p>Detector: {html.escape(detector_id)}. Policy: {html.escape(policy_id)}. '
            'Deterministic baseline, not the trained Privacy Filter.</p>'
            '<p>Look for missed sensitive text and useful text removed unnecessarily. A blank detection is not a clean bill of health. '
            'This length-selected convenience sample provides examples, not corpus accuracy, privacy assurance or release approval. '
            'No ground-truth annotations were created and no source data was changed. '
            + ('Saved annotation drafts are shown for inspection only; no F1 or corpus recall is computed.</p>' if drafts is not None
               else 'Prior annotation drafts are not compared by this preview.</p>')
            + ''.join(cards) + '<h2>Next decision</h2><p>Annotate genuinely sensitive misses in your annotation session. '
            'Do not label useful, unnecessarily masked text as sensitive; the current annotation UI does not save unwanted-masking observations. '
            'To inspect alternatives, rerun preview with detector regex or contextual and policy mask_detected_spans or mask_flagged_document, using a new directory. '
            'Use a representative, independently annotated, frozen split for performance claims—not these examples.</p></body></html>')
    directory.mkdir(mode=0o700, parents=True, exist_ok=False)
    _write_private(directory / "preview.json", json.dumps(receipt, indent=2))
    _write_private(directory / "review.html", page)
    return directory.resolve() / "review.html"
