"""Score recall-preserving redaction expansions on cached predictions.

The union of detectors is treated as a high-recall *gate*: a document with any
flagged span is a positive. Each strategy widens or snaps the flagged spans and
is rescored, trading unannotated-character removal for whole-document coverage.
"""

import argparse
import json
import re
from pathlib import Path

from examples.post_training_privacy_filter.cue_detector import cue_spans
from examples.post_training_privacy_filter.privacy_scoring import score

WORD = re.compile(r"\w")
TRAILING = ".,;:!?)]}'\""
SENTENCE_END = ".!?\n"


def expand(text, start, end, mode):
    if mode == "raw":
        return start, end
    if mode == "trim":
        while end > start and text[end - 1] in TRAILING:
            end -= 1
        return start, end
    if mode == "word":
        while start > 0 and WORD.match(text[start - 1]):
            start -= 1
        while end < len(text) and WORD.match(text[end]):
            end += 1
        return start, end
    if mode == "mixed":
        while end > start and text[end - 1] in TRAILING:
            end -= 1
        if start > 0 and WORD.match(text[start - 1]) and not WORD.match(text[start]):
            while start > 0 and WORD.match(text[start - 1]):
                start -= 1
        return start, end
    if mode == "line":
        start = text.rfind("\n", 0, start) + 1
        end = text.find("\n", end)
        return start, len(text) if end < 0 else end
    if mode == "sentence":
        start = max(text.rfind(ch, 0, start) for ch in SENTENCE_END) + 1
        end = min(
            (position for ch in SENTENCE_END if (position := text.find(ch, end)) >= 0),
            default=len(text),
        )
        return start, end
    if mode == "clause":
        start = max(text.rfind(ch, 0, start) for ch in ",;:\n.!?") + 1
        end = min(
            (position for ch in ",;:\n.!?" if (position := text.find(ch, end)) >= 0),
            default=len(text),
        )
        return start, end
    if mode.startswith("sentence") and mode != "sentence":
        size = int(mode.removeprefix("sentence"))
        start, end = expand(text, start, end, "sentence")
        return max(0, start - size), min(len(text), end + size)
    if mode == "paragraph":
        start = text.rfind("\n\n", 0, start) + 2
        end = text.find("\n\n", end)
        return max(0, start), len(text) if end < 0 else end
    if mode == "auto":
        line_start = text.rfind("\n", 0, start) + 1
        line_end = text.find("\n", end)
        line_end = len(text) if line_end < 0 else line_end
        # Pipe-delimited table rows are one record per line; prose is better
        # handled at sentence granularity.
        if text.count("|", line_start, line_end) >= 2:
            return line_start, line_end
        return expand(text, start, end, "sentence")
    if mode.startswith("window"):
        size = int(mode.removeprefix("window"))
        return max(0, start - size), min(len(text), end + size)
    if mode == "document":
        return 0, len(text)
    raise ValueError(mode)


def table_like(text):
    lines = [line for line in text.splitlines() if line.strip()]
    if not lines:
        return False
    rows = sum(line.count("|") >= 2 or line.lstrip().startswith(("|", "-", "*")) for line in lines)
    return rows / len(lines) >= 0.3


def rescore(rows, mode, cue=False):
    texts, gold, predictions = [], [], []
    for row in rows:
        text = row["text"]
        texts.append(text)
        gold.append([{"start": a, "end": b, "label": ""} for a, b, *_ in row["reference"]])
        predicted = list(row["predicted"])
        if cue:
            predicted += cue_spans(text)
        chosen = mode
        if mode in ("adaptive", "tabledoc") and table_like(text):
            chosen = "line"
        elif mode == "adaptive":
            chosen = "sentence8"
        if mode == "tabledoc":
            chosen = "document" if table_like(text) else "sentence8"
        if mode == "shortdoc":
            chosen = "document" if len(text) <= 600 else "sentence8"
        if mode.startswith("tableshort"):
            limit = int(mode.removeprefix("tableshort") or 600)
            chosen = "document" if table_like(text) or len(text) <= limit else "sentence8"
        predictions.append([expand(text, a, b, chosen) for a, b, *_ in predicted])
    return score(texts, gold, predictions)


def summarize(result):
    positive = result["positive_documents"]
    return {
        "positive": positive,
        "fully_redacted": result["fully_redacted_documents"],
        "doc_rate": result["fully_redacted_documents"] / positive if positive else 0.0,
        "removed": result["removed"].get("all", 0),
        "support": result["support"].get("all", 0),
        "span_rate": result["removed"].get("all", 0) / result["support"]["all"]
        if result["support"].get("all")
        else 0.0,
        "outside": result["unannotated_characters_removed"],
        "outside_total": result["unannotated_characters"],
        "outside_rate": (
            result["unannotated_characters_removed"] / result["unannotated_characters"]
            if result["unannotated_characters"]
            else 0.0
        ),
    }


MODES = [
    "raw", "trim", "word", "mixed", "clause", "sentence", "line", "auto",
    "sentence8", "sentence16", "sentence32", "paragraph",
    "window4", "window8", "window16", "window20", "window24", "window28",
    "window32", "window36", "window40", "window48", "adaptive", "tabledoc", "shortdoc", "tableshort", "tableshort800",
    "tableshort1200", "document",
]


def run_model(rows, by_source, cue=False):
    groups = {"all": rows}
    if by_source:
        for row in rows:
            groups.setdefault(row.get("source", "unknown"), []).append(row)
    report = {}
    for name, group in groups.items():
        report[name] = {"documents": len(group), "strategies": {}}
        print(f"\n{name}: {len(group)} documents")
        for mode in MODES:
            stats = summarize(rescore(group, mode, cue))
            report[name]["strategies"][mode] = stats
            print(
                f"  {mode:<9} {stats['fully_redacted']:>5}/{stats['positive']} docs "
                f"({stats['doc_rate']:.2%}) | {stats['removed']}/{stats['support']} spans "
                f"({stats['span_rate']:.2%}) | outside {stats['outside_rate']:.2%}"
            )
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("predictions")
    parser.add_argument("--output", default=None)
    parser.add_argument("--by-source", action="store_true")
    parser.add_argument("--model", default=None)
    parser.add_argument("--cue", action="store_true")
    args = parser.parse_args()
    by_model = {}
    with open(args.predictions, encoding="utf-8") as handle:
        for line in handle:
            row = json.loads(line)
            by_model.setdefault(row["model"], []).append(row)
    if args.model:
        by_model = {args.model: by_model[args.model]}
    report = {model: run_model(rows, args.by_source, args.cue) for model, rows in by_model.items()}
    if args.output:
        Path(args.output).write_text(json.dumps(report, indent=2))
