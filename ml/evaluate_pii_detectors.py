"""Compatibility entry point for the PostgreSQL dogfood evaluation adapter."""

import sys

from examples.post_training_privacy_filter import warehouse_evaluation as evaluation

if __name__ == "__main__":
    raise SystemExit(evaluation.main())

# Preserve legacy imports and warehouse-local monkeypatches during migration.
sys.modules[__name__] = evaluation
