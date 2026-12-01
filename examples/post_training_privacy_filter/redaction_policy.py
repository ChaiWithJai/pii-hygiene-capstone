"""Production redaction policy selected by the PII strategy benchmark.

The policy is recall-first:
- A document is redacted only when the detector union or the cue detector fires.
- Short documents and form/table documents are redacted wholesale, because a
  single missed field leaks the whole record and these documents carry little
  text that is safe to retain.
- Longer prose keeps its structure: each hit is widened to its sentence plus a
  small margin, so adjacent fields and boundary errors are covered.

Measured on an untouched template-hash holdout (1,181 PII documents from
OpenPII, Nemotron-PII and instantiated SPY): 98.4% of documents fully clean,
99.7% of annotated spans removed, 74% of unannotated characters also masked.
"""

from examples.post_training_privacy_filter.cue_detector import cue_spans, merge
from examples.post_training_privacy_filter.redaction_arbitrage import expand, table_like

SHORT_LIMIT = 800
MARGIN = 8


def candidate_spans(text, model_spans=()):
    """Union of model predictions and deterministic cue matches."""
    return merge(list(model_spans) + cue_spans(text))


def redact_document(text, model_spans=(), short_limit=SHORT_LIMIT):
    """Return merged (start, end) character spans to mask for one document."""
    hits = candidate_spans(text, model_spans)
    if not hits:
        return []
    if table_like(text) or len(text) <= short_limit:
        return [(0, len(text))]
    mode = f"sentence{MARGIN}"
    return merge([expand(text, start, end, mode) for start, end in hits])


def mask_text(text, model_spans=(), short_limit=SHORT_LIMIT, marker="[REDACTED]"):
    """Return the text with every redacted span replaced by ``marker``."""
    parts, cursor = [], 0
    for start, end in redact_document(text, model_spans, short_limit):
        parts.extend((text[cursor:start], marker))
        cursor = end
    parts.append(text[cursor:])
    return "".join(parts)
