"""Create a private workspace from explicit user decisions, never demo defaults."""

import hashlib
import json
import os
import stat
import tempfile
from pathlib import Path

from pii_workload.agent_plane.preparation import prepare_corpus, render_preparation
from pii_workload.data_plane.artifacts import ArtifactStore
from pii_workload.data_plane.experiments import builtin_detectors
from pii_workload.data_plane.policies import builtin_policies
from pii_workload.workspace.manifest import Workspace, file_hash


def _private_write(path, data):
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())


def copy_verified(source, target):
    if not stat.S_ISREG(source.lstat().st_mode):
        raise ValueError("source must be a regular file, not a symlink")
    before = file_hash(source)
    digest = hashlib.sha256()
    # O_NOFOLLOW also rejects a source replaced with a symlink after lstat.
    with os.fdopen(os.open(source, os.O_RDONLY | os.O_NOFOLLOW), "rb") as reader:
        if not stat.S_ISREG(os.fstat(reader.fileno()).st_mode):
            raise ValueError("source must be a regular file")
        with os.fdopen(os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as writer:
            for chunk in iter(lambda: reader.read(1024 * 1024), b""):
                writer.write(chunk)
                digest.update(chunk)
            writer.flush()
            os.fsync(writer.fileno())
    copied = digest.hexdigest()
    if before != copied or file_hash(source) != copied or file_hash(target) != copied:
        raise ValueError("source changed during copy; initialization incomplete")
    return copied


def initialize_workspace(directory: Path, source: Path, contract: dict, *, source_format: str):
    required = {"workspace_id", "intended_use", "rights", "fields", "taxonomy", "risk"}
    if not isinstance(contract, dict) or set(contract) != required:
        raise ValueError("init contract requires exactly workspace_id, intended_use, rights, fields, taxonomy, risk")
    if source_format not in {"jsonl", "csv", "parquet"}:
        raise ValueError("unsupported connector")
    if not stat.S_ISREG(source.lstat().st_mode):
        raise ValueError("source must be a regular file, not a symlink")
    payload = {"schema_version": 1, "workspace_id": contract["workspace_id"],
               "intended_use": contract["intended_use"], "human_approval_required": True,
               "taxonomy": contract["taxonomy"], "risk": contract["risk"],
               "detectors": builtin_detectors(), "policies": builtin_policies(),
               "sources": [{"id": "corpus", "path": f"corpus.{source_format}",
                            "sha256": "0" * 64, "format": source_format,
                            "rights": contract["rights"], "fields": contract["fields"]}]}
    # Reuse the canonical validator before creating a user's destination.
    with tempfile.TemporaryDirectory(prefix="pii-init-contract-") as validation_dir:
        validation = Path(validation_dir) / "workspace.json"
        _private_write(validation, json.dumps(payload))
        Workspace.load(validation, verify_sources=False)
    # Do not resolve first: an existing symlink is also an existing destination.
    directory.mkdir(mode=0o700, parents=True, exist_ok=False)
    directory = directory.resolve()
    copied = directory / payload["sources"][0]["path"]
    payload["sources"][0]["sha256"] = copy_verified(source, copied)
    manifest = directory / "workspace.json"
    _private_write(manifest, json.dumps(payload, indent=2))
    workspace = Workspace.load(manifest)
    store = ArtifactStore(directory / ".pii/artifacts")
    preparation = prepare_corpus(workspace, store)
    report_path = directory / "preparation.txt"
    _private_write(report_path, render_preparation(store.get(preparation)) + "\n")
    result = {"workspace": str(manifest), "report": str(report_path),
              "preparation_sha256": preparation, "source_sha256": payload["sources"][0]["sha256"],
              "status": "PREPARED", "execution": "NOT_STARTED", "release_approval": "NOT_VERIFIED"}
    _private_write(directory / "initialization.json", json.dumps(result, indent=2))
    return result
