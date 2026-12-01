from scripts import pipeline_summary


def test_summary_scopes_every_query_and_preserves_missing_status(monkeypatch):
    class Connection:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def cursor(self):
            return self

        def execute(self, sql, params):
            assert "batch_id" in sql and "%s" in sql
            assert params == ("requested",)
            self.sql = sql

        def fetchone(self):
            return None if "test_status" in self.sql else (7,)

    monkeypatch.setattr(pipeline_summary, "connect", Connection)
    result = pipeline_summary.summarize("requested")
    assert result["latest dbt status"] == "NOT_VERIFIED"
    assert result["unique validated documents"] == 7
    assert result["historical_batch_completeness"] == "NOT_VERIFIED"
