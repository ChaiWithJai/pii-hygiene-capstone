"""Bounded convenience-sample diagnostics, deliberately not scored evaluation."""

import hashlib
import html
import json
import shlex
from time import perf_counter

from pii_workload.agent_plane.sample_review import _write_private
from pii_workload.data_plane import evaluation
from pii_workload.data_plane.experiments import builtin_detectors
from pii_workload.data_plane.policies import builtin_policies


def _result(row, spans, policy_id, draft=None):
    covered = set()
    for span in spans:
        if not 0 <= span.start < span.end <= len(row["text"]):
            raise ValueError("Detector returned invalid bounds")
        covered.update(range(span.start, span.end))
    if policy_id == "mask_flagged_document" and covered:
        covered = set(range(len(row["text"])))
    result = {"text_sha256": row["text_sha256"], "record_number": row.get("record_number"),
              "predictions": [{"start": s.start, "end": s.end, "label": s.label} for s in spans],
              "masked_characters": len(covered), "total_characters": len(row["text"]),
              "preview_text": "".join("█" if i in covered else char for i, char in enumerate(row["text"]))}
    if draft is not None:
        result["annotation_draft"] = {"status": draft["status"], "scope": draft["scope"], "marks": [
            {**mark, "masked_characters": sum(i in covered for i in range(mark["start"], mark["end"]))}
            for mark in draft["spans"]]}
    return result


