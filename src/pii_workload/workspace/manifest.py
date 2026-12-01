"""Load explicit, versioned inputs; declarations are never runtime evidence."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Any

IDENTIFIER = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,127}\Z")
SHA256 = re.compile(r"[0-9a-f]{64}\Z")


def canonical_bytes(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def content_hash(value: Any) -> str:
    return hashlib.sha256(canonical_bytes(value)).hexdigest()


def file_hash(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def identifier(value: Any) -> str:
    if not isinstance(value, str) or not IDENTIFIER.fullmatch(value):
        raise ValueError(f"invalid identifier: {value!r}")
    return value


def scoped_path(root: Path, relative: str) -> Path:
    if not isinstance(relative, str) or not relative or Path(relative).is_absolute():
        raise ValueError("workspace paths must be nonempty and relative")
    path = (root / relative).resolve()
    if not path.is_relative_to(root.resolve()):
        raise ValueError("path escapes workspace")
    return path


def _freeze(value: Any) -> Any:
    if isinstance(value, dict):
        return MappingProxyType({key: _freeze(item) for key, item in value.items()})
    if isinstance(value, list):
        return tuple(_freeze(item) for item in value)
    return value


@dataclass(frozen=True, init=False)
class Workspace:
    root: Path
    workspace_id: str
    manifest_sha256: str
    intended_use: str
    sources: tuple[dict, ...]
    taxonomy: dict
    risk: dict
    detectors: tuple[dict, ...]
    policies: tuple[dict, ...]
    sources_verified: bool

    def __init__(self, *args, **kwargs):
        raise TypeError("use Workspace.load() to validate the contract")

    @classmethod
    def load(cls, path: Path, *, verify_sources: bool = True) -> Workspace:
        payload = json.loads(path.read_text())
        required = {"schema_version", "workspace_id", "intended_use", "sources", "taxonomy",
                    "risk", "detectors", "policies", "human_approval_required"}
        if not isinstance(payload, dict) or set(payload) != required:
            raise ValueError("workspace has missing or unknown fields")
        if type(payload["schema_version"]) is not int or payload["schema_version"] != 1:
            raise ValueError("unsupported workspace schema")
        if payload["human_approval_required"] is not True:
            raise ValueError("human approval cannot be disabled")
        identifier(payload["workspace_id"])
        if not isinstance(payload["intended_use"], str) or not payload["intended_use"].strip():
            raise ValueError("intended use is required")
        taxonomy = payload["taxonomy"]
        if not isinstance(taxonomy, dict) or not taxonomy:
            raise ValueError("taxonomy is required")
        for label, description in taxonomy.items():
            identifier(label)
            if not isinstance(description, str) or not description.strip():
                raise ValueError("taxonomy labels need descriptions")
        risk = payload["risk"]
        if not isinstance(risk, dict) or set(risk) != {"max_leakage_rate", "max_utility_loss", "max_quarantine_rate"}:
            raise ValueError("explicit risk thresholds are required")
        if any(type(value) not in (int, float) or not 0 <= value <= 1 for value in risk.values()):
            raise ValueError("risk thresholds must be finite probabilities")
        root = path.resolve().parent
        sources = payload["sources"]
        if not isinstance(sources, list) or not sources:
            raise ValueError("at least one source is required")
        ids = set()
        for source in sources:
            if not isinstance(source, dict) or set(source) != {"id", "path", "sha256", "format", "rights", "fields"}:
                raise ValueError("invalid source contract")
            key = identifier(source["id"])
            if key in ids:
                raise ValueError("duplicate source id")
            ids.add(key)
            if source["format"] not in {"jsonl", "csv", "parquet"}:
                raise ValueError("unsupported connector")
            if not isinstance(source["rights"], str) or not source["rights"].strip():
                raise ValueError("source rights declaration required")
            if not isinstance(source["sha256"], str) or not SHA256.fullmatch(source["sha256"]):
                raise ValueError("source content hash required")
            fields = source["fields"]
            if not isinstance(fields, dict) or set(fields) != {"id", "text", "spans"}:
                raise ValueError("explicit document-grain field mapping required")
            if any(not isinstance(v, str) or not v for v in fields.values()):
                raise ValueError("field names must be nonempty strings")
            source_path = scoped_path(root, source["path"])
            if verify_sources and file_hash(source_path) != source["sha256"]:
                raise ValueError(f"source hash mismatch: {key}")
        for collection in (payload["detectors"], payload["policies"]):
            if not isinstance(collection, list):
                raise ValueError("registries must be lists")
            names = set()
            for entry in collection:
                if not isinstance(entry, dict) or set(entry) != {"id", "version", "implementation", "sha256"}:
                    raise ValueError("invalid registry entry")
                name = identifier(entry["id"])
                identifier(entry["version"])
                if name in names:
                    raise ValueError("duplicate registry id")
                names.add(name)
                if not isinstance(entry["sha256"], str) or not SHA256.fullmatch(entry["sha256"]):
                    raise ValueError("registry content hash required")
                identifier(entry["implementation"])
        instance = object.__new__(cls)
        values = {"root": root, "workspace_id": payload["workspace_id"],
                  "manifest_sha256": content_hash(payload), "intended_use": payload["intended_use"],
                  "sources": sources, "taxonomy": taxonomy, "risk": risk,
                  "detectors": payload["detectors"], "policies": payload["policies"],
                  "sources_verified": verify_sources}
        for key, value in values.items():
            object.__setattr__(instance, key, _freeze(value))
        return instance
