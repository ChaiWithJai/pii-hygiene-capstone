"""Print a compact, human-readable pipeline summary (Airflow final task)."""

from __future__ import annotations

import argparse

from common.db import connect


def summarize(batch_id: str) -> dict:
    """Report batch scope explicitly; historical mart completeness is not inferred."""
    summary = {"batch_id": batch_id, "scope": "surviving mart rows and batch-scoped governance",
               "historical_batch_completeness": "NOT_VERIFIED"}
    with connect() as conn, conn.cursor() as cur:
        for label, sql in {
            "unique validated documents": (
                "SELECT COUNT(DISTINCT document_key) FROM marts.fct_pii_documents WHERE batch_id=%s"
            ),
            "quarantined records": (
                "SELECT COUNT(*) FROM quarantine.pii_quarantined_documents WHERE batch_id=%s"
            ),
            "validated spans": "SELECT COUNT(*) FROM marts.fct_pii_spans WHERE batch_id=%s",
            "unstructured extractions": (
                "SELECT COUNT(*) FROM marts.fct_unstructured_extractions WHERE batch_id=%s"
            ),
            "agent actions": "SELECT COUNT(*) FROM governance.agent_action_log WHERE batch_id=%s",
            "open review tasks": (
                "SELECT COUNT(*) FROM governance.agent_review_queue WHERE batch_id=%s AND status = 'OPEN'"
            ),
            "escalated review tasks": (
                "SELECT COUNT(*) FROM governance.agent_review_queue WHERE batch_id=%s AND status = 'ESCALATED'"
            ),
            "latest dbt status": (
                "SELECT test_status FROM governance.dbt_run_metadata WHERE batch_id=%s "
                "ORDER BY created_at DESC LIMIT 1"
            ),
        }.items():
            cur.execute(sql, (batch_id,))
            row = cur.fetchone()
            summary[label] = row[0] if row else "NOT_VERIFIED"
        cur.execute("SELECT COUNT(*) FROM raw.pii_documents_raw WHERE batch_id = %s", (batch_id,))
        summary["raw rows in batch"] = cur.fetchone()[0]
    return summary


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--batch-id", required=True)
    args = parser.parse_args()
    for label, value in summarize(args.batch_id).items():
        print(f"{label:32s}: {value}")


if __name__ == "__main__":
    main()
