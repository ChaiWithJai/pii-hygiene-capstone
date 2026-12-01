from dataclasses import replace

import pytest

from agent import workload_evidence as evidence
from common.config import get_settings


class Cursor:
    def __init__(self):
        self.queries = []

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def cursor(self):
        return self

    def execute(self, sql, params):
        self.queries.append((sql, params))

    def fetchall(self):
        return []

    def fetchone(self):
        return (0,)


def test_collector_scopes_data_and_preserves_unmeasured_claims(monkeypatch, tmp_path):
    cursor = Cursor()
    monkeypatch.setattr(evidence, "connect", lambda _: cursor)
    bundle = evidence.collect_evidence(
        "batch", "evaluation", "final", replace(get_settings(), data_dir=tmp_path)
    )
    for sql, params in cursor.queries:
        if "marts.fct_pii_" in sql:
            assert "batch_id=%s" in sql
            assert params == ("batch",)
        if "governance.pipeline_runs" in sql:
            assert "detail->>'eval_run_id'=%s" in sql
            assert params == ("batch", "evaluation")
        if "JOIN marts.fct_pii_documents" in sql:
            assert "m.batch_id=q.batch_id" in sql
    assert bundle["ml"]["fixed_identical_splits"] is None
    assert bundle["jtbd"]["evaluation_complete"] is None
    assert bundle["reviewer_visible"] is None
    assert bundle["architecture"]["allowlist_present"] is None
    assert bundle["resource_metrics"]["cpu"] is None
    assert bundle["actions"]["human_disposition_complete"] is False


def test_database_failure_is_not_fabricated_empty_evidence(monkeypatch, tmp_path):
    class BrokenCursor(Cursor):
        def execute(self, sql, params):
            raise RuntimeError("database unavailable")

    monkeypatch.setattr(evidence, "connect", lambda _: BrokenCursor())
    with pytest.raises(RuntimeError, match="database unavailable"):
        evidence.collect_evidence(
            "batch", "evaluation", "final", replace(get_settings(), data_dir=tmp_path)
        )
