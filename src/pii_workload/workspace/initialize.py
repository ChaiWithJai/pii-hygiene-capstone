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
from pii_workload.workspace.manifest import Workspace, file_hash, identifier


def collect_contract(*, ask=None, emit=print):
    """Gather explicit choices without writing, guessing labels, or choosing thresholds."""
    ask = ask or input
    emit("Local workspace setup. No experiment runs. Enter :q to cancel without creating a workspace.")
    emit("If you do not know these decisions yet, cancel and use prepare --source for local inspection.")

    def required(prompt):
        while True:
            value = ask(prompt).strip()
            if value == ":q":
                raise ValueError("Setup cancelled; no workspace created")
            if value:
                return value
            emit("An explicit value is required; :q cancels.")

    workspace_id = required("Workspace ID (letters, digits, dots, underscores or hyphens): ")
    identifier(workspace_id)
    intended_use = required("What will this dataset be used for? ")
    rights = required("Why may you use this corpus? (declaration, not verified permission): ")
    emit("Map source column names. Text must already be a string; this setup does not flatten or join tokens.")
    fields = {key: required(prompt) for key, prompt in (
        ("id", "Document ID column: "), ("text", "Training text column: "),
        ("spans", "Annotation spans column (missing values remain unknown, not empty labels): "))}
    taxonomy = {}
    emit("Define the labels you intend to evaluate; use exact label IDs, not guessed mappings.")
    while True:
        label = required("Label ID: ")
        identifier(label)
        if label in taxonomy:
            emit("That label already exists; choose a distinct ID.")
            continue
        taxonomy[label] = required("What does this label mean? ")
        another = required("Add another label? Type yes or no: ").lower()
        while another not in {"yes", "no"}:
            another = required("Please type yes or no (:q cancels): ").lower()
        if another == "no":
            break
    risk = {}
    for key, explanation in (
        ("max_leakage_rate", "Maximum residual annotated-character fraction after masking"),
        ("max_utility_loss", "Maximum masked fraction of unannotated characters (utility proxy, not training quality)"),
        ("max_quarantine_rate", "Maximum fraction of records quarantined by validation"),
    ):
        while True:
            answer = required(explanation + " [0..1, no default]: ")
            try:
                value = float(answer)
            except ValueError:
                emit("Enter a finite number from 0 to 1, or :q to cancel.")
                continue
            if not 0 <= value <= 1:
                emit("Enter a finite number from 0 to 1, or :q to cancel.")
                continue
            risk[key] = value
            break
    contract = {"workspace_id": workspace_id, "intended_use": intended_use, "rights": rights,
                "fields": fields, "taxonomy": taxonomy, "risk": risk}
    emit("Review your decisions (no source data copied yet):\n" + json.dumps(contract, indent=2))
    if required("Type CREATE to copy the source into a new private workspace, or :q to cancel: ") != "CREATE":
        raise ValueError("Setup not confirmed; no workspace created")
    return contract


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
