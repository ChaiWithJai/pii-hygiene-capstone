"""Compatibility entry point; evaluation belongs to the workload data plane."""

import sys

from pii_workload.data_plane import evaluation

if __name__ == "__main__":
    raise SystemExit(evaluation.main())

# Preserve existing imports and monkeypatch behavior during consumer migration.
sys.modules[__name__] = evaluation
