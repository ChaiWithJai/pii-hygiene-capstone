"""Inventory original benchmark inputs without loading checkpoints or corpus text."""

import argparse
import hashlib
import json
from pathlib import Path

REQUIRED = {
    "corrected_corpus": "pii-all-corrected.parquet",
    "predictions": "pii-holdout/predictions.jsonl",
    "corrected_adapter": "pii-all-corrected-lora/head.pt",
    "raw_adapter": "pii-raw-label-lora/head.pt",
    "per_dataset_adapter": "pii-per-dataset-lora/head.pt",
    "policy_results": "pii-holdout/arbitrage_final.json",
}


def inventory(root):
    artifacts = {}
    for role, relative in REQUIRED.items():
        path = root / relative
        item = {"relative_path": relative, "status": "MISSING", "sha256": None}
        if path.is_file():
            digest = hashlib.sha256()
            with path.open("rb") as stream:
                for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                    digest.update(chunk)
            item.update(status="PRESENT_IDENTITY_NOT_VERIFIED", sha256=digest.hexdigest())
        artifacts[role] = item
    return {"schema_version": 1, "kind": "reference_benchmark_preflight",
            "artifact_root": str(root.resolve()), "artifacts": artifacts,
            "missing_roles": [role for role, item in artifacts.items() if item["status"] == "MISSING"],
            "original_benchmark_reproduced": "NOT_VERIFIED",
            "limits": ["Presence and current hashes do not establish original artifact identity.",
                       "No authoritative original hash manifest is available in the recorded baseline.",
                       "No checkpoint loading, scoring, training or prediction-content inspection is performed.",
                       "Corpus membership, split, annotation policy and runtime parity remain unverified."]}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--artifact-root", type=Path, default=Path("/tmp/opencode"))
    args = parser.parse_args()
    result = inventory(args.artifact_root)
    print(json.dumps(result, indent=2))
    raise SystemExit(2 if result["missing_roles"] else 0)
