"""Fail closed on missing, stale, empty or nonpassing dbt test evidence."""

from __future__ import annotations

import json
from pathlib import Path


def classify_tests(exit_code: int, artifact: Path, started_timestamp: float) -> dict:
    finding = {"status": "FAIL", "tests_passed": 0, "tests_failed": 0,
               "reason": "missing_or_stale_artifact", "invocation_id": None}
    if not artifact.is_file() or artifact.stat().st_mtime < started_timestamp:
        return finding
    try:
        payload = json.loads(artifact.read_text())
        results = payload["results"]
        invocation = payload["metadata"]["invocation_id"]
        if not isinstance(invocation, str) or not invocation:
            raise ValueError("missing invocation")
        if not isinstance(results, list) or not results:
            raise ValueError("empty result list")
        seen = set()
        for row in results:
            key = row["unique_id"]
            if not isinstance(key, str) or not key.startswith("test.") or key in seen:
                raise ValueError("non-test or duplicate result")
            seen.add(key)
            if row["status"] == "pass":
                finding["tests_passed"] += 1
            else:
                finding["tests_failed"] += 1
        finding["invocation_id"] = invocation
    except (KeyError, TypeError, ValueError):
        finding["reason"] = "malformed_test_artifact"
        return finding
    passed = exit_code == 0 and finding["tests_failed"] == 0
    finding.update(status="PASS" if passed else "FAIL",
                   reason="verified_test_results" if passed else "nonpassing_test_run")
    return finding
