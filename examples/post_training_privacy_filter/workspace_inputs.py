"""Resolve governed training inputs without importing PyTorch or loading a model."""

import argparse
import json
from collections import Counter
from pathlib import Path

from pii_workload.data_plane.artifacts import ArtifactStore
from pii_workload.data_plane.splits import verified_split_documents
from pii_workload.workspace.manifest import Workspace, content_hash, scoped_path


def load_workspace_inputs(path, dataset_ref, split_ref):
    workspace = Workspace.load(Path(path))
    store = ArtifactStore(scoped_path(workspace.root, ".pii/artifacts"))
    partitions = verified_split_documents(store, dataset_ref, split_ref,
                                          workspace.workspace_id, workspace.manifest_sha256)
    if not partitions["train"] or not partitions["test"]:
        raise ValueError("training requires nonempty frozen train and test partitions")
    samples, counts = {}, {}
    for partition, documents in partitions.items():
        samples[partition] = {}
        counts[partition] = Counter()
        for document in documents:
            source = document["provenance"]["source_id"]
            text = document["text"]
            spans = [{**span, "value": text[span["start"]:span["end"]]} for span in document["spans"]]
            samples[partition][document["document_key"]] = (source, text, spans)
            counts[partition][source] += 1
    receipt = {
        "schema_version": 1, "kind": "training_inputs", "workspace_id": workspace.workspace_id,
        "workspace_manifest_sha256": workspace.manifest_sha256,
        "dataset_release": dataset_ref, "split_manifest_sha256": split_ref,
        "source_hashes": store.get(dataset_ref)["source_hashes"],
        "members": {name: [{"document_key": doc["document_key"], "input_sha256": content_hash(doc)}
                           for doc in documents] for name, documents in partitions.items()},
        "placeholder_instantiation": "NOT_PERFORMED", "subsampling": "NOT_PERFORMED",
        "validation_usage": "reserved; not used by current fixed-epoch trainer",
        "human_release_approval": "NOT_VERIFIED",
    }
    digest = store.put(receipt)
    return samples, counts, {**receipt, "training_inputs_sha256": digest}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", type=Path, required=True)
    parser.add_argument("--dataset-release", required=True)
    parser.add_argument("--split-manifest", required=True)
    args = parser.parse_args()
    _, counts, receipt = load_workspace_inputs(args.workspace, args.dataset_release, args.split_manifest)
    print(json.dumps({"training_inputs_sha256": receipt["training_inputs_sha256"],
                      "partition_counts": counts, "training_execution": "NOT_PERFORMED"}))


if __name__ == "__main__":
    main()
