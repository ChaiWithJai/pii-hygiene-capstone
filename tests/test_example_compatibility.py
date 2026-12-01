import importlib
import subprocess
import sys

import pytest


@pytest.mark.parametrize("name", ["cue_detector", "privacy_scoring", "redaction_policy",
                                 "redaction_arbitrage", "boundary_arbitrage"])
def test_legacy_import_is_exact_example_module(name):
    legacy = importlib.import_module(f"ml.{name}")
    example = importlib.import_module(f"examples.post_training_privacy_filter.{name}")
    assert legacy is example
    assert sys.modules[f"ml.{name}"] is example


def test_legacy_and_example_report_commands_match():
    outputs = [subprocess.run([sys.executable, "-m", module, "--help"],
                              check=True, capture_output=True, text=True).stdout
               for module in ("ml.report_privacy_benchmark",
                              "examples.post_training_privacy_filter.report_privacy_benchmark")]
    assert outputs[0] == outputs[1]
