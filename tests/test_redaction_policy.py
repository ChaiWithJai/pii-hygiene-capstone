"""Tests for the selected recall-first redaction policy."""

from ml.redaction_policy import redact_document


def test_no_hits_returns_no_spans():
    assert redact_document("A harmless sentence with no signals.", []) == []


def test_short_document_is_redacted_wholesale():
    text = "Email me at a@b.org."
    assert redact_document(text, [(12, 19)]) == [(0, len(text))]


def test_long_prose_uses_sentence_windows():
    text = (
        "Safe background sentence. " * 40
        + "Contact Alice at alice@example.org for details. "
        + "More safe text follows here."
    )
    start = text.index("alice@example.org")
    spans = redact_document(text, [(start, start + len("alice@example.org"))])
    masked = "".join(text[a:b] for a, b in spans)
    assert len(text) > 800
    assert "alice@example.org" in masked
    assert "Safe background" not in masked
    assert len(spans) == 1


def test_table_document_is_redacted_wholesale_even_when_long():
    text = "\n".join(
        f"| Field {index} | value {index} |" for index in range(60)
    )
    assert len(text) > 800
    assert redact_document(text, [(0, 5)]) == [(0, len(text))]


def test_cue_detection_alone_triggers_redaction():
    text = "My employment status is full-time."
    spans = redact_document(text, [])
    assert spans == [(0, len(text))]
