"""Content-addressed local storage with atomic publication and hash verification."""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
from pathlib import Path
from typing import Any

from pii_workload.workspace.manifest import SHA256, canonical_bytes


class ArtifactStore:
    def __init__(self, root: Path):
        self.root = root.resolve()
        self.root.mkdir(parents=True, exist_ok=True)

    def path(self, digest: str) -> Path:
        if not isinstance(digest, str) or not SHA256.fullmatch(digest):
            raise ValueError("invalid artifact digest")
        return self.root / digest[:2] / digest

    def put(self, value: Any) -> str:
        data = canonical_bytes(value)
        digest = hashlib.sha256(data).hexdigest()
        target = self.path(digest)
        target.parent.mkdir(parents=True, exist_ok=True)
        descriptor, name = tempfile.mkstemp(dir=target.parent, prefix=".pending-")
        try:
            with os.fdopen(descriptor, "wb") as stream:
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            try:
                os.link(name, target)  # atomic create; never replace an existing artifact
            except FileExistsError:
                if target.read_bytes() != data:
                    raise ValueError("existing artifact is corrupt") from None
            directory = os.open(target.parent, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
        finally:
            Path(name).unlink(missing_ok=True)
        return digest

    def get(self, digest: str) -> Any:
        data = self.path(digest).read_bytes()
        if hashlib.sha256(data).hexdigest() != digest:
            raise ValueError("artifact hash mismatch")
        value = json.loads(data)
        if canonical_bytes(value) != data:
            raise ValueError("artifact is not canonical JSON")
        return value
