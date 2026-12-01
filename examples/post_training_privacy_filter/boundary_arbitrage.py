"""Assume correct detection, snap predicted spans to char classes, rescore."""

import argparse
import json
import re

from examples.post_training_privacy_filter.privacy_scoring import score

WORD = re.compile(r"\w")
TRAILING = ".,;:!?)]}'\""


def snap(text, start, end, mode):
    if mode == "raw":
        return start, end
    if mode == "word":
        while start > 0 and WORD.match(text[start - 1]):
            start -= 1
        while end < len(text) and WORD.match(text[end]):
            end += 1
        return start, end
    if mode == "trim":
        while end > start and text[end - 1] in TRAILING:
            end -= 1
        return start, end
    if mode == "mixed":
        # Trim punctuation, then absorb an adjacent alphanumeric run only when
        # the candidate already touches it (off-by-one boundary repair).
        while end > start and text[end - 1] in TRAILING:
            end -= 1
        if start > 0 and WORD.match(text[start - 1]) and not WORD.match(text[start]):
            while start > 0 and WORD.match(text[start - 1]):
                start -= 1
        return start, end
    raise ValueError(mode)


def score_mode(rows, mode):
    texts, gold, predictions = [], [], []
    for row in rows:
        texts.append(row["text"])
        gold.append([{"start": a, "end": b, "label": ""} for a, b, *_ in row["reference"]])
        predictions.append([snap(row["text"], a, b, mode) for a, b, *_ in row["predicted"]])
    result = score(texts, gold, predictions)
    return {
        "fully_redacted": result["fully_redacted_documents"],
        "positive": result["positive_documents"],
        "removed": result["removed"].get("all", 0),
        "support": result["support"].get("all", 0),
        "outside": result["unannotated_characters_removed"],
        "outside_total": result["unannotated_characters"],
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("predictions")
    args = parser.parse_args()
    by_model = {}
    with open(args.predictions, encoding="utf-8") as handle:
        for line in handle:
            row = json.loads(line)
            by_model.setdefault(row["model"], []).append(row)
    for model, rows in by_model.items():
        base = score_mode(rows, "raw")
        print(f"\n{model}: {len(rows)} documents")
        for mode in ("raw", "trim", "word", "mixed"):
            result = score_mode(rows, mode)
            delta = result["fully_redacted"] - base["fully_redacted"]
            print(
                f"  {mode:<6} {result['fully_redacted']:>4}/{result['positive']} docs "
                f"({result['fully_redacted'] / result['positive']:.2%}, {delta:+d}) | "
                f"{result['removed']}/{result['support']} spans | "
                f"outside {result['outside']}/{result['outside_total']}"
            )
