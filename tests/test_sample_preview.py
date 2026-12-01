import hashlib
import html
import io
import json
import re
import shlex
import stat

import pytest

from pii_workload.__main__ import main
from pii_workload.agent_plane.annotation import annotate
from pii_workload.agent_plane.preview import preview_sample
from pii_workload.agent_plane.sample_review import prepare_sample


def test_preview_followup_compares_same_sample_and_policy(tmp_path, monkeypatch):
    source = tmp_path / "corpus.jsonl"
    source.write_text('\n'.join(json.dumps({"body": text}) for text in
                               ["Email sam@example.com", "My name is Rowan Example <script>"]))
    original = source.read_bytes()
    prepare_sample(source, "body", tmp_path / "sample")
    sample = tmp_path / "sample/sample.json"
    first = preview_sample(sample, tmp_path / "first", "regex", "mask_detected_spans")
    prior = first.read_bytes()
    command = next(html.unescape(block) for block in re.findall(r"<pre>(.*?)</pre>", first.read_text(), re.S)
                   if "--compare" in block)
    assert main(shlex.split(command)[1:]) == 0
    receipt = json.loads((tmp_path / "first/comparison/preview.json").read_text())
    assert receipt["sample_sha256"] == hashlib.sha256(sample.read_bytes()).hexdigest()
    assert receipt["changed_examples"] == 1
    assert receipt["policy"]["id"] == "mask_detected_spans"
    assert receipt["comparison_detector"]["id"] == "contextual"
    assert receipt["accuracy"] == "NOT_MEASURED" and not receipt["evaluation_eligible"]
    page = (tmp_path / "first/comparison/review.html").read_text()
    assert page.index("Example 2:") < page.index("Example 1:")
    assert "&lt;script&gt;" in page and "<script>" not in page
    assert source.read_bytes() == original and first.read_bytes() == prior
    annotation_command = next(html.unescape(block) for block in re.findall(r"<pre>(.*?)</pre>", page, re.S)
                              if "pii-data-agent annotate" in block)
    monkeypatch.setattr("sys.stdin", io.StringIO("uncertain\nuncertain\n"))
    assert main(shlex.split(annotation_command)[1:]) == 0
    history = sample.parent / "annotations"
    assert list(history.glob("revision-*.json"))
    with pytest.raises(SystemExit):
        main(shlex.split(command)[1:])  # never overwrite a comparison


def test_comparison_no_difference_and_changed_sample_rejected(tmp_path):
    source = tmp_path / "corpus.jsonl"
    source.write_text('{"body":"sam@example.com"}')
    prepare_sample(source, "body", tmp_path / "sample")
    sample = tmp_path / "sample/sample.json"
    page = preview_sample(sample, tmp_path / "comparison", "contextual", "mask_flagged_document", compare=True)
    assert "No observed difference" in page.read_text()
    assert "Inspect a disagreement" not in page.read_text()
    assert "Inspect shared misses" in page.read_text()
    assert json.loads((page.parent / "preview.json").read_text())["changed_examples"] == 0
    with pytest.raises(ValueError, match="Sample changed"):
        preview_sample(sample, tmp_path / "bad", "regex", "mask_detected_spans", compare=True, sample_sha256="wrong")
    assert not (tmp_path / "bad").exists()


def test_comparison_pins_drafts_and_preserves_unknown(tmp_path):
    source = tmp_path / "corpus.jsonl"
    source.write_text('{"body":"My name is Rowan Example"}')
    prepare_sample(source, "body", tmp_path / "sample")
    sample, history = tmp_path / "sample/sample.json", tmp_path / "annotations"
    annotate(sample, history, ask=lambda _: "uncertain", emit=lambda _: None)
    before = {p.name: p.read_bytes() for p in history.iterdir()}
    revision = hashlib.sha256(before[sorted(before)[-1]]).hexdigest()
    page = preview_sample(sample, tmp_path / "comparison", "regex", "mask_detected_spans",
                          compare=True, annotations=history, annotation_sha256=revision)
    receipt = json.loads((page.parent / "preview.json").read_text())
    row = receipt["results"][0]
    assert row["annotation_draft"] == row["comparison"]["result"]["annotation_draft"]
    assert row["annotation_draft"]["status"] == "UNCERTAIN"
    assert before == {p.name: p.read_bytes() for p in history.iterdir()}
    assert html.escape(str(history.resolve())) in page.read_text()
    with pytest.raises(ValueError, match="Annotation revision changed"):
        preview_sample(sample, tmp_path / "bad", "regex", "mask_detected_spans",
                       annotations=history, compare=True, annotation_sha256="wrong")
    assert not (tmp_path / "bad").exists()


