"""Private human-readable inspection, not annotation or release authorization."""

import html
import json
import os
import shlex
import tempfile
from pathlib import Path

from pii_workload.data_plane.discovery import discover


def _write_private(path, content):
    """Publish complete private bytes atomically, never replacing a prior file."""
    descriptor, pending = tempfile.mkstemp(dir=path.parent, prefix=".pending-")
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(content.encode("utf-8"))
            stream.flush()
            os.fsync(stream.fileno())
        os.link(pending, path)
        directory_fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)
    finally:
        Path(pending).unlink(missing_ok=True)


def prepare_sample(source, text_field, directory, *, join_tokens=False, with_preview=False):
    report = discover(source, text_field=text_field, join_tokens=join_tokens)
    if not report["review_sample"]:
        raise ValueError("Selected field contains no nonblank strings in this scan; choose another field.")
    directory.mkdir(mode=0o700, parents=True, exist_ok=False)
    measurements = {key: report[key] for key in ("records_scanned", "malformed_records", "duplicate_records", "sample_limited")}
    measurements["selected_field"] = next(field for field in report["fields"] if field["name"] == text_field)
    cards = []
    continuation = shlex.join(["pii-data-agent", "annotate", "--sample", str(directory.resolve() / "sample.json"),
                               "--directory", str(directory.resolve() / "annotations")])
    preview = shlex.join(["pii-data-agent", "preview", "--sample", str(directory.resolve() / "sample.json"),
                          "--detector", "regex", "--policy", "mask_detected_spans",
                          "--directory", str(directory.resolve() / "regex-preview")])
    _write_private(directory / "sample.json", json.dumps(report, indent=2))
    if with_preview:
        from pii_workload.agent_plane.preview import preview_sample
        preview_sample(directory / "sample.json", directory / "regex-preview", "regex", "mask_detected_spans")
    preview_guidance = (
        '<h2>Next: inspect your masking preview</h2><p><a href="regex-preview/review.html">Open the completed local preview</a>. '
        'Compare original and masked text; no annotations were needed and no accuracy was measured.</p>'
        if with_preview else
        '<h2>Next: see what gets masked</h2><p>Once you confirm the text field, run this command. '
        'No annotations are needed. It previews a local regex detector and span masking on these examples only; '
        'it measures no accuracy and does not approve the corpus.</p><pre>' + html.escape(preview) + '</pre>'
    )
    for item in report["review_sample"]:
        text = item["text"]
        excerpt = text[:4000]
        note = " — excerpt truncated; full text in sample.json" if len(text) > 4000 else ""
        cards.append(f"<section><h2>Record {item['record_number']}{note}</h2>"
                     f"<pre>{html.escape(excerpt)}</pre><p>Annotation status: NOT_REVIEWED</p></section>")
    page = (
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; style-src \'unsafe-inline\'; base-uri \'none\'; form-action \'none\'">'
        '<title>Review your corpus</title><style>body{font:17px system-ui;max-width:850px;margin:3rem auto;padding:0 1rem;line-height:1.6}'
        'section{border-top:1px solid #ccc;margin-top:2rem}pre{white-space:pre-wrap;overflow-wrap:anywhere;font:inherit;background:#f3f4f6;padding:1rem}'
        'h1,h2{line-height:1.2}small{color:#444}</style></head><body>'
        '<h1>Review your training text</h1>'
        '<p><strong>Private local sample: may contain sensitive data. Do not publish this folder.</strong></p>'
        f'<p>Selected field: <strong>{html.escape(text_field)}</strong>. '
        f'{len(report["review_sample"])} distinct examples from {report["records_scanned"]} scanned records.</p>'
        '<p>Length-diverse examples, not random or an evaluation set. Check whether these are the texts you intended.</p>'
        + ('<p>Text was formed by concatenating string tokens without separators. Placeholders remain unchanged; '
           'labels and annotation offsets were not inferred.</p>' if join_tokens else '')
        + preview_guidance
        + ''.join(cards)
        +
        '<h2>What to decide</h2><ol><li>Does this field contain the intended training text, rather than identifiers or metadata?</li>'
        '<li>Which sensitive information would need annotation or removal for your intended use?</li>'
        '<li>Do blanks, repeated templates or formatting problems require a separate preparation step?</li></ol>'
        '<p>If the field is wrong, repeat preparation with a different field and a new output directory. '
        'If it is right, use these examples to define annotation needs before measuring detector quality. '
        'This page does not save decisions or create labels.</p>'
        '<h2>Optional: annotate after inspecting the preview</h2><p>If you spot sensitive text the detector missed, '
        'run this locally to mark sensitive text and save resumable drafts. '
        'Unknowns stay unknown; nothing is exported for evaluation.</p><pre>' + html.escape(continuation) + '</pre>'
        + '<details><summary>Measured first look</summary><pre>' + html.escape(json.dumps(measurements, indent=2)) + '</pre></details>'
        '<p>No source rows were changed. Any preview uses only the local built-in detector, not a downloaded model. '
        'Training suitability and release approval remain unverified.</p></body></html>'
    )
    _write_private(directory / "review.html", page)
    return directory.resolve() / "review.html"
