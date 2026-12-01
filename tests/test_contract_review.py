from __future__ import annotations

import json
import subprocess

import pytest

from agent.contract_review import _extract_opencode_output, run_opencode_review
from agent.contract_types import Finding, overall_verdict
from agent.workload_evidence import canonical_json, sha256_text


def _finding(result: str, severity: str = "HIGH") -> Finding:
    return Finding(
        requirement_id="REQ-1",
        title="test",
        severity=severity,  # type: ignore[arg-type]
        result=result,  # type: ignore[arg-type]
        explanation="because",
        evidence=("bundle.path",),
        remediation="fix it",
        source_reference="prd.md:1",
    )


def test_evidence_hash_is_order_independent():
    left = {"b": 2, "a": {"x": 1}}
    right = {"a": {"x": 1}, "b": 2}
    assert canonical_json(left) == canonical_json(right)
    assert sha256_text(canonical_json(left)) == sha256_text(canonical_json(right))


def test_advisory_verdict_preserves_not_verified_and_critical_failure():
    assert overall_verdict([_finding("PASS")]) == "PASS"
    assert overall_verdict([_finding("NOT_VERIFIED")]) == "CONDITIONAL"
    assert overall_verdict([_finding("FAIL", "CRITICAL")]) == "FAIL"


def test_extract_opencode_json_lines():
    stdout = "\n".join(
        [
            json.dumps({"sessionID": "ses_123", "type": "step_start"}),
            json.dumps({"type": "text", "text": "final evidence review"}),
        ]
    )
    assert _extract_opencode_output(stdout) == ("ses_123", "final evidence review")


@pytest.mark.parametrize("bad_event", [
    {"type": "error", "error": {"message": "provider failure"}},
    {"type": "text", "sessionID": "other", "text": "another session"},
    ["invalid event"],
])
def test_partial_narrative_cannot_survive_invalid_stream(bad_event):
    stdout = json.dumps({"type": "text", "sessionID": "one", "text": "partial"}) + "\n" + json.dumps(bad_event)
    assert _extract_opencode_output(stdout)[1] == ""


def test_tool_output_is_not_narrative():
    stdout = json.dumps({"type": "tool_use", "part": {"type": "text", "text": "untrusted tool output"}})
    assert _extract_opencode_output(stdout)[1] == ""


def test_v2_text_parts_are_joined_in_order():
    stdout = "\n".join(json.dumps({"type": "text", "sessionID": "one", "part": {"type": "text", "text": text}})
                       for text in ("first", "second"))
    assert _extract_opencode_output(stdout) == ("one", "first\n\nsecond")


def test_missing_opencode_is_advisory(monkeypatch):
    monkeypatch.setattr("agent.contract_review.shutil.which", lambda _: None)
    status, session_id, narrative = run_opencode_review(
        "prd", "canonical", {"batch_id": "b"}, [_finding("PASS")]
    )
    assert status == "UNAVAILABLE"
    assert session_id is None
    assert "not installed" in narrative


def test_malformed_opencode_output_is_unavailable(monkeypatch):
    class Result:
        returncode = 0
        stdout = "not-json"
        stderr = ""

    monkeypatch.setattr("agent.contract_review.shutil.which", lambda _: "/bin/opencode")
    monkeypatch.setattr("agent.contract_review.subprocess.run", lambda *a, **k: Result())
    status, _, narrative = run_opencode_review(
        "rfc", "canonical", {"batch_id": "b"}, [_finding("PASS")]
    )
    assert status == "UNAVAILABLE"
    assert "no final narrative" in narrative


def test_opencode_timeout_is_advisory(monkeypatch):
    monkeypatch.setattr("agent.contract_review.shutil.which", lambda _: "/bin/opencode")

    def timeout(*args, **kwargs):
        raise subprocess.TimeoutExpired(cmd=args[0], timeout=kwargs["timeout"])

    monkeypatch.setattr("agent.contract_review.subprocess.run", timeout)
    status, session_id, narrative = run_opencode_review(
        "prd", "canonical", {"batch_id": "b"}, [_finding("PASS")]
    )
    assert status == "UNAVAILABLE"
    assert session_id is None
    assert "timed out" in narrative.lower()


def test_opencode_selects_explicit_contract_agent(monkeypatch):
    monkeypatch.setattr("agent.contract_review.shutil.which", lambda _: "/bin/opencode")

    def run(command, **kwargs):
        assert command[command.index("--agent") + 1] == "prd-contract"
        assert "--standalone" in command
        assert "--archived" in command
        return subprocess.CompletedProcess(command, 0, '{"type":"text","text":"review"}', "")

    monkeypatch.setattr("agent.contract_review.subprocess.run", run)
    assert run_opencode_review("prd", "canonical", {}, [_finding("PASS")])[0] == "COMPLETED"
