"""Record execution implementation identity, not inferred deployment claims."""

import platform
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

from pii_workload.workspace.manifest import file_hash


def workload_identity(component, source_files):
    dependencies = {}
    for package in ("numpy",):
        try:
            dependencies[package] = version(package)
        except PackageNotFoundError:
            dependencies[package] = "NOT_INSTALLED"
    return {"component": component,
            "source_sha256": {name: file_hash(Path(path)) for name, path in source_files.items()},
            "python": platform.python_version(), "dependencies": dependencies,
            "container_digest": "NOT_VERIFIED", "deployment_target": "local_process"}
