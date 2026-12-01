"""Bounded, local discovery before supervised dataset contracts exist."""

import csv
import hashlib
import json
import re
from collections import Counter
from pathlib import Path

MAX_RECORDS = 1000
MAX_FIELDS = 200
MAX_LINE_BYTES = 1024 * 1024


def discover(source: Path, *, text_field=None, join_tokens=False):
    """Read a bounded prefix; examples are retained only for an explicit field."""
    if source.suffix.lower() not in {".csv", ".jsonl", ".ndjson"}:
        raise ValueError("First-look preparation supports CSV and JSONL. Export a local copy in either format.")
    columns = {}
    records = malformed = duplicate_records = 0
    seen = set()
    limited = False
    examples = {}
    with source.open("rb") as raw:
        def lines():
            consumed = 0
            while True:
                line = raw.readline(MAX_LINE_BYTES + 1)
                if not line:
                    return
                if len(line) > MAX_LINE_BYTES:
                    raise ValueError("A line exceeds the 1 MiB first-look limit; split or inspect it locally.")
                consumed += len(line)
                if consumed > 16 * MAX_LINE_BYTES:
                    raise ValueError("First-look scan exceeds 16 MiB; provide a smaller representative local export.")
                yield line.decode("utf-8-sig")

        if source.suffix.lower() == ".csv":
            reader = csv.DictReader(lines(), strict=True)
            headers = reader.fieldnames or []
            if len(headers) != len(set(headers)) or any(not name.strip() for name in headers):
                raise ValueError("CSV headers must be nonempty and unique; repair a copy before preparation.")
            if len(headers) > MAX_FIELDS:
                raise ValueError("First-look preparation supports at most 200 fields.")
            columns = {name: Counter() for name in headers}
            rows = reader
        else:
            def json_rows():
                for line in lines():
                    try:
                        yield json.loads(line)
                    except json.JSONDecodeError:
                        yield None
            rows = json_rows()
        for row in rows:
            if records == MAX_RECORDS:
                limited = True
                break
            records += 1
            if not isinstance(row, dict) or None in row:
                malformed += 1
                continue
            if len(set(columns) | set(row)) > MAX_FIELDS:
                raise ValueError("First-look preparation supports at most 200 fields.")
            fingerprint = hashlib.sha256(json.dumps(row, sort_keys=True).encode()).digest()
            duplicate_records += fingerprint in seen
            seen.add(fingerprint)
            if text_field is not None:
                text = row.get(text_field)
                if join_tokens:
                    text = "".join(text) if isinstance(text, list) and all(isinstance(t, str) for t in text) else None
                if isinstance(text, str) and text.strip():
                    key = hashlib.sha256(text.encode()).hexdigest()
                    examples.setdefault(key, {"record_number": records, "text": text,
                                              "text_sha256": key, "annotation_status": "NOT_REVIEWED"})
            for name, value in row.items():
                counts = columns.setdefault(name, Counter())
                counts["present"] += 1
                counts["type:" + type(value).__name__] += 1
                if value is None:
                    counts["null"] += 1
                elif isinstance(value, list) and value and all(isinstance(t, str) for t in value):
                    counts["string_arrays"] += 1
                elif isinstance(value, str):
                    if not value.strip():
                        counts["blank"] += 1
                    else:
                        counts["nonblank_strings"] += 1
                        counts["characters"] += len(value)
    valid = records - malformed
    fields = []
    for name, counts in columns.items():
        strings = counts["nonblank_strings"]
        fields.append({"name": name, "absent": valid - counts["present"],
                       "null": counts["null"], "blank": counts["blank"],
                       "nonblank_strings": strings,
                       "string_arrays": counts["string_arrays"],
                       "mean_string_characters": round(counts["characters"] / strings, 1) if strings else None,
                       "types": {key[5:]: value for key, value in counts.items() if key.startswith("type:")}})
    candidates = sorted((f for f in fields if f["nonblank_strings"]),
                        key=lambda f: (-f["mean_string_characters"], f["name"]))
    report = {"kind": "corpus_discovery", "schema_version": 1, "records_scanned": records,
            "valid_object_records": valid, "malformed_records": malformed,
            "duplicate_records": duplicate_records, "sample_limit": MAX_RECORDS,
            "sample_limited": limited, "fields": fields,
            "text_candidates": [f["name"] for f in candidates[:3]],
            "token_candidates": [f["name"] for f in fields if f["string_arrays"]][:3],
            "candidate_basis": "Nonblank string fields ranked by mean length; suggestions, not confirmed mappings",
            "annotation_quality": "NOT_VERIFIED", "execution": "NOT_STARTED",
            "scope": "Local prefix scan only; no raw values emitted, no data changed, no network calls"}
    if text_field is not None:
        if text_field not in columns:
            raise ValueError("Selected text field was not found. Run prepare without --text-field to see candidates.")
        ordered = sorted(examples.values(), key=lambda item: (len(item["text"]), item["text_sha256"]))
        count = min(12, len(ordered))
        indices = [round(i * (len(ordered) - 1) / (count - 1)) for i in range(count)] if count > 1 else list(range(count))
        report.update(selected_text_field=text_field, review_sample=[ordered[i] for i in indices],
                      text_conversion="concatenate_string_tokens_without_separator" if join_tokens else "unchanged_string",
                      sample_method="Up to 12 distinct texts spread across observed lengths; not statistically representative",
                      scope="Local prefix scan with explicitly requested raw-text review sample; no source mutation or network")
    return report


