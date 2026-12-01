import json
import shlex
import stat
from pathlib import Path

import pytest

from pii_workload.agent_plane.annotation import annotate, inspection_handoff, load_draft
from pii_workload.agent_plane.sample_review import prepare_sample


def sample(tmp_path):
    source = tmp_path / "corpus.jsonl"
    source.write_text(json.dumps({"body": "é a@b.org a@b.org"}) + "\n")
    prepare_sample(source, "body", tmp_path / "review")
    return source, tmp_path / "review/sample.json", tmp_path / "notes"


def run(path, directory, answers):
    answers = iter(answers)
    return annotate(path, directory, ask=lambda _: next(answers), emit=lambda _: None)


def test_annotation_handoff_executes_pinned_comparison_without_mutating_drafts(tmp_path):
    from pii_workload.__main__ import main

    source, path, directory = sample(tmp_path)
    run(path, directory, ["mark", "a@b.org", "2", "EMAIL", "uncertain"])
    before = {p.name: p.read_bytes() for p in directory.iterdir()}
    source_before = source.read_bytes()
    handoff = inspection_handoff(path, directory)
    command = next(line for line in handoff.splitlines() if line.startswith("pii-data-agent "))
    args = shlex.split(command)[1:]
    assert main(args) == 0
    report_dir = Path(args[args.index("--directory") + 1])
    receipt = json.loads((report_dir / "preview.json").read_text())
    assert receipt["results"][0]["annotation_draft"]["status"] == "UNCERTAIN"
    assert receipt["accuracy"] == "NOT_MEASURED"
    assert receipt["evaluation_eligible"] is False
    assert before == {p.name: p.read_bytes() for p in directory.iterdir()}
    assert source.read_bytes() == source_before
    second = inspection_handoff(path, directory)
    assert second != handoff  # A new destination, never overwrite the prior report.
    fresh_args = shlex.split(next(line for line in second.splitlines()
                                 if line.startswith("pii-data-agent ")))[1:]
    run(path, directory, ["done", "email addresses"])
    with pytest.raises(SystemExit) as stopped:
        main(fresh_args)
    assert stopped.value.code == 2  # Old handoff cannot silently inspect newer marks.


@pytest.mark.parametrize("mutation", ["kind", "schema", "record_number", "scope"])
def test_malformed_saved_draft_is_rejected_read_only(tmp_path, mutation):
    _, path, directory = sample(tmp_path)
    run(path, directory, ["q"])
    revision = directory / "revision-000000.json"
    value = json.loads(revision.read_text())
    if mutation == "kind":
        value["kind"] = "evaluation"
    elif mutation == "schema":
        value["schema_version"] = True
    elif mutation == "record_number":
        value["records"][0]["record_number"] = 99
    else:
        del value["records"][0]["scope"]
    revision.write_text(json.dumps(value))
    before = revision.read_bytes()
    with pytest.raises(ValueError):
        load_draft(path, directory)
    assert revision.read_bytes() == before
    assert len(list(directory.iterdir())) == 1


def test_mark_quit_resume_unicode_and_private_revisions(tmp_path):
    source, path, directory = sample(tmp_path)
    before = source.read_bytes()
    state = run(path, directory, ["mark", "a@b.org", "2", "EMAIL", "q"])
    assert state["records"][0]["spans"] == [{"start": 2, "end": 9, "label": "EMAIL"}]
    state = run(path, directory, ["done", "email addresses"])
    assert state["records"][0]["status"] == "REVIEWED"
    assert state["evaluation_eligible"] is False
    assert source.read_bytes() == before
    revisions = sorted(directory.glob("revision-*.json"))
    assert len(revisions) == 3
    assert all(stat.S_IMODE(p.stat().st_mode) == 0o600 for p in revisions)
    assert all("a@b.org" not in p.read_text() for p in revisions)


def test_empty_skip_uncertain_and_explicit_negative(tmp_path):
    _, path, directory = sample(tmp_path)
    state = run(path, directory, ["", "done", "skip"])
    assert state["records"][0]["status"] == "NOT_REVIEWED"
    state = run(path, directory, ["uncertain"])
    assert state["records"][0]["status"] == "UNCERTAIN"
    state = run(path, directory, ["none", "", "none", "government identifiers only"])
    assert state["records"][0]["status"] == "REVIEWED"
    assert state["records"][0]["spans"] == []
    assert not state["evaluation_eligible"]


def test_changed_sample_and_ambiguous_match_do_not_overwrite(tmp_path):
    _, path, directory = sample(tmp_path)
    state = run(path, directory, ["mark", "a@b.org", "99", "q"])
    assert state["records"][0]["spans"] == []
    before = {p.name: p.read_bytes() for p in directory.iterdir()}
    path.write_text(path.read_text() + " ")
    with pytest.raises(ValueError, match="another sample"):
        run(path, directory, [])
    assert before == {p.name: p.read_bytes() for p in directory.iterdir()}


def test_interrupt_preserves_last_saved_mark(tmp_path):
    _, path, directory = sample(tmp_path)
    answers = iter(["mark", "é", "NAME"])
    def ask(_):
        try:
            return next(answers)
        except StopIteration:
            raise EOFError from None
    annotate(path, directory, ask=ask, emit=lambda _: None)
    assert run(path, directory, ["q"])["records"][0]["status"] == "IN_PROGRESS"


def test_reopen_and_undo_preserve_prior_review(tmp_path):
    _, path, directory = sample(tmp_path)
    run(path, directory, ["mark", "é", "NAME", "done", "names"])
    old = {p.name: p.read_bytes() for p in directory.iterdir()}
    state = run(path, directory, ["reopen", "undo", "q"])
    assert state["records"][0]["status"] == "IN_PROGRESS"
    assert state["records"][0]["scope"] is None
    assert state["records"][0]["spans"] == []
    assert all((directory / name).read_bytes() == value for name, value in old.items())


def test_invalid_sample_shape_is_concise(tmp_path):
    path = tmp_path / "sample.json"
    path.write_text("[]")
    with pytest.raises(ValueError, match="sample object"):
        run(path, tmp_path / "drafts", [])


def test_terminal_controls_are_not_executed(tmp_path):
    source = tmp_path / "corpus.jsonl"
    source.write_text(json.dumps({"body": "hello\u001b[2Jworld"}))
    prepare_sample(source, "body", tmp_path / "review")
    output = []
    annotate(tmp_path / "review/sample.json", tmp_path / "notes", ask=lambda _: "q", emit=output.append)
    assert "\u001b" not in "\n".join(output)
    assert "\\x1b" in "\n".join(output)


def test_failed_revision_publication_preserves_resumable_history(tmp_path, monkeypatch):
    import os
    _, path, directory = sample(tmp_path)
    run(path, directory, ["q"])
    before = (directory / "revision-000000.json").read_bytes()
    original_link = os.link
    def fail_publish(source, target):
        raise OSError("simulated publication failure")
    monkeypatch.setattr(os, "link", fail_publish)
    with pytest.raises(OSError, match="publication failure"):
        run(path, directory, ["uncertain"])
    assert (directory / "revision-000000.json").read_bytes() == before
    assert not (directory / "revision-000001.json").exists()
    assert not list(directory.glob(".pending-*"))
    monkeypatch.setattr(os, "link", original_link)
    assert run(path, directory, ["q"])["records"][0]["status"] == "NOT_REVIEWED"
