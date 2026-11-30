"""Workspace entry point; no model or network access is needed to ingest."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from pii_workload.data_plane.artifacts import ArtifactStore
from pii_workload.data_plane.connectors import normalize
from pii_workload.workspace.manifest import Workspace, scoped_path


def ingest(path: Path) -> dict:
    workspace = Workspace.load(path)
    documents, rejected = normalize(workspace)
    # Keep corpus-bearing artifacts local to the workspace, not shared model prompts.
    store = ArtifactStore(scoped_path(workspace.root, ".pii/artifacts"))
    documents_ref = store.put({"schema_version": 1, "kind": "documents",
                               "workspace_id": workspace.workspace_id, "documents": documents})
    quarantine_ref = store.put({"schema_version": 1, "kind": "quarantine",
                                "workspace_id": workspace.workspace_id, "records": rejected})
    total = len(documents) + len(rejected)
    rate = len(rejected) / total if total else None
    hold = not documents or rate is None or rate > workspace.risk["max_quarantine_rate"]
    dataset = {
        "schema_version": 1, "kind": "dataset", "workspace_id": workspace.workspace_id,
        "workspace_manifest_sha256": workspace.manifest_sha256,
        "source_hashes": {source["id"]: source["sha256"] for source in workspace.sources},
        "documents_sha256": documents_ref, "quarantine_sha256": quarantine_ref,
        "accepted_documents": len(documents), "quarantined_records": len(rejected),
        "quarantine_rate": rate, "quality_gate": "HOLD" if hold else "PASS",
        "rights_review": "NOT_VERIFIED", "release_approval": "NOT_VERIFIED",
        "scope": "schema, annotation bounds, duplicate identity and quarantine threshold only",
    }
    digest = store.put(dataset)
    return {"workspace_id": workspace.workspace_id, "dataset_release": digest, **dataset}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["validate", "ingest"])
    parser.add_argument("--workspace", type=Path, required=True)
    args = parser.parse_args(argv)
    if args.command == "validate":
        workspace = Workspace.load(args.workspace)
        print(json.dumps({"workspace_id": workspace.workspace_id,
                          "manifest_sha256": workspace.manifest_sha256,
                          "status": "INPUT_CONTRACT_VALID", "release_approval": "NOT_VERIFIED"}))
        return 0
    result = ingest(args.workspace)
    print(json.dumps(result, sort_keys=True))
    return 2 if result["quality_gate"] == "HOLD" else 0


if __name__ == "__main__":
    raise SystemExit(main())