def preview_sample(sample_path, directory, detector_id, policy_id, *, annotations=None,
                   compare=False, sample_sha256=None, annotation_sha256=None):
    started = perf_counter()
    detectors = {entry["id"]: entry for entry in builtin_detectors()}
    policies = {entry["id"]: entry for entry in builtin_policies()}
    if detector_id not in detectors or policy_id not in policies:
        raise ValueError("Choose a built-in detector and masking policy")
    with sample_path.open("rb") as stream:
        raw = stream.read(2 * 1024 * 1024 + 1)
    if len(raw) > 2 * 1024 * 1024:
        raise ValueError("Preview sample exceeds 2 MiB; prepare a smaller local sample")
    digest = hashlib.sha256(raw).hexdigest()
    if sample_sha256 is not None and sample_sha256 != digest:
        raise ValueError("Sample changed since the comparison was proposed; inspect a fresh preview")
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
    if annotation_sha256 is not None and annotation_sha256 != annotation_ref:
        raise ValueError("Annotation revision changed; inspect a fresh preview")
    texts = [row["text"] for row in rows]
    if detector_id == "regex":
        predictions, _ = evaluation.run_regex_detector(texts)
    else:
        predictions, _ = evaluation.run_detector(evaluation.NerRuntime(name="regex_contextual_lexicon"), texts)
    other_id = "contextual" if detector_id == "regex" else "regex"
    alternatives = None
    if compare:
        if other_id == "regex":
            alternatives, _ = evaluation.run_regex_detector(texts)
        else:
            alternatives, _ = evaluation.run_detector(evaluation.NerRuntime(name="regex_contextual_lexicon"), texts)
        if len(alternatives) != len(rows):
            raise ValueError("Detector returned an incomplete comparison")
    results, cards = [], []
    for index, (row, spans) in enumerate(zip(rows, predictions, strict=True), 1):
        draft = drafts[index - 1] if drafts is not None else None
        result = _result(row, spans, policy_id, draft)
        masked = result["preview_text"]
        draft_html = ''
        if drafts is not None:
            marks = result["annotation_draft"]["marks"]
            draft_html = ('<h3>Your annotation draft</h3><p>' + html.escape(draft['status'])
                          + ' — scope: ' + html.escape(str(draft['scope'])) + '</p><pre>'
                          + html.escape(json.dumps(marks, indent=2)) + '</pre><p>Masked-character counts describe policy coverage '
                          'of your marks, not detector label accuracy. Unmarked text is not assumed safe.</p>')
        alternative_html, changed = '', False
        if alternatives is not None:
            other = _result(row, alternatives[index - 1], policy_id, draft)
            changed = result["predictions"] != other["predictions"] or masked != other["preview_text"]
            result["comparison"] = {"detector": other_id, "changed": changed,
                                    "masked_character_delta": other["masked_characters"] - result["masked_characters"],
                                    "result": other}
            alternative_html = (f'<h3>{other_id}: {len(other["predictions"])} predicted spans; '
                                f'{other["masked_characters"]} characters masked</h3><pre>'
                                + html.escape(other["preview_text"]) + '</pre><details><summary>Comparison evidence and draft coverage</summary><pre>'
                                + html.escape(json.dumps(result["comparison"], indent=2)) + '</pre></details>')
        results.append(result)
        cards.append((changed, f'<section><h2>Example {index}: {detector_id}; {len(spans)} predicted spans; {result["masked_characters"]} characters masked</h2>'
                     '<h3>Original</h3><pre>' + html.escape(row["text"]) + '</pre><h3>Policy preview</h3><pre>'
                     + html.escape(masked) + '</pre><details><summary>Predicted offsets and labels</summary><pre>'
                     + html.escape(json.dumps(result["predictions"], indent=2)) + '</pre></details>' + draft_html + alternative_html + '</section>'))
    receipt = {"schema_version": 1, "kind": "sample_diagnostic_preview",
               "sample_sha256": hashlib.sha256(raw).hexdigest(), "selection": sample.get("sample_method"),
               "detector": detectors[detector_id], "policy": policies[policy_id], "results": results,
               "accuracy": "NOT_MEASURED", "release_approval": "NOT_VERIFIED", "evaluation_eligible": False,
               "elapsed_seconds": perf_counter() - started,
               "timing_scope": "sample loading through predictions and rendering; excludes file publication and human inspection"}
    if annotation_ref:
        receipt["annotation_revision_sha256"] = annotation_ref
    command = ["pii-data-agent", "preview", "--sample", str(sample_path.resolve()),
               "--directory", str(directory.resolve() / "comparison"), "--detector", detector_id,
               "--policy", policy_id, "--compare", "--sample-sha256", digest]
    if annotations is not None:
        command.extend(["--annotations", str(annotations.resolve()), "--annotation-sha256", annotation_ref])
    comparison_intro = ''
    if compare:
        changed_count = sum(changed for changed, _ in cards)
        receipt["comparison_detector"] = detectors[other_id]
        receipt["changed_examples"] = changed_count
        comparison_intro = (f'<h2>{changed_count} of {len(rows)} examples changed</h2>'
                            '<p>Both baselines ran now on the same sample with the same masking policy. Changed examples appear first. '
                            'More masking is not necessarily better; this is not measured downstream training utility.</p>')
        if not changed_count:
            comparison_intro += '<p>No observed difference on these examples. Agreement does not establish correctness.</p>'
    if compare:
        next_action = ('<p>Inspect a disagreement: is the added detection sensitive, or useful text removed unnecessarily?</p>'
                       if changed_count else '<p>Inspect shared misses or unnecessary masking. Agreement may hide the same limitation in both baselines.</p>')
    else:
        next_action = ('<p>Compare the other baseline on these exact examples with the same policy:</p><pre>'
                       + html.escape(shlex.join(command)) + '</pre>')
    annotation_command = shlex.join([
        "pii-data-agent", "annotate", "--sample", str(sample_path.resolve()),
        "--directory", str(annotations.resolve() if annotations is not None else sample_path.resolve().parent / "annotations")])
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
            + comparison_intro + ''.join(card for _, card in sorted(cards, key=lambda item: not item[0]))
            + '<h2>Next decision</h2>' + next_action
            + '<p>Mark sensitive text you think a detector missed. This starts or resumes private annotation drafts; '
            'unmarked text remains unknown, not safe.</p><pre>' + html.escape(annotation_command) + '</pre><p>'
            'Do not label useful, unnecessarily masked text as sensitive; the current annotation UI does not save unwanted-masking observations. '
            'Use a representative, independently annotated, frozen split for performance claims—not these examples.</p></body></html>')
    directory.mkdir(mode=0o700, parents=True, exist_ok=False)
    _write_private(directory / "preview.json", json.dumps(receipt, indent=2))
    _write_private(directory / "review.html", page)
    return directory.resolve() / "review.html"
