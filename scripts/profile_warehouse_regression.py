"""Matched evaluator-only regression across two clean checkouts; not a full DAG benchmark."""

import argparse
import hashlib
import importlib.metadata
import json
import os
import statistics
import subprocess
import sys
import time
from pathlib import Path

from pii_workload.runtime.evaluation_evidence import read_receipts


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def profile(before, after, output, batch, *, bootstrap=1000, max_docs=4000):
    checkouts = {"before": before.resolve(), "after": after.resolve()}
    revisions = {}
    for name, checkout in checkouts.items():
        if subprocess.check_output(["git", "status", "--porcelain"], cwd=checkout, text=True).strip():
            raise ValueError(f"{name} checkout must be clean")
        revisions[name] = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=checkout, text=True).strip()
    output.mkdir(mode=0o700, parents=True, exist_ok=False)
    output = output.resolve()
    runs = []
    # Reverse the ordering for the second pair; shared DB/OS caches remain a limitation.
    for index, name in enumerate(("before", "after", "after", "before")):
        directory = output / f"{index}-{name}"
        directory.mkdir(mode=0o700)
        run_id = f"adapter_{time.time_ns()}_{name}"
        environment = {**os.environ, "PII_DATA_DIR": str(directory), "PII_BATCH_ID": batch,
                       "PYTHONPATH": os.pathsep.join((str(checkouts[name]), str(checkouts[name] / "src"))),
                       "OTEL_EXPORTER_OTLP_ENDPOINT": "", "OPENLINEAGE_URL": ""}
        command = [sys.executable, "-m", "ml.evaluate_pii_detectors", "--batch-id", batch,
                   "--eval-run-id", run_id, "--max-docs", str(max_docs), "--bootstrap", str(bootstrap)]
        started = time.perf_counter()
        with (directory / "stdout.log").open("x") as stdout, (directory / "stderr.log").open("x") as stderr:
            result = subprocess.run(["/usr/bin/time", "-f", '{"user_seconds":%U,"system_seconds":%S,"peak_rss_kib":%M}',
                                     "-o", str(directory / "resources.json"), *command],
                                    cwd=checkouts[name], env=environment, stdout=stdout, stderr=stderr, check=False)
        elapsed = time.perf_counter() - started
        if result.returncode:
            raise RuntimeError(f"{name} failed with exit {result.returncode}; see private logs in {directory}")
        receipts = directory / "evidence/evaluations" / batch / run_id
        verified = read_receipts(directory / "evidence/evaluations", batch, run_id)
        if verified is None:
            raise ValueError("Evaluation exited without immutable completion receipts")
        manifest = verified["split_manifest"]["payload"]
        completion = verified["completion"]["payload"]
        # IDs/link hashes differ by construction; compare all underlying split content and scored rows.
        split = {k: v for k, v in manifest.items() if k != "eval_run_id"}
        metrics = {k: v for k, v in completion.items()
                   if k not in {"eval_run_id", "split_manifest_sha256", "slice_rows", "confusion_rows"}}
        for key in ("slice_rows", "confusion_rows"):
            metrics[key] = [row[1:] for row in completion[key]]
        runs.append({"position": index, "revision": name, "code_sha": revisions[name], "eval_run_id": run_id,
                     "wall_seconds": elapsed, **json.loads((directory / "resources.json").read_text()),
                     "membership_sha256": digest(split), "metrics_sha256": digest(metrics),
                     "documents": len(manifest["members"]), "test_documents": sum(m["split"] == "test" for m in manifest["members"]),
                     "models": completion["models"], "slice_rows": len(completion["slice_rows"]),
                     "confusion_rows": len(completion["confusion_rows"]), "receipt_directory": str(receipts)})
        print(json.dumps(runs[-1]), flush=True)
    report = {"schema_version": 1, "scope": "PostgreSQL evaluator-only adapter extraction regression",
              "batch_id": batch, "configuration": {"max_docs": max_docs, "bootstrap": bootstrap},
              "revisions": revisions, "python": sys.version, "runs": runs,
              "identical_inputs": len({r["membership_sha256"] for r in runs}) == 1,
              "identical_metrics": len({r["metrics_sha256"] for r in runs}) == 1,
              "median_wall_seconds": {name: statistics.median(r["wall_seconds"] for r in runs if r["revision"] == name)
                                      for name in checkouts},
              "limits": "Four local runs; shared database/OS caches and host contention. CPU/RSS are evaluator process measurements, not PostgreSQL/GPU resources. Excludes build, ingestion, OCR, dbt, triage and human disposition. Not original checkpoint benchmark reproduction or statistical evidence of speedup."}
    report["packages"] = {}
    for package in ("numpy", "spacy", "scikit-learn", "psycopg2-binary"):
        try:
            report["packages"][package] = importlib.metadata.version(package)
        except importlib.metadata.PackageNotFoundError:
            report["packages"][package] = "NOT_INSTALLED"
    (output / "comparison.json").write_text(json.dumps(report, indent=2))
    if not report["identical_inputs"] or not report["identical_metrics"]:
        raise ValueError("Regression mismatch; inspect comparison.json before claiming equivalence")
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--before", type=Path, required=True)
    parser.add_argument("--after", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--batch-id", required=True)
    args = parser.parse_args()
    profile(args.before, args.after, args.output, args.batch_id)
