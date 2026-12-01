"""Decompose whole-document failures into boundary loss vs detection misses."""

import argparse
import json
from collections import Counter


def document_status(text, reference, predicted):
    """Classify one document and return (status, missed_labels)."""
    def covered(start, end):
        return any(a < end and b > start for a, b in predicted)

    missed = [(a, b, label) for a, b, label in reference if not covered(a, b)]
    if missed:
        return "detection_miss", missed
    # Every gold span overlaps a prediction; the doc is clean iff each is fully
    # covered by the union of predictions.
    for a, b, _ in reference:
        mask = [False] * (b - a)
        for start, end in predicted:
            for position in range(max(a, start), min(b, end)):
                mask[position - a] = True
        if not all(mask):
            return "boundary_loss", []
    return "clean", []


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("predictions")
    parser.add_argument("--model", default="ensemble")
    args = parser.parse_args()
    rows = []
    with open(args.predictions, encoding="utf-8") as handle:
        for line in handle:
            row = json.loads(line)
            if row["model"] == args.model:
                rows.append(row)
    statuses = Counter()
    missed_labels = Counter()
    by_source = {}
    for row in rows:
        status, missed = document_status(row["text"], row["reference"], row["predicted"])
        source = row.get("source", "unknown")
        statuses[status] += 1
        bucket = by_source.setdefault(source, Counter())
        bucket[status] += 1
        for _, _, label in missed:
            missed_labels[str(label).upper()] += 1
    total = sum(statuses.values())
    print(f"{args.model}: {total} documents")
    for status, count in statuses.most_common():
        print(f"  {status:<16} {count:>5} ({count / total:.2%})")
    print("\nPer source:")
    for source, bucket in sorted(by_source.items()):
        size = sum(bucket.values())
        clean = bucket["clean"]
        print(
            f"  {source[:48]:<48} clean {clean:>4}/{size} ({clean / size:.2%}) "
            f"boundary {bucket['boundary_loss']:>4} miss {bucket['detection_miss']:>4}"
        )
    print("\nMissed spans by label:")
    for label, count in missed_labels.most_common(25):
        print(f"  {label:<32} {count}")
