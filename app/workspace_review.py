"""Read-only metadata projection for the Streamlit adapter."""

import hashlib

from pii_workload.data_plane.artifacts import ArtifactStore
from pii_workload.governance_plane.candidates import inspect_candidate
from pii_workload.governance_plane.evidence_graph import inspect_artifact
from pii_workload.governance_plane.experiment_review import execution_review
from pii_workload.workspace.manifest import Workspace, scoped_path


def review_artifact(manifest_path, artifact_sha256):
    workspace = Workspace.load(manifest_path, verify_sources=False)
    root = scoped_path(workspace.root, ".pii/artifacts")
    if not root.is_dir():
        raise ValueError("workspace artifact store is absent")
    store = ArtifactStore(root)
    artifact = store.get(artifact_sha256)
    if isinstance(artifact, dict) and artifact.get("kind") == "experiment_review":
        expected = execution_review(workspace, store, artifact["execution_sha256"])
        if artifact != expected:
            raise ValueError("experiment review differs from measured comparison")
        report = inspect_artifact(workspace, store, artifact["frontier_sha256"])
        report.update({"experiment_review_sha256": artifact_sha256,
                       "review_tasks": artifact["review_tasks"],
                       "execution_profile": store.get(artifact["execution_sha256"]).get("attempt_profile"),
                       "review_scope": artifact["scope"]})
        report["evidence_links"].extend(
            {"kind": kind, "sha256": digest, "local_path": str(store.path(digest))}
            for kind, digest in (("experiment_review", artifact_sha256),
                                 ("execution", artifact["execution_sha256"])))
        return report
    if isinstance(artifact, dict) and artifact.get("kind") == "workspace_contract_checkpoint":
        report = inspect_candidate(workspace, store, artifact["candidate_sha256"])
        if artifact.get("release_sha256") != report["release_sha256"] or artifact.get("phase") not in ("preliminary", "final"):
            raise ValueError("checkpoint release identity or phase mismatch")
        if set(artifact["reviews"]) != {"prd", "rfc"}:
            raise ValueError("checkpoint requires both canonical reviews")
        bundle = store.get(artifact["evidence_sha256"])
        if any(bundle.get(key) != expected for key, expected in (
            ("workspace_candidate", artifact["candidate_sha256"]),
            ("release_sha256", report["release_sha256"]), ("phase", artifact["phase"]))):
            raise ValueError("checkpoint evidence binding mismatch")
        reviews = []
        for kind, digest in artifact["reviews"].items():
            review = store.get(digest)
            expected = {"kind": "workspace_contract_review", "schema_version": 1,
                        "agent": kind, "candidate_sha256": artifact["candidate_sha256"],
                        "release_sha256": report["release_sha256"], "phase": artifact["phase"],
                        "evidence_sha256": artifact["evidence_sha256"], "authority": "ADVISORY"}
            if any(review.get(k) != v for k, v in expected.items()):
                raise ValueError("contract report binding mismatch")
            document = store.get(review["canonical_snapshot_sha256"])["document"]
            if hashlib.sha256(document.encode()).hexdigest() != review["canonical_document_sha256"]:
                raise ValueError("canonical document hash mismatch")
            # These are historical findings, not authenticated reviewer decisions
            # or a re-execution of the contract code in this read-only UI.
            reviews.append({"agent": kind, "report_sha256": digest,
                            "recorded_verdict": review["verdict"], "findings": review["findings"],
                            "narrative_status": review["narrative_status"],
                            "canonical_document_sha256": review["canonical_document_sha256"],
                            "canonical_snapshot_sha256": review["canonical_snapshot_sha256"]})
            report["evidence_links"].append({"kind": f"{kind}_canonical_snapshot",
                                             "sha256": review["canonical_snapshot_sha256"],
                                             "local_path": str(store.path(review["canonical_snapshot_sha256"]))})
        report.update({"contract_checkpoint_sha256": artifact_sha256,
                       "contract_phase": artifact["phase"], "contract_reviews": reviews,
                       "contract_execution_attestation": "NOT_VERIFIED"})
        report["evidence_links"].extend(
            {"kind": name, "sha256": digest, "local_path": str(store.path(digest))}
            for name, digest in [("contract_checkpoint", artifact_sha256),
                                 ("contract_evidence", artifact["evidence_sha256"]),
                                 *artifact["reviews"].items()])
        return report
    if isinstance(artifact, dict) and artifact.get("kind") == "release_candidate":
        return inspect_candidate(workspace, store, artifact_sha256)
    return inspect_artifact(workspace, store, artifact_sha256)