def render_discovery(report, *, helper_requested=False):
    count = report["records_scanned"]
    lines = [f"First look: {count} records scanned" + (" (sample, not the whole corpus)" if report["sample_limited"] else ""),
             f"{report['malformed_records']} malformed records; {report['duplicate_records']} exact repeated records in this scan."]
    candidates = report["text_candidates"]
    fields = {field["name"]: field for field in report["fields"]}
    if candidates:
        lines.extend(["", "Possible text fields (heuristic; confirm before using):"])
        for name in candidates:
            field = fields[name]
            missing = field["absent"] + field["null"] + field["blank"]
            lines.append(f"  {json.dumps(name)}: {field['nonblank_strings']} nonblank strings, "
                         f"{missing} absent/null/blank, mean {field['mean_string_characters']} characters.")
            tokens = re.findall(r"[a-z]+", re.sub(r"([a-z])([A-Z])", r"\1_\2", name).lower())
            if set(tokens) & {"masked", "redacted", "anonymized", "sanitized"}:
                lines.append("    Name suggests transformed text, not necessarily the original corpus. "
                             "Confirm its meaning before evaluating detector behavior; this is a name-based warning only.")
        lines.extend(["", "You have text to investigate; labels are not needed for this first look.",
                      "Next: confirm which field contains the training text, then review a small, varied local sample "
                      "for annotation needs. Longer strings are not necessarily the right field."])
    else:
        lines.extend(["", "No nonblank top-level text field was found in this scan.",
                      "Next: check the export format or flatten the intended text field in a separate copy."])
    if report.get("token_candidates"):
        lines.extend(["", "String-array fields: " + ", ".join(json.dumps(n) for n in report["token_candidates"]),
                      "If these are text tokens with spacing already preserved, explicitly select --join-tokens. "
                      "It concatenates without separators; it does not infer word spacing, labels or annotation offsets. "
                      "Template placeholders remain placeholders, not real PII examples."])
    if report["malformed_records"] or report["duplicate_records"]:
        lines.append("Inspect malformed/repeated records before splitting; duplicates may cause train/test leakage. "
                     "Nothing has been removed.")
    lines.extend(["", "This scan does not validate annotations, detect all PII, measure model accuracy, or approve training use.",
                  ("Your source is unchanged. No experiment started; optional local aggregate-only helper request follows."
                   if helper_requested else "Your source is unchanged. No experiment started; no data sent to a model.")])
    return "\n".join(lines)
