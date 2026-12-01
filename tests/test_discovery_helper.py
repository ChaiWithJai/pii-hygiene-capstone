import io
import json

import pytest

from pii_workload.__main__ import main
from pii_workload.agent_plane import discovery_helper as helper
from pii_workload.data_plane.discovery import discover


@pytest.fixture
def corpus(tmp_path):
    path = tmp_path / "private-source.jsonl"
    path.write_text('{"private_field":"secret@example.com"}\nnot json\n')
    return path


def stub(monkeypatch, payload):
    captured = []

    class Opener:
        def open(self, request, timeout):
            captured.append(json.loads(request.data))
            assert timeout == 15
            if isinstance(payload, Exception):
                raise payload
            return io.BytesIO(json.dumps(payload).encode())

    monkeypatch.setattr(helper, "build_opener", lambda *args: Opener())
    return captured


def response(content='{"choice":"confirm_text"}', finish="stop"):
    return {"id": "test-session", "choices": [{"finish_reason": finish, "message": {"content": content}}]}


def test_helper_receives_only_aggregates_even_with_raw_sample(corpus, monkeypatch):
    sent = stub(monkeypatch, response())
    report = discover(corpus, text_field="private_field")
    receipt = helper.suggest_next(report, endpoint="http://127.0.0.1:8192/v1/chat/completions", model="local")
    wire = json.dumps(sent)
    assert all(value not in wire for value in ("private_field", "secret@example.com", str(corpus)))
    assert receipt["status"] == "SUGGESTED" and receipt["selection"] == "confirm_text"
    assert "inspect_malformed" in receipt["choices"]
    assert receipt["reported_id"] == "test-session"


@pytest.mark.parametrize("payload", [response("not JSON"), response('{"choice":"delete"}'),
                                     response(finish="length"), response("x" * 65537),
                                     {"choices": [{"finish_reason": "stop", "message": {
                                         "content": '{"choice":"confirm_text"}', "tool_calls": [{"name": "write"}]}}]},
                                     {}, TimeoutError("private error")])
def test_unavailable_preserves_deterministic_evidence(corpus, monkeypatch, payload):
    stub(monkeypatch, payload)
    receipt = helper.suggest_next(discover(corpus), endpoint="http://127.0.0.1:8192/v1/chat/completions", model="local")
    assert receipt["status"] == "UNAVAILABLE" and receipt["selection"] is None
    assert receipt["aggregate"]["malformed_records"] == 1
    assert "private error" not in json.dumps(receipt)


@pytest.mark.parametrize("endpoint", ["http://localhost:8192/v1/chat/completions", "https://example.com/v1/chat/completions",
                                     "http://127.0.0.1/v1/chat/completions?key=x"])
def test_endpoint_rejected_before_request(corpus, endpoint, monkeypatch):
    sent = stub(monkeypatch, response())
    with pytest.raises(ValueError, match="loopback"):
        helper.suggest_next(discover(corpus), endpoint=endpoint, model="local")
    assert not sent


def test_cli_keeps_warnings_and_persists_receipt(corpus, tmp_path, monkeypatch, capsys):
    stub(monkeypatch, response())
    target = tmp_path / "helper.json"
    before = corpus.read_bytes()
    args = ["prepare", "--source", str(corpus), "--endpoint", "http://127.0.0.1:8192/v1/chat/completions",
            "--model", "local", "--helper-report", str(target)]
    assert main(args) == 0
    output = capsys.readouterr().out
    assert "1 malformed records" in output and "not a verified priority" in output
    assert "no data sent to a model" not in output
    assert json.loads(target.read_text())["execution"] == "NOT_STARTED"
    assert corpus.read_bytes() == before
    with pytest.raises(SystemExit):
        main(args)
