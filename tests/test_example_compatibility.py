import csv
import importlib
import json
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


def test_reference_scoring_and_report_outputs_survive_relocation(tmp_path):
    """Synthetic golden contract, not reproduction of the original heldout run."""
    from examples.post_training_privacy_filter.privacy_scoring import score

    # One fully removed span, one partially removed span, and an unannotated
    # character masked in a negative document. Model/policy origin is not inferred.
    scores = score(["ABcd", "EFgh", "none"],
                   [[{"start": 0, "end": 2, "label": "EMAIL"}],
                    [{"start": 0, "end": 2, "label": "EMAIL"}], []],
                   [[(0, 2)], [(0, 1)], [(0, 1)]])
    assert scores == {"positive_documents": 2, "fully_redacted_documents": 1,
                      "support": {"EMAIL": 2, "P020": 2, "all": 2},
                      "removed": {"EMAIL": 1, "P020": 1, "all": 1},
                      "partial": {"EMAIL": 1, "P020": 1, "all": 1},
                      "unannotated_characters": 8, "unannotated_characters_removed": 1}
    metrics = tmp_path / "metrics.json"
    metrics.write_text(json.dumps({"benchmarks": {"synthetic_reference": {"all": scores}}}))
    outputs, matrices = [], []
    for index, module in enumerate(("ml.report_privacy_benchmark",
                                   "examples.post_training_privacy_filter.report_privacy_benchmark")):
        matrix = tmp_path / f"matrix-{index}.csv"
        outputs.append(subprocess.run([sys.executable, "-m", module, "--matrix", str(matrix), str(metrics)],
                                      check=True, capture_output=True, text=True).stdout)
        matrices.append(matrix.read_bytes())
    assert outputs[0] == outputs[1]
    assert "50.00% | 50.00% | 12.50%" in outputs[0]
    assert matrices[0] == matrices[1]
    with (tmp_path / "matrix-0.csv").open() as handle:
        rows = list(csv.DictReader(handle))
    assert len(rows) == 79
    email = next(row for row in rows if row["matrix_id"] == "P020")
    assert (email["support"], email["removed"], email["partial"], email["full_removal_rate"]) == ("2", "1", "1", "0.5")
    absent = next(row for row in rows if row["matrix_id"] == "P001")
    assert absent["full_removal_rate"] == ""


def test_benchmark_preflight_never_equates_presence_with_reproduction(tmp_path):
    from examples.post_training_privacy_filter.benchmark_preflight import REQUIRED, inventory
    missing = inventory(tmp_path)
    assert missing["artifacts"]["corrected_corpus"]["relative_path"] == "pii-all-corrected.parquet"
    assert set(missing["missing_roles"]) == set(REQUIRED)
    protocol = missing["sampling_protocol"]
    assert protocol["actual_document_membership"] == "NOT_VERIFIED"
    assert protocol["overlaps"] == [
        {"left": "development", "right": "confirmation", "overlapping_positions_per_source": 256},
        {"left": "development", "right": "holdout", "overlapping_positions_per_source": 0},
        {"left": "confirmation", "right": "holdout", "overlapping_positions_per_source": 0},
    ]
    for relative in REQUIRED.values():
        path = tmp_path / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"synthetic placeholder, not a checkpoint")
    found = inventory(tmp_path)
    assert found["missing_roles"] == []
    assert found["original_benchmark_reproduced"] == "NOT_VERIFIED"
    assert all(a["status"] == "PRESENT_IDENTITY_NOT_VERIFIED" for a in found["artifacts"].values())
    assert all(len(a["sha256"]) == 64 for a in found["artifacts"].values())
