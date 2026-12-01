import json
from types import SimpleNamespace

import pytest

from agent import hall_monitor as monitor
from pii_workload.data_plane.artifacts import ArtifactStore


@pytest.fixture
def packet():
    return {"task": "Scoped patch", "elapsed_minutes": 31,
            "acceptance": {"tests": "NOT_VERIFIED", "scope": "PASS", "benchmark": "FAIL"},
            "evidence": {"test-log": "Tests not run"}}


@pytest.mark.parametrize("mode", ["success", "malformed", "foreign-citation", "error", "timeout", "missing"])
def test_monitor_preserves_inputs_and_advisory_controls(tmp_path, monkeypatch, packet, mode):
    store = ArtifactStore(tmp_path)
    monkeypatch.setattr(monitor.shutil, "which", lambda _: None if mode == "missing" else "/opencode")
    def run(command, **kwargs):
        assert command[command.index("--agent") + 1] == "hall-monitor"
        assert "--standalone" in command
        if mode == "timeout":
            raise monitor.subprocess.TimeoutExpired(command, 1)
        review = {"summary": "Tests unverified", "objections": [{"severity": "HIGH",
                  "evidence_refs": ["foreign" if mode == "foreign-citation" else "test-log"],
                  "explanation": "Tests not run", "resolution": "Run tests"}]}
        event = {"type": "text", "sessionID": "session-test", "part": {
            "type": "text", "text": "not json" if mode == "malformed" else json.dumps(review)}}
        stdout = json.dumps(event)
        if mode == "error":
            stdout += '\n{"type":"error","sessionID":"session-test"}'
        return SimpleNamespace(stdout=stdout, stderr="", returncode=0)
    monkeypatch.setattr(monitor.subprocess, "run", run)
    result = store.get(monitor.review_packet(packet, store))
    assert result["status"] == ("COMPLETED" if mode == "success" else "UNAVAILABLE")
    assert result["parent_takeover_required"] is True
    assert store.get(result["packet_sha256"]) == packet
    assert result["release_approval"] == "NOT_VERIFIED"
    assert result["authority"] == "ADVISORY"
    assert "prd.md" in store.get(result["contracts_sha256"])


def test_exact_half_does_not_trigger_takeover(tmp_path, monkeypatch, packet):
    monkeypatch.setattr(monitor.shutil, "which", lambda _: None)
    packet["acceptance"] = {"one": "PASS", "two": "NOT_VERIFIED"}
    store = ArtifactStore(tmp_path)
    assert store.get(monitor.review_packet(packet, store))["parent_takeover_required"] is False


@pytest.mark.parametrize("elapsed", [True, -1, "31", float("nan")])
def test_invalid_elapsed_rejected(packet, elapsed):
    packet["elapsed_minutes"] = elapsed
    with pytest.raises(ValueError):
        monitor.validate_packet(packet)
