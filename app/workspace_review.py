"""Read-only metadata projection for the Streamlit adapter."""

from pii_workload.data_plane.artifacts import ArtifactStore
from pii_workload.governance_plane.candidates import inspect_candidate
from pii_workload.governance_plane.evidence_graph import inspect_artifact
from pii_workload.workspace.manifest import Workspace, scoped_path


def review_artifact(manifest_path, artifact_sha256):
    workspace = Workspace.load(manifest_path, verify_sources=False)
    root = scoped_path(workspace.root, ".pii/artifacts")
    if not root.is_dir():
        raise ValueError("workspace artifact store is absent")
    store = ArtifactStore(root)
    artifact = store.get(artifact_sha256)
    if isinstance(artifact, dict) and artifact.get("kind") == "release_candidate":
        return inspect_candidate(workspace, store, artifact_sha256)
    return inspect_artifact(workspace, store, artifact_sha256)
