"""Pre-experiment corpus measurements; no raw values leave the local reader."""

import json
from collections import Counter

from pii_workload.data_plane.connectors import records
from pii_workload.runtime.provenance import workload_identity


def profile_corpus(workspace, store):
    sources = []
    for source in workspace.sources:
        rows = malformed = empty_annotations = 0
        fields = {name: Counter() for name in ("id", "text", "spans")}
        labels = Counter()
        unknown_labels = invalid_annotations = 0
        text_characters = 0
        for _, row in records(workspace, source):
            rows += 1
            if not isinstance(row, dict):
                malformed += 1
                continue
            for role, column in source["fields"].items():
                value = row.get(column)
                state = "absent" if column not in row else "null" if value is None else "blank" if isinstance(value, str) and not value.strip() else "present"
                fields[role][state] += 1
                fields[role]["type:" + type(value).__name__] += 1
            text = row.get(source["fields"]["text"])
            if isinstance(text, str):
                text_characters += len(text)
            spans = row.get(source["fields"]["spans"])
            if isinstance(spans, str):
                try:
                    spans = json.loads(spans)
                except json.JSONDecodeError:
                    spans = None
            if not isinstance(spans, list):
                invalid_annotations += 1
                continue
            empty_annotations += not spans
            for span in spans:
                label = span.get("label") if isinstance(span, dict) else None
                if isinstance(label, str) and label in workspace.taxonomy:
                    labels[label] += 1
                else:
                    unknown_labels += 1
        sources.append({"source_id": source["id"], "source_sha256": source["sha256"],
                        "format": source["format"], "records": rows,
                        "malformed_records": malformed, "mapped_fields": {k: dict(v) for k, v in fields.items()},
                        "text_characters": text_characters, "empty_annotation_records": empty_annotations,
                        "invalid_annotation_container_records": invalid_annotations,
                        "known_label_occurrences": dict(labels), "unknown_label_occurrences": unknown_labels})
    return store.put({"schema_version": 1, "kind": "corpus_profile",
                      "workspace_id": workspace.workspace_id,
                      "workspace_manifest_sha256": workspace.manifest_sha256,
                      "sources": sources, "records": sum(s["records"] for s in sources),
                      "workload": workload_identity("corpus_profile", {"profiler": __file__}),
                      "scope": "raw source mapped-field missingness and annotation inventory before preprocessing",
                      "limits": ["Empty annotations do not prove absence of PII",
                                 "Label counts do not validate span bounds or annotation correctness",
                                 "Malformed records are counted separately from field-level missingness",
                                 "This profile does not fit preprocessing or evaluate models"],
                      "annotation_completeness": "NOT_VERIFIED", "release_approval": "NOT_VERIFIED"})
