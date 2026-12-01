"""Scoped process telemetry, not whole-system or critical-path measurements."""

import math


def valid_measurement(value):
    if type(value) not in (int, float):
        return False
    try:
        return math.isfinite(value) and value >= 0
    except OverflowError:
        return False


def summarize_stages(records, batch_id, eval_run_id):
    """Include all attempts; any missing measurement makes its aggregate unknown."""
    selected = [record for record in records if record.get("batch_id") == batch_id
                and record.get("eval_run_id") == eval_run_id]

    def aggregate(fields, operation):
        values = [record.get(field) for record in selected for field in fields]
        if not values or not all(valid_measurement(value) for value in values):
            return None
        result = operation(values)
        return result if valid_measurement(result) else None

    return {
        "attempts": len(selected),
        "summed_attempt_seconds": aggregate(("elapsed_seconds",), sum),
        "cpu_seconds": aggregate(("cpu_user_seconds", "cpu_system_seconds"), sum),
        "max_child_peak_rss_kib": aggregate(("peak_rss_kib",), max),
        "scope": "All matching attempts, including failures; sums are not critical-path "
                 "duration and maximum child RSS is not whole-system memory",
    }
