"""Tests for the cue-based quasi-identifier detector and span expansion."""

from ml.cue_detector import cue_spans
from ml.redaction_arbitrage import expand


def masked(text):
    return [text[start:end] for start, end in cue_spans(text)]


def test_prose_cues_extract_only_values():
    text = (
        "My employment status is full-time. I am a plasterer or stucco mason. "
        "I have a bachelor's degree and speak English."
    )
    values = masked(text)
    assert "full-time" in values
    assert "plasterer or stucco mason" in values
    assert "bachelor's degree" in values
    assert "English" in values


def test_table_rows_with_sensitive_fields_are_masked():
    text = "| Occupation | credit counselor |\n| Email | a@b.org |\n| Notes | none |\n"
    spans = cue_spans(text)
    covered = {text[start:end] for start, end in spans}
    assert any("credit counselor" in line for line in covered)
    assert not any("Notes" in line for line in covered)


def test_company_suffix_and_title():
    values = masked("She works for BioSciences Innovations Ltd. and reports to Dr. Chen.")
    assert "BioSciences Innovations Ltd." in values
    assert "Dr" in values


def test_expansion_modes():
    text = "Call (415) 555-0199 now."
    start, end = expand(text, 5, 19, "word")
    assert text[start:end] == "(415) 555-0199"
    assert expand(text, 5, 19, "sentence") == (0, 23)
    assert expand(text, 5, 19, "window4") == (1, 23)
