"""Compatibility entry point for the reference privacy-filter workload."""

import importlib
import runpy
import sys

if __name__ == "__main__":
    runpy.run_module("examples.post_training_privacy_filter.finetune_privacy_filter", run_name="__main__")
else:
    sys.modules[__name__] = importlib.import_module("examples.post_training_privacy_filter.finetune_privacy_filter")