def test_preview_consumes_verified_drafts_without_scoring_or_mutating(tmp_path):
    source = tmp_path / "corpus.jsonl"
    source.write_text(json.dumps({"body": "Mira: sam@example.com"}))
    prepare_sample(source, "body", tmp_path / "sample")
    sample = tmp_path / "sample/sample.json"
    history = tmp_path / "annotations"
    answers = iter(["mark", "Mira", "PERSON", "mark", "sam@example.com", "EMAIL", "done", "<names and emails>"])
    annotate(sample, history, ask=lambda _: next(answers), emit=lambda _: None)
    before = {p.name: p.read_bytes() for p in history.iterdir()}
    preview_sample(sample, tmp_path / "preview", "regex", "mask_detected_spans", annotations=history)
    receipt = json.loads((tmp_path / "preview/preview.json").read_text())
    draft = receipt["results"][0]["annotation_draft"]
    assert draft["status"] == "REVIEWED"
    assert [m["masked_characters"] for m in draft["marks"]] == [0, len("sam@example.com")]
    assert receipt["accuracy"] == "NOT_MEASURED" and receipt["evaluation_eligible"] is False
    assert receipt["annotation_revision_sha256"] == hashlib.sha256(before[sorted(before)[-1]]).hexdigest()
    assert before == {p.name: p.read_bytes() for p in history.iterdir()}
    assert "&lt;names and emails&gt;" in (tmp_path / "preview/review.html").read_text()
    missing = tmp_path / "missing-history"
    with pytest.raises(ValueError, match="does not exist"):
        preview_sample(sample, tmp_path / "failed", "regex", "mask_detected_spans", annotations=missing)
    assert not missing.exists() and not (tmp_path / "failed").exists()


def test_preview_keeps_uncertain_annotations_unknown(tmp_path):
    source = tmp_path / "corpus.jsonl"
    source.write_text('{"body":"Mira"}')
    prepare_sample(source, "body", tmp_path / "sample")
    sample, history = tmp_path / "sample/sample.json", tmp_path / "annotations"
    annotate(sample, history, ask=lambda _: "uncertain", emit=lambda _: None)
    preview_sample(sample, tmp_path / "preview", "regex", "mask_detected_spans", annotations=history)
    receipt = json.loads((tmp_path / "preview/preview.json").read_text())
    assert receipt["results"][0]["annotation_draft"] == {"status": "UNCERTAIN", "scope": None, "marks": []}
    assert receipt["accuracy"] == "NOT_MEASURED"


def test_csv_first_action_runs_preview_without_annotation(tmp_path):
    source = tmp_path / "unlabeled.csv"
    source.write_text('body\n"Email sam@example.com about lunch with Mira."\n')
    original = source.read_bytes()
    page_path = prepare_sample(source, "body", tmp_path / "private sample")
    page = page_path.read_text()
    command = next(html.unescape(block) for block in re.findall(r"<pre>(.*?)</pre>", page, re.S)
                   if "pii-data-agent preview" in block)
    assert main(shlex.split(command)[1:]) == 0
    receipt = json.loads((page_path.parent / "regex-preview/preview.json").read_text())
    assert "sam@example.com" not in receipt["results"][0]["preview_text"]
    assert "Mira" in receipt["results"][0]["preview_text"]  # visible limitation, not measured recall
    assert receipt["accuracy"] == "NOT_MEASURED"
    assert not (page_path.parent / "annotations").exists()
    assert source.read_bytes() == original


