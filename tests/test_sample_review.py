import json
import shlex
import stat

import pytest

from pii_workload.__main__ import main
from pii_workload.agent_plane.sample_review import prepare_sample
from pii_workload.data_plane.discovery import discover


def test_first_look_command_continues_to_private_sample(tmp_path, capsys, monkeypatch):
    import socket
    monkeypatch.setattr(socket, "create_connection", lambda *a, **k: pytest.fail("offline only"))
    monkeypatch.chdir(tmp_path)
    source = tmp_path / "support cases.jsonl"
    source.write_text('\n'.join(json.dumps({"strange field": "message " + "x" * i}) for i in range(30)) + '\n')
    before = source.read_bytes()
    assert main(["prepare", "--source", str(source)]) == 0
    output = capsys.readouterr().out
    command = next(line for line in output.splitlines() if line.startswith("pii-data-agent prepare"))
    assert main(shlex.split(command)[1:]) == 0
    assert "Open your private review sample:" in capsys.readouterr().out
    folder = tmp_path / "corpus-review"
    assert stat.S_IMODE(folder.stat().st_mode) == 0o700
    assert stat.S_IMODE((folder / "sample.json").stat().st_mode) == 0o600
    sample = json.loads((folder / "sample.json").read_text())
    assert len(sample["review_sample"]) == 12
    assert all(row["annotation_status"] == "NOT_REVIEWED" for row in sample["review_sample"])
    assert source.read_bytes() == before
    assert "What to decide" in (folder / "review.html").read_text()
    with pytest.raises(FileExistsError):
        prepare_sample(source, "strange field", folder)


def test_samples_are_opt_in_deduplicated_and_inert_html(tmp_path):
    source = tmp_path / "data.jsonl"
    malicious = '<script>alert(1)</script><img src="https://example.com/tracker">'
    source.write_text('\n'.join(json.dumps({"body": text}) for text in (malicious, malicious, "", None)) + '\n')
    assert "review_sample" not in discover(source)
    report = discover(source, text_field="body")
    assert len(report["review_sample"]) == 1
    folder = tmp_path / "review"
    page = prepare_sample(source, "body", folder).read_text()
    assert malicious not in page and "&lt;script&gt;" in page
    assert "default-src 'none'" in page
    assert "not random" in page and "does not save decisions" in page
    assert json.loads((folder / "sample.json").read_text())["review_sample"][0]["text"] == malicious


@pytest.mark.parametrize("field", ["unknown", "empty"])
def test_bad_field_does_not_create_review_directory(tmp_path, field):
    source = tmp_path / "data.jsonl"
    source.write_text('{"empty":null}\n')
    target = tmp_path / "review"
    with pytest.raises(ValueError):
        prepare_sample(source, field, target)
    assert not target.exists()


def test_private_publication_never_overwrites_and_uses_utf8(tmp_path):
    from pii_workload.agent_plane.sample_review import _write_private
    path = tmp_path / "revision.json"
    _write_private(path, "é")
    assert path.read_bytes() == "é".encode()
    with pytest.raises(FileExistsError):
        _write_private(path, "replacement")
    assert path.read_bytes() == "é".encode()
    assert not list(tmp_path.glob(".pending-*"))
