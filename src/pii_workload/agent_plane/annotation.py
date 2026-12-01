"""Resumable human annotation drafts; never an evaluation-data export."""

import hashlib
import json
import shlex

from pii_workload.agent_plane.sample_review import _write_private


def inspection_handoff(sample_path, directory):
    """Offer a pinned diagnostic comparison; do not execute it or change drafts."""
    state, _, revision, _ = load_draft(sample_path, directory)
    base = directory.resolve().parent / f"annotation-preview-{revision[:12]}"
    destination = base
    suffix = 1
    while destination.exists() or destination.is_symlink():
        destination = base.with_name(f"{base.name}-{suffix}")
        suffix += 1
    command = shlex.join([
        "pii-data-agent", "preview", "--sample", str(sample_path.resolve()),
        "--annotations", str(directory.resolve()), "--sample-sha256", state["sample_sha256"],
        "--annotation-sha256", revision, "--directory", str(destination),
        "--detector", "regex", "--policy", "mask_detected_spans", "--compare",
    ])
    return ("Next: inspect how both local baselines mask your saved marks on the same examples:\n"
            + command + "\nUnknown and skipped text remains unknown. This compares draft-mark coverage, "
            "not detector accuracy or dataset safety. Keep the resulting report private.")


def load_draft(sample_path, directory, *, create=False):
    raw = sample_path.read_bytes()
    sample_hash = hashlib.sha256(raw).hexdigest()
    sample = json.loads(raw)
    if not isinstance(sample, dict):
        raise ValueError("Expected a preparation sample object")
    rows = sample.get("review_sample")
    if sample.get("kind") != "corpus_discovery" or not isinstance(rows, list) or not rows:
        raise ValueError("Expected a private preparation sample.json")
    identities = set()
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("Invalid sample record")
        if type(row.get("record_number")) is not int or row["record_number"] < 1:
            raise ValueError("Invalid sample record number")
        text = row.get("text")
        if not isinstance(text, str) or hashlib.sha256(text.encode()).hexdigest() != row.get("text_sha256"):
            raise ValueError("Sample text identity mismatch")
        if row["text_sha256"] in identities:
            raise ValueError("Duplicate sample identity")
        identities.add(row["text_sha256"])
    state = {"schema_version": 1, "kind": "annotation_draft", "sample_sha256": sample_hash,
             "evaluation_eligible": False, "selection": sample.get("sample_method"),
             "records": [{"text_sha256": row["text_sha256"], "record_number": row["record_number"],
                          "status": "NOT_REVIEWED", "scope": None, "spans": []} for row in rows]}
    if create:
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    elif not directory.is_dir():
        raise ValueError("Annotation history directory does not exist")
    if directory.is_symlink():
        raise ValueError("Annotation directory must not be a symlink")
    revisions = sorted(directory.glob("revision-*.json"))
    if not revisions and not create:
        raise ValueError("No saved annotation revisions")
    if not revisions and any(directory.iterdir()):
        raise ValueError("Choose an empty annotation directory")
    previous = None
    for index, path in enumerate(revisions):
        if path.name != f"revision-{index:06d}.json":
            raise ValueError("Annotation revision history is incomplete")
        payload = path.read_bytes()
        revision = json.loads(payload)
        if not isinstance(revision, dict):
            raise ValueError("Invalid annotation revision")
        if revision.get("sample_sha256") != sample_hash or revision.get("previous_sha256") != previous:
            raise ValueError("Annotation history belongs to another sample or is damaged")
        _validate_state(revision, rows)
        state = revision
        previous = hashlib.sha256(payload).hexdigest()
    _validate_state(state, rows)
    return state, rows, previous, len(revisions)


