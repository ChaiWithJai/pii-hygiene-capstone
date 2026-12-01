"""First-use help teaches its own step, not the entire workflow."""

from pathlib import Path

import pytest

from pii_workload.__main__ import main
from pii_workload.cli import build_parser


def test_prepare_help_is_scoped(capsys):
    with pytest.raises(SystemExit) as stopped:
        main(["prepare", "--help"])
    assert stopped.value.code == 0
    help_text = capsys.readouterr().out
    assert "--source" in help_text
    assert "--text-field" in help_text
    assert "private masking preview" in help_text
    assert "--approve-plan" not in help_text
    assert "--split-manifest" not in help_text
    assert "--status" not in help_text


def test_current_preview_and_helper_flags_are_preserved():
    parser = build_parser()
    preview = parser.parse_args(["preview", "--compare", "--sample-sha256", "sample",
                                 "--annotation-sha256", "annotation"])
    assert preview.compare and preview.sample_sha256 == "sample"
    assert preview.annotation_sha256 == "annotation"
    assert preview.bootstrap == 1000
    helper = parser.parse_args(["prepare", "--source", "corpus.csv", "--endpoint", "local",
                                "--model", "helper", "--helper-report", "receipt.json"])
    assert helper.helper_report == Path("receipt.json")
    assert helper.source == Path("corpus.csv")


def test_cross_command_flags_are_not_silently_ignored():
    with pytest.raises(SystemExit) as stopped:
        build_parser().parse_args(["prepare", "--approve-plan", "anything"])
    assert stopped.value.code == 2
