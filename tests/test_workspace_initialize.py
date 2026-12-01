import hashlib
import json
import stat

import pytest

from pii_workload.__main__ import main
from pii_workload.data_plane.artifacts import ArtifactStore
from pii_workload.workspace.initialize import collect_contract, copy_verified, initialize_workspace
from pii_workload.workspace.manifest import Workspace


@pytest.fixture
def inputs(tmp_path):
    source = tmp_path / "input.jsonl"
    source.write_text('{"key":"sensitive-id","body":"private text"}\n')
    contract = {"workspace_id": "own-corpus", "intended_use": "test only", "rights": "synthetic fixture",
                "fields": {"id": "key", "text": "body", "spans": "annotations"},
                "taxonomy": {"email": "Email address"},
                "risk": {"max_leakage_rate": 0.01, "max_utility_loss": 0.2, "max_quarantine_rate": 0.05}}
    return source, contract, tmp_path / "project"


def test_init_copies_profiles_and_stops(inputs, monkeypatch):
    import socket
    monkeypatch.setattr(socket, "create_connection", lambda *a, **k: pytest.fail("offline only"))
    source, contract, target = inputs
    original = source.read_bytes()
    result = initialize_workspace(target, source, contract, source_format="jsonl")
    workspace = Workspace.load(target / "workspace.json")
    assert source.read_bytes() == (target / "corpus.jsonl").read_bytes() == original
    assert result["source_sha256"] == hashlib.sha256(original).hexdigest()
    assert dict(workspace.risk) == contract["risk"]
    assert stat.S_IMODE(target.stat().st_mode) == 0o700
    assert stat.S_IMODE((target / "corpus.jsonl").stat().st_mode) == 0o600
    report = (target / "preparation.txt").read_text()
    assert "MISSING_SPANS" in report and "NOT_VERIFIED" in report
    assert "private text" not in report and "sensitive-id" not in report
    assert result["execution"] == "NOT_STARTED"
    store = ArtifactStore(target / ".pii/artifacts")
    assert store.get(result["preparation_sha256"])["kind"] == "corpus_preparation"
    assert json.loads((target / "initialization.json").read_text()) == result
    with pytest.raises(FileExistsError):
        initialize_workspace(target, source, contract, source_format="jsonl")
    assert source.read_bytes() == original


def test_invalid_decisions_create_no_workspace(inputs):
    source, contract, target = inputs
    contract["risk"]["max_leakage_rate"] = None
    with pytest.raises(ValueError, match="probabilities"):
        initialize_workspace(target, source, contract, source_format="jsonl")
    assert not target.exists()


def test_copy_rejects_symlinks_and_existing_targets(inputs):
    source, _, target = inputs
    target.symlink_to(source)
    with pytest.raises(ValueError, match="regular file"):
        copy_verified(target, source.parent / "copy")
    with pytest.raises(FileExistsError):
        copy_verified(source, target)


def test_copy_detects_changed_source(inputs, monkeypatch):
    from pii_workload.workspace import initialize
    source, _, target = inputs
    original_hash = initialize.file_hash
    calls = 0

    def changing_hash(path):
        nonlocal calls
        calls += 1
        return "0" * 64 if calls == 2 else original_hash(path)

    monkeypatch.setattr(initialize, "file_hash", changing_hash)
    with pytest.raises(ValueError, match="source changed"):
        copy_verified(source, target)


def test_init_cli(inputs, capsys):
    source, contract, target = inputs
    decisions = source.parent / "decisions.json"
    decisions.write_text(json.dumps(contract))
    assert main(["init", "--source", str(source), "--format", "jsonl", "--contract", str(decisions),
                 "--directory", str(target)]) == 0
    assert "Preparation report:" in capsys.readouterr().out


def test_guided_init_requires_confirmation_and_preserves_missing_labels(inputs, monkeypatch, capsys):
    source, contract, target = inputs
    answers = iter(["own-corpus", "test only", "synthetic fixture", "key", "body", "annotations",
                    "email", "Email address", "no", "nan", "2", "0.01", "0.2", "0.05", "CREATE"])
    monkeypatch.setattr("builtins.input", lambda _: next(answers))
    original = source.read_bytes()
    assert main(["init", "--source", str(source), "--format", "jsonl", "--directory", str(target),
                 "--interactive"]) == 0
    workspace = Workspace.load(target / "workspace.json")
    assert dict(workspace.risk) == contract["risk"]
    assert "MISSING_SPANS" in (target / "preparation.txt").read_text()
    assert source.read_bytes() == original
    assert "no source data copied yet" in capsys.readouterr().out


def test_guided_init_cancel_has_no_destination(inputs, monkeypatch):
    source, _, target = inputs
    monkeypatch.setattr("builtins.input", lambda _: ":q")
    with pytest.raises(SystemExit) as error:
        main(["init", "--source", str(source), "--format", "jsonl", "--directory", str(target), "--interactive"])
    assert error.value.code == 2
    assert not target.exists()


def test_guided_contract_never_accepts_unconfirmed_copy():
    answers = iter(["example", "research", "permission declared", "id", "text", "spans",
                    "email", "Email", "no", "0", "0", "0", "yes"])
    with pytest.raises(ValueError, match="not confirmed"):
        collect_contract(ask=lambda _: next(answers), emit=lambda _: None)