def test_prepare_preview_combines_confirmed_sample_and_masking(tmp_path, capsys):
    source = tmp_path / "corpus.csv"
    source.write_text('body\n"Contact sam@example.com"\n')
    original = source.read_bytes()
    target = tmp_path / "review"
    args = ["prepare", "--source", str(source), "--text-field", "body", "--directory", str(target), "--preview"]
    assert main(args) == 0
    assert (target / "regex-preview/review.html").exists()
    sample_page = (target / "review.html").read_text()
    assert 'href="regex-preview/review.html"' in sample_page
    assert "pii-data-agent preview" not in sample_page
    assert "Accuracy NOT_MEASURED" in capsys.readouterr().out
    assert source.read_bytes() == original
    with pytest.raises(SystemExit) as error:
        main(args)
    assert error.value.code == 2


@pytest.mark.parametrize("args", [
    ["prepare", "--source", "missing.csv", "--preview"],
    ["demo", "--directory", "unused", "--preview"],
])
def test_prepare_preview_requires_explicit_source_field_and_destination(args):
    with pytest.raises(SystemExit) as error:
        main(args)
    assert error.value.code == 2


@pytest.mark.parametrize("detector", ["regex", "contextual"])
@pytest.mark.parametrize("policy", ["mask_detected_spans", "mask_flagged_document"])
def test_inspection_to_bounded_preview_without_labels(tmp_path, monkeypatch, detector, policy):
    import socket
    monkeypatch.setattr(socket, "create_connection", lambda *a, **k: pytest.fail("must remain offline"))
    source = tmp_path / "corpus.jsonl"
    text = 'Contact user@example.com. <script>alert(1)</script>'
    source.write_text(json.dumps({"body": text}))
    before = source.read_bytes()
    prepare_sample(source, "body", tmp_path / "sample")
    guidance = (tmp_path / "sample/review.html").read_text()
    assert guidance.index("pii-data-agent preview") < guidance.index("pii-data-agent annotate")
    assert "No annotations are needed" in guidance
    sample = tmp_path / "sample/sample.json"
    target = tmp_path / "preview"
    assert main(["preview", "--sample", str(sample), "--directory", str(target),
                 "--detector", detector, "--policy", policy]) == 0
    receipt = json.loads((target / "preview.json").read_text())
    row = receipt["results"][0]
    assert row["predictions"]
    assert "user@example.com" not in row["preview_text"]
    if policy == "mask_flagged_document":
        assert row["preview_text"] == "█" * len(text)
    else:
        assert row["preview_text"].startswith("Contact ")
    assert receipt["sample_sha256"] == hashlib.sha256(sample.read_bytes()).hexdigest()
    assert receipt["accuracy"] == "NOT_MEASURED" and receipt["evaluation_eligible"] is False
    assert source.read_bytes() == before
    page = (target / "review.html").read_text()
    assert "<script>" not in page and "&lt;script&gt;" in page
    assert "does not save unwanted-masking observations" in page
    assert "Prior annotation drafts are not compared" in page
    assert stat.S_IMODE((target / "preview.json").stat().st_mode) == 0o600
    with pytest.raises(FileExistsError):
        preview_sample(sample, target, detector, policy)


def test_preview_rejects_changed_text_and_unsupported_detector(tmp_path):
    source = tmp_path / "corpus.jsonl"
    source.write_text('{"body":"hello"}')
    prepare_sample(source, "body", tmp_path / "sample")
    sample = tmp_path / "sample/sample.json"
    target = tmp_path / "preview"
    with pytest.raises(ValueError, match="built-in"):
        preview_sample(sample, target, "download-model", "mask_detected_spans")
    value = json.loads(sample.read_text())
    value["review_sample"][0]["text"] = "changed"
    sample.write_text(json.dumps(value))
    with pytest.raises(ValueError, match="identity mismatch"):
        preview_sample(sample, target, "regex", "mask_detected_spans")
    assert not target.exists()
