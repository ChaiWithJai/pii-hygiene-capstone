"""Record one immutable process measurement; never imply warehouse/GPU coverage.

Usage: python -m scripts.profile_workload --output run.json --label before -- COMMAND
The command's exit status is preserved. Existing records are never overwritten.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import resource
import subprocess
import time
from datetime import UTC, datetime
from pathlib import Path


def git_identity(root: Path) -> dict:
    def git(*args: str) -> bytes:
        return subprocess.check_output(["git", *args], cwd=root)

    status = git("status", "--porcelain")
    digest = hashlib.sha256(git("diff", "HEAD", "--binary"))
    # Untracked source files are part of the effective build, not just HEAD.
    for name in git("ls-files", "--others", "--exclude-standard", "-z").split(b"\0"):
        if name:
            digest.update(name + b"\0")
            digest.update((root / os.fsdecode(name)).read_bytes())
    return {
        "code_sha": git("rev-parse", "HEAD").decode().strip(),
        "dirty": bool(status),
        "working_changes_sha256": digest.hexdigest(),
    }


def measure(command: list[str], output: Path, label: str, root: Path) -> int:
    if not command:
        raise ValueError("a command is required")
    output.parent.mkdir(parents=True, exist_ok=True)
    # Reserve before execution: retries must use a new record, not repeat side effects.
    with output.open("x", encoding="utf-8") as handle:
        record = {
            "schema_version": 1,
            "label": label,
            "command": command,
            "cwd": str(root.resolve()),
            "build": git_identity(root),
            "started_at": datetime.now(UTC).isoformat(),
            "status": "RUNNING",
            "measurement_scope": "child process and waited descendants only",
            "external_services": "NOT_VERIFIED",
            "gpu": "NOT_VERIFIED",
        }
        handle.write(json.dumps(record, sort_keys=True) + "\n")
        handle.flush()
        os.fsync(handle.fileno())
        before = resource.getrusage(resource.RUSAGE_CHILDREN)
        started = time.monotonic()
        try:
            process = subprocess.Popen(command, cwd=root)
        except OSError as exc:
            record.update(
                status="ERROR",
                error_type=type(exc).__name__,
                finished_at=datetime.now(UTC).isoformat(),
                elapsed_seconds=time.monotonic() - started,
                exit_code=127,
            )
            handle.write(json.dumps(record, sort_keys=True) + "\n")
            handle.flush()
            os.fsync(handle.fileno())
            return 127
        _, status, usage = os.wait4(process.pid, 0)
        process.returncode = os.waitstatus_to_exitcode(status)
        after = resource.getrusage(resource.RUSAGE_CHILDREN)
        record.update(
            status="PASS" if process.returncode == 0 else "FAIL",
            finished_at=datetime.now(UTC).isoformat(),
            elapsed_seconds=time.monotonic() - started,
            exit_code=process.returncode,
            cpu_user_seconds=after.ru_utime - before.ru_utime,
            cpu_system_seconds=after.ru_stime - before.ru_stime,
            peak_rss_kib=usage.ru_maxrss,
            rss_semantics="Linux wait4 high-water mark; not simultaneous process-tree sum",
        )
        # Append-only journal retains the start record if execution is interrupted.
        handle.write(json.dumps(record, sort_keys=True) + "\n")
        handle.flush()
        os.fsync(handle.fileno())
    return process.returncode if process.returncode >= 0 else 128 - process.returncode


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--label", required=True)
    parser.add_argument("command", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    command = args.command[1:] if args.command[:1] == ["--"] else args.command
    return measure(command, args.output, args.label, Path.cwd())


if __name__ == "__main__":
    raise SystemExit(main())
