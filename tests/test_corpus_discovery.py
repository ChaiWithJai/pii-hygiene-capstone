import json

import pytest

from pii_workload.__main__ import main
from pii_workload.data_plane.discovery import discover, render_discovery


def test_transformed_longer_field_is_not_the_only_suggested_command(tmp_path, capsys):
    source = tmp_path / "openpii-shaped.jsonl"
    source.write_text(json.dumps({"source_text": "Hi Sam", "masked_text": "Hi [PERSON_1]"}) + '\n')
    assert main(["prepare", "--source", str(source)]) == 0
    output = capsys.readouterr().out
    assert "Name suggests transformed text" in output
    assert "name-based warning only" in output
    assert "ordering is not endorsement" in output
    assert "--text-field source_text" in output
    assert "--text-field masked_text" in output
    assert "Hi Sam" not in output
    assert sorted(p.name for p in tmp_path.iterdir()) == [source.name]


def test_token_arrays_require_explicit_exact_concatenation(tmp_path):
    source = tmp_path / "tokens.jsonl"
    source.write_text('\n'.join(json.dumps(row) for row in [
        {"tokens": ["Hi", ", ", "<NAME>", "\n", "sam@example.com"]},
        {"tokens": ["bad", 1]}, {"tokens": "not an array"}, {"tokens": []}]))
    original = source.read_bytes()
    report = discover(source)
    assert report["token_candidates"] == ["tokens"]
    assert "Template placeholders remain placeholders" in render_discovery(report)
    joined = discover(source, text_field="tokens", join_tokens=True)
    assert [r["text"] for r in joined["review_sample"]] == ["Hi, <NAME>\nsam@example.com"]
    assert joined["text_conversion"] == "concatenate_string_tokens_without_separator"
    target = tmp_path / "review"
    assert main(["prepare", "--source", str(source), "--text-field", "tokens", "--join-tokens",
                 "--directory", str(target), "--preview"]) == 0
    preview = json.loads((target / "regex-preview/preview.json").read_text())
    assert "sam@example.com" not in preview["results"][0]["preview_text"]
    assert "<NAME>" in preview["results"][0]["preview_text"]
    assert source.read_bytes() == original


def test_unlabeled_csv_first_value_without_contract(tmp_path, monkeypatch, capsys):
    import socket
    monkeypatch.setattr(socket, "create_connection", lambda *a, **k: pytest.fail("must remain offline"))
    source = tmp_path / "unfamiliar.csv"
    source.write_text('ticket,conversation\n1,private long message\n2,\n1,private long message\n')
    before = source.read_bytes()
    report = discover(source)
    assert report["records_scanned"] == 3
    assert report["duplicate_records"] == 1
    assert report["text_candidates"][0] == "conversation"
    assert report["fields"][1]["blank"] == 1
    assert report["annotation_quality"] == "NOT_VERIFIED"
    assert main(["prepare", "--source", str(source)]) == 0
    text = capsys.readouterr().out
    assert "labels are not needed" in text and "Next: confirm" in text
    assert "private long message" not in text
    assert source.read_bytes() == before
    assert sorted(p.name for p in tmp_path.iterdir()) == ["unfamiliar.csv"]


def test_jsonl_missingness_and_malformed_values(tmp_path):
    source = tmp_path / "data.jsonl"
    source.write_text('oops\n[]\n{"body":null}\n{}\n{"body":" "}\n{"body":"a message"}\n')
    report = discover(source)
    assert report["malformed_records"] == 2
    field = report["fields"][0]
    assert (field["absent"], field["null"], field["blank"], field["nonblank_strings"]) == (1, 1, 1, 1)
    assert "a message" not in json.dumps(report)


def test_sample_limit_does_not_claim_full_scan(tmp_path):
    source = tmp_path / "large.jsonl"
    source.write_text('{"body":"text"}\n' * 1002)
    report = discover(source)
    assert report["sample_limited"] and report["records_scanned"] == 1000
    assert "not the whole corpus" in render_discovery(report)


def test_multiline_csv_records_are_not_physical_lines(tmp_path):
    source = tmp_path / "multiline.csv"
    source.write_text('body\n"' + 'line\n' * 1005 + 'end"\n')
    report = discover(source)
    assert report["records_scanned"] == 1 and not report["sample_limited"]


@pytest.mark.parametrize("header", ["body,body", ",body"])
def test_ambiguous_csv_headers_are_not_silently_overwritten(tmp_path, header):
    source = tmp_path / "bad.csv"
    source.write_text(header + '\na,b\n')
    with pytest.raises(ValueError, match="nonempty and unique"):
        discover(source)


def test_no_text_and_unsafe_terminal_names(tmp_path):
    source = tmp_path / "numbers.jsonl"
    source.write_text('{"count":3}\n')
    assert "No nonblank top-level text" in render_discovery(discover(source))
    source.write_text(json.dumps({"\x1b[31m": "text"}) + '\n')
    assert '\x1b' not in render_discovery(discover(source))