def _validate_state(state, rows):
    if state.get("kind") != "annotation_draft" or type(state.get("schema_version")) is not int or state["schema_version"] != 1:
        raise ValueError("Invalid annotation draft schema")
    if not isinstance(state.get("records"), list) or any(not isinstance(r, dict) for r in state["records"]):
        raise ValueError("Invalid annotation records")
    if state.get("evaluation_eligible") is not False:
        raise ValueError("Annotation drafts cannot be evaluation eligible")
    if [r.get("text_sha256") for r in state["records"]] != [r["text_sha256"] for r in rows]:
        raise ValueError("Annotation record identity mismatch")
    for row, draft in zip(rows, state["records"], strict=True):
        if type(draft.get("record_number")) is not int or draft["record_number"] != row["record_number"]:
            raise ValueError("Annotation record number mismatch")
        if "scope" not in draft or (draft["scope"] is not None and not isinstance(draft["scope"], str)):
            raise ValueError("Invalid annotation scope")
        if draft.get("status") not in {"NOT_REVIEWED", "IN_PROGRESS", "UNCERTAIN", "REVIEWED"}:
            raise ValueError("Invalid annotation status")
        if draft["status"] == "REVIEWED" and not (isinstance(draft.get("scope"), str) and draft["scope"].strip()):
            raise ValueError("Reviewed annotation requires scope")
        if not isinstance(draft.get("spans"), list):
            raise ValueError("Invalid annotation spans")
        for span in draft["spans"]:
            if (not isinstance(span, dict) or type(span.get("start")) is not int
                    or type(span.get("end")) is not int
                    or not 0 <= span["start"] < span["end"] <= len(row["text"])
                    or not isinstance(span.get("label"), str) or not span["label"].strip()):
                raise ValueError("Invalid annotation span")


def annotate(sample_path, directory, *, ask=input, emit=print):
    state, rows, previous, sequence = load_draft(sample_path, directory, create=True)

    def save():
        nonlocal previous, sequence
        state["previous_sha256"] = previous
        payload = json.dumps(state, indent=2)
        _write_private(directory / f"revision-{sequence:06d}.json", payload)
        previous = hashlib.sha256(payload.encode()).hexdigest()
        sequence += 1

    if not sequence:
        save()
    emit("Private annotation draft. Labels are your proposals, not dataset approval. q saves and quits.")
    try:
        for row, draft in zip(rows, state["records"], strict=True):
            if draft["status"] == "REVIEWED":
                while True:
                    action = ask(f"Record {row['record_number']} already reviewed. reopen / next / q: ").strip().lower()
                    if action == "q":
                        return state
                    if action == "next":
                        break
                    if action == "reopen":
                        draft.update(status="IN_PROGRESS", scope=None)
                        save()
                        break
                    emit("Choose reopen, next or q.")
                if action == "next":
                    continue
            visible = "".join(c if c.isprintable() or c in "\n\t" else repr(c)[1:-1] for c in row["text"])
            emit(f"\nRecord {row['record_number']} [{draft['status']}]\n{visible}")
            while True:
                emit("Saved marks: " + json.dumps([{**span, "text": row["text"][span["start"]:span["end"]]}
                                                   for span in draft["spans"]], ensure_ascii=True))
                action = ask("mark / undo / done / none / uncertain / skip / q: ").strip().lower()
                if action == "q":
                    return state
                if action == "undo":
                    if draft["spans"]:
                        draft["spans"].pop()
                        draft["status"] = "IN_PROGRESS"
                        save()
                        emit("Removed last mark; prior revisions remain saved.")
                    else:
                        emit("No mark to undo.")
                    continue
                if action == "skip":
                    break
                if action == "uncertain":
                    draft["status"] = "UNCERTAIN"
                    save()
                    break
                if action in ("done", "none"):
                    if (action == "none") != (not draft["spans"]):
                        emit("Use done for marked entities, or none for an explicitly reviewed empty example.")
                        continue
                    scope = ask("Which sensitive-information scope did you review all text for? ").strip()
                    if not scope:
                        emit("A review scope is required. Nothing marked complete.")
                        continue
                    draft.update(status="REVIEWED", scope=scope)
                    save()
                    break
                if action != "mark":
                    emit("Choose an action; empty input never means no PII.")
                    continue
                fragment = ask("Exact sensitive text: ")
                starts = [i for i in range(len(row["text"])) if fragment and row["text"].startswith(fragment, i)]
                if not starts:
                    emit("Text not found. No annotation saved.")
                    continue
                start = starts[0]
                if len(starts) > 1:
                    emit(f"Occurrences start at character offsets: {starts}")
                    selected = ask("Choose a start offset: ")
                    if not selected.isdigit() or int(selected) not in starts:
                        emit("Invalid occurrence. No annotation saved.")
                        continue
                    start = int(selected)
                label = ask("Your label (for example EMAIL): ").strip()
                if not label:
                    emit("Label required. No annotation saved.")
                    continue
                span = {"start": start, "end": start + len(fragment), "label": label}
                if span not in draft["spans"]:
                    draft["spans"].append(span)
                draft["status"] = "IN_PROGRESS"
                save()
                emit("Saved annotation draft.")
    except (EOFError, KeyboardInterrupt):
        emit("Stopped. Saved progress remains available; repeat the command to resume.")
    return state
