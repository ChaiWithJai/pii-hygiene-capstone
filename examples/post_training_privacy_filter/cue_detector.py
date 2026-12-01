"""Deterministic high-recall detector for quasi-identifier fields.

The ML detectors reliably find names, contact details and account numbers, but
systematically miss soft PII that appears as a labelled field or a prose cue
(occupation, employment status, education level, religion, language, ...).
These patterns recover the *value* next to a cue, leaving unrelated text alone.
"""

import re

# Masked group is group 1 in every pattern.
VALUE_PATTERNS = [
    r"(?i)\bemployment status\s*(?:is|:|of|as|being)\s*([^.,;|\n]+)",
    r"(?i)\b(?:previous |current )?occupation\s*(?:is|:)\s*([^.,;|\n]+)",
    r"(?i)\b(?:i am|(?:he|she|they) (?:is|are)|works? as|serves? as|employed as)"
    r"\s+(?:a|an)\s+([^.,;|\n]+)",
    r"(?i)\beducation(?: level)?\s*(?:is|:|of)\s*([^.,;|\n]+)",
    r"(?i)\b(?:have|has|holds?|pursuing|completed)\s+(?:a|an)\s+"
    r"([^.,;|\n]*?\b(?:degree|diploma|ph\.?d|doctorate|ged)\b)",
    r"(?i)\b(?:religious? (?:belief|affiliation)|religion)\s*(?:is|:)?\s*([^.,;|\n]+)",
    r"(?i)\b(?:race|ethnicity)(?:\s*/\s*ethnicity)?\s*(?:is|:)\s*([^.,;|\n]+)",
    r"(?i)\blanguage\s*(?:is|:)\s*([^.,;|\n]+)",
    r"(?i)\b(?:speaks?|speaking)\s+([A-Z][a-z]+(?:\s+[A-Z][a-z]+)*)",
    r"(?i)\bage\s*(?:is|:)?\s*(\d{1,3})\b",
    r"(?i),\s*age\s+(\d{1,3})\b",
    r"(?i)\b(?:gender|sex)\s*(?:is|:)\s*([A-Za-z-]+)",
    r"(?i)\bcounty (?:is|of)\s*([^.,;|\n]+)",
    r"\b([A-Z][\w&.-]*(?:\s+[A-Z][\w&.-]*){0,4}\s+"
    r"(?:Inc|LLC|Ltd|Corp|Corporation|Company|Group|Technologies|Solutions|Innovations|"
    r"Systems|Labs)\.?)",
    r"\b(Mr|Mrs|Ms|Miss|Dr|Prof)\.?\s+[A-Z]",
]
VALUE_PATTERNS = [re.compile(pattern) for pattern in VALUE_PATTERNS]

# Field names whose row/line carries a quasi-identifier value.
FIELD = re.compile(
    r"(?i)\b(?:occupation|employment status|education(?: level)?|religio\w*|"
    r"language|gender|sex|age|race|ethnicity|county|company(?: name)?|"
    r"job title|profession|marital status|nationality|blood type)\b"
)
# A line that looks like a form row or an inline "Key: value" field.
LABELLED = re.compile(r"^\s*[*_#>\-\s]*[A-Za-z][^:|]{1,40}[*_]*\s*[:\|]")


def cue_spans(text):
    """Return (start, end) spans for cue-adjacent values and labelled rows."""
    spans = []
    for pattern in VALUE_PATTERNS:
        for match in pattern.finditer(text):
            spans.append(match.span(1))
    offset = 0
    for line in text.splitlines(keepends=True):
        end = offset + len(line)
        stripped = line.strip()
        if stripped and FIELD.search(line) and (
            line.count("|") >= 2 or LABELLED.match(line)
        ):
            spans.append((offset, end))
        offset = end
    return merge(spans)


def merge(spans):
    merged = []
    for start, end in sorted(spans):
        start, end = min(start, end), max(start, end)
        if start >= end:
            continue
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return merged
