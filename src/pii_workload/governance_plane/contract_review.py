"""Canonical advisory judges over a verified workspace release candidate."""

import argparse
from dataclasses import asdict, replace
from datetime import UTC, datetime
from pathlib import Path

from pii_workload.data_plane.artifacts import ArtifactStore
from pii_workload.data_plane.splits import verified_split_documents
from pii_workload.governance_plane.candidates import inspect_candidate
from pii_workload.governance_plane.contract_types import overall_verdict
from pii_workload.governance_plane.prd_product_agent import evaluate_prd
from pii_workload.governance_plane.requirement_inventory import canonical_path
from pii_workload.governance_plane.rfc_architecture_agent import evaluate_rfc
from pii_workload.workspace.manifest import Workspace, file_hash, scoped_path


def run_opencode_review(*args):
    # The warehouse/OpenCode adapter is optional for standalone installations.
    try:
        from agent.contract_review import run_opencode_review as run
    except ImportError:
        return "UNAVAILABLE", None, "Checkout OpenCode adapter is not installed."
    return run(*args)


def measured_bundle(partitions, simulation_ref):
    """Project only facts established by the verified candidate graph."""
    return {
        "data_quality": {"validated_documents": sum(len(rows) for rows in partitions.values())},
        "ml": {"group_aware_split": True},
        "policy": {"model_metric_separated_from_policy_metric": True,
                   "strategy_present": True, "strategy_sha256": simulation_ref},
    }


def review_candidate(workspace, store, candidate_ref, *, phase="final", narrative=False):
    if phase not in ("preliminary", "final"):
        raise ValueError("invalid phase")
    projection = inspect_candidate(workspace, store, candidate_ref)
    release = projection["release_tuple"]
    partitions = verified_split_documents(store, release["dataset_release"],
                                          release["split_manifest_sha256"],
                                          workspace.workspace_id, workspace.manifest_sha256)
    simulation_ref = projection["rows"][0]["simulation_sha256"]
    bundle = measured_bundle(partitions, simulation_ref)
    bundle.update({"phase": phase, "workspace_candidate": candidate_ref,
                   "release_sha256": projection["release_sha256"],
                   "release_binding_findings": projection["findings"],
                   "human_review": {"status": "NOT_VERIFIED"},
                   "measurement_limits": {
                       "detector_reexecution": "NOT_PERFORMED",
                       "original_checkpoint_benchmark": "NOT_VERIFIED",
                       "authenticated_disposition": "NOT_VERIFIED",
                       "second_workspace_adoption": "NOT_VERIFIED"}})
    bundle_ref = store.put(bundle)
    reviews = {}
    for kind, evaluate in (("prd", evaluate_prd), ("rfc", evaluate_rfc)):
        document = canonical_path(kind)
        canonical = document.read_text()
        findings = evaluate(bundle)
        # Verified compatibility is necessary, not sufficient, for the broader
        # workspace contracts (rights, runtime provenance and humans remain open).
        scoped_ids = {"PRD-RELEASE-001", "RFC-WORKSPACE-001", "RFC-IDENTITY-001"}
        broken = any(item["result"] == "FAIL" for item in projection["findings"])
        findings = [replace(item, result="FAIL" if broken else "NOT_VERIFIED",
                            explanation=("Release binding verification failed." if broken else
                                         "Local release bindings inspected; full workspace execution, rights, "
                                         "container/schema provenance and authenticated disposition remain unverified."),
                            evidence=("release_binding_findings", "workspace_candidate"),
                            remediation="Resolve binding findings and supply missing runtime and governance evidence.")
                    if item.requirement_id in scoped_ids else item for item in findings]
        status, session, text = ("NOT_REQUESTED", None, "")
        if narrative:
            status, session, text = run_opencode_review(kind, canonical, bundle, findings)
        report = {"schema_version": 1, "kind": "workspace_contract_review", "agent": kind,
                  "phase": phase, "candidate_sha256": candidate_ref,
                  "release_sha256": projection["release_sha256"],
                  "evidence_sha256": bundle_ref, "canonical_document_sha256": file_hash(document),
                  "canonical_snapshot_sha256": store.put({"document": canonical}),
                  "verdict": overall_verdict(findings),
                  "findings": [asdict(item) for item in findings],
                  "narrative_status": status, "session_id": session, "narrative": text,
                  "authority": "ADVISORY", "release_approval": "NOT_VERIFIED"}
        reviews[kind] = store.put(report)
    return store.put({"schema_version": 1, "kind": "workspace_contract_checkpoint",
                      "phase": phase, "candidate_sha256": candidate_ref,
                      "release_sha256": projection["release_sha256"],
                      "created_at": datetime.now(UTC).isoformat(),
                      "reviews": reviews, "evidence_sha256": bundle_ref,
                      "release_approval": "NOT_VERIFIED"})


def main():
    import json
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", type=Path, required=True)
    parser.add_argument("--candidate", required=True)
    parser.add_argument("--phase", choices=("preliminary", "final"), default="final")
    parser.add_argument("--narrative", action="store_true",
                        help="Send only measured metadata and canonical contracts to OpenCode")
    args = parser.parse_args()
    workspace = Workspace.load(args.workspace)
    store = ArtifactStore(scoped_path(workspace.root, ".pii/artifacts"))
    digest = review_candidate(workspace, store, args.candidate, phase=args.phase, narrative=args.narrative)
    print(json.dumps({"checkpoint_sha256": digest, **store.get(digest)}))


if __name__ == "__main__":
    main()
