import pytest

from pii_workload.runtime.evidence_metrics import summarize_stages


def row(**overrides):
    return {"batch_id": "b", "eval_run_id": "e", "status": "SUCCEEDED",
            "elapsed_seconds": 2, "cpu_user_seconds": 1, "cpu_system_seconds": 0.5,
            "peak_rss_kib": 100, **overrides}


def test_empty_is_unverified():
    result = summarize_stages([], "b", "e")
    assert result["attempts"] == 0
    assert result["summed_attempt_seconds"] is None
    assert result["cpu_seconds"] is None
    assert result["max_child_peak_rss_kib"] is None


def test_scope_and_failed_attempt_cost():
    result = summarize_stages([
        row(), row(status="FAILED"), row(eval_run_id="other"), row(batch_id="other")
    ], "b", "e")
    assert result["attempts"] == 2
    assert result["summed_attempt_seconds"] == 4
    assert result["cpu_seconds"] == 3
    assert result["max_child_peak_rss_kib"] == 100


@pytest.mark.parametrize("value", [None, True, -1, float("nan"), float("inf"), "2", 10**400])
def test_invalid_elapsed_is_not_zero(value):
    result = summarize_stages([row(elapsed_seconds=value)], "b", "e")
    assert result["summed_attempt_seconds"] is None
    assert result["cpu_seconds"] == 1.5


def test_overflow_aggregate_is_unverified():
    result = summarize_stages([row(elapsed_seconds=1e308), row(elapsed_seconds=1e308)], "b", "e")
    assert result["summed_attempt_seconds"] is None
