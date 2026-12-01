"""Render corpus scores and export the benchmark's 79-row coverage matrix."""

import argparse
import csv
import json
from pathlib import Path

DERIVED = ("oracle", "oracle_correct_boundaries", "cascade")


def rate(count, total):
    return f"{count / total:.2%}" if total else "—"


def report(runs, output):
    print("| Run | Model | Corpus | Fully redacted docs | Fully removed spans | Unannotated characters removed |")
    print("|---|---|---|---:|---:|---:|")
    for run, models in runs.items():
        for model, corpora in models.items():
            if model in DERIVED:
                continue
            for corpus, scores in corpora.items():
                documents = rate(scores["fully_redacted_documents"], scores["positive_documents"])
                occurrences = rate(scores["removed"].get("all", 0), scores["support"].get("all", 0))
                outside = rate(scores["unannotated_characters_removed"], scores["unannotated_characters"])
                print(f"| {run} | {model} | {corpus} | {documents} | {occurrences} | {outside} |")

    print("\n### Boundary-normalization sensitivity\n")
    print("| Run | Corpus | Recall gate | Raw fully redacted | Gate + correct boundaries |")
    print("|---|---|---|---:|---:|")
    for run, models in runs.items():
        if "cascade" not in models:
            continue
        for stage, corpora in models["cascade"].items():
            for corpus, result in corpora.items():
                if corpus == "all":
                    continue
                oracle = models["oracle_correct_boundaries"][stage][corpus]
                truth = models["oracle"][stage][corpus]
                print(
                    f"| {run} | {corpus} | {stage} | "
                    f"{result['fully_redacted_documents']}/{result['positive_documents']} | "
                    f"{oracle['fully_redacted_documents']}/{truth['positive_documents']} |"
                )

    print("\n### Conditional precision on spans the stage flagged\n")
    print("| Run | Corpus | Stage | Input spans | Correctly flagged | Unannotated chars masked |")
    print("|---|---|---|---:|---:|---:|")
    for run, models in runs.items():
        if "cascade" not in models:
            continue
        for stage, corpora in models["cascade"].items():
            for corpus, result in corpora.items():
                if corpus == "all":
                    continue
                support = result["support"]["all"]
                removed = result["removed"].get("all", 0)
                print(
                    f"| {run} | {corpus} | {stage} | {support} | "
                    f"{removed / support if support else 0:.1%} | "
                    f"{rate(result['unannotated_characters_removed'], result['unannotated_characters'])} |"
                )

    with output.open("w", newline="", encoding="utf-8") as target:
        writer = csv.writer(target)
        writer.writerow(("run", "model", "corpus", "matrix_id", "support", "removed", "partial", "full_removal_rate"))
        for run, models in runs.items():
            for model, corpora in models.items():
                if model in DERIVED:
                    continue
                for corpus, scores in corpora.items():
                    for index in range(1, 80):
                        key = f"P{index:03}"
                        support = scores["support"].get(key, 0)
                        removed = scores["removed"].get(key, 0)
                        partial = scores["partial"].get(key, 0)
                        writer.writerow((run, model, corpus, key, support, removed, partial,
                                         removed / support if support else ""))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--matrix", type=Path, required=True)
    parser.add_argument("metrics", type=Path, nargs="+")
    args = parser.parse_args()
    report(
        {
            path.parent.name: data.get("benchmarks", data)
            for path in args.metrics
            for data in [json.loads(path.read_text())]
        },
        args.matrix,
    )
