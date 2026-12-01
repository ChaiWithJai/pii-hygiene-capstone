"""Shared CLI for persistent PRD and RFC contract-review agents.

The deterministic layer is authoritative. OpenCode is an advisory narrative
layer and may fail without preventing the existing pipeline from continuing.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from agent.contract_types import Finding, overall_verdict
from agent.workload_evidence import collect_evidence, persist_evidence
from common.config import get_settings, project_root
from common.db import connect

AGENTS = ("prd", "rfc")
PHASES = ("preliminary", "final")


def ensure_contract_tables(conn: Any) -> None:
    with conn.cursor() as cur:
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS governance.contract_agent_runs (
                review_id TEXT PRIMARY KEY,
                batch_id TEXT NOT NULL,
                eval_run_id TEXT NOT NULL,
                phase TEXT NOT NULL CHECK (phase IN ('preliminary','final')),
                agent_name TEXT NOT NULL CHECK (agent_name IN ('prd','rfc')),
                canonical_document_sha256 TEXT NOT NULL,
                evidence_sha256 TEXT NOT NULL,
                code_sha TEXT NOT NULL,
                opencode_session_id TEXT,
                narrative_status TEXT NOT NULL,
                verdict TEXT NOT NULL,
                summary TEXT NOT NULL,
                evidence_path TEXT NOT NULL,
                report_path TEXT NOT NULL,
                created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
                completed_at TIMESTAMPTZ NOT NULL
            )
            """
        )
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS governance.contract_agent_findings (
                review_id TEXT NOT NULL REFERENCES governance.contract_agent_runs(review_id),
                requirement_id TEXT NOT NULL,
                severity TEXT NOT NULL,
                result TEXT NOT NULL CHECK (result IN ('PASS','FAIL','WARNING','NOT_VERIFIED')),
                source_reference TEXT NOT NULL,
                evidence_references JSONB NOT NULL,
                explanation TEXT NOT NULL,
                remediation TEXT NOT NULL,
                created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
                PRIMARY KEY (review_id, requirement_id)
            )
            """
        )


def _agent_api(agent_name: str):
    if agent_name == "prd":
        from agent.prd_product_agent import build_prd_review, evaluate_prd

        return evaluate_prd, build_prd_review
    if agent_name == "rfc":
        from agent.rfc_architecture_agent import build_rfc_review, evaluate_rfc

        return evaluate_rfc, build_rfc_review
    raise ValueError(f"unsupported agent {agent_name!r}")


def _extract_opencode_output(stdout: str) -> tuple[str | None, str]:
    """Accept narrative events only; errors or mixed sessions invalidate partial text."""
    session_id: str | None = None
    texts: list[str] = []
    invalid = False
    for line in stdout.splitlines():
        if not line.strip():
            continue
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            invalid = True
            continue
        if not isinstance(event, dict):
            invalid = True
            continue
        event_session = event.get("sessionID", event.get("session_id"))
        if event_session is not None:
            if not isinstance(event_session, str) or (session_id is not None and session_id != event_session):
                invalid = True
            else:
                session_id = event_session
        if event.get("type") == "error" or event.get("error"):
            invalid = True
        if event.get("type") == "text":
            part = event.get("part", event)
            if isinstance(part, dict) and part.get("type") == "text" and isinstance(part.get("text"), str):
                texts.append(part["text"])
            else:
                invalid = True
    return session_id, "\n\n".join(texts) if not invalid else ""


def run_opencode_review(
    agent_name: str,
    canonical_document: str,
    evidence: dict[str, Any],
    findings: list[Finding],
    timeout_seconds: int = 180,
) -> tuple[str, str | None, str]:
    if agent_name not in AGENTS:
        raise ValueError("unknown contract agent")
    executable = shutil.which("opencode")
    if executable is None:
        return "UNAVAILABLE", None, "OpenCode CLI is not installed or not on PATH."
    prompt = f"""You are the persistent {agent_name.upper()} contract-review subagent.
Use only the canonical document, frozen evidence, and deterministic findings below.
Do not call tools, modify files, infer missing evidence, or turn NOT_VERIFIED into PASS.
Write a concise evidence-cited review with: conclusion first; workload/JTBD story;
achieved requirements; failures and unverified claims; privacy-versus-utility limits;
and prioritized remediation. Preserve the distinction between model metrics and
detector-plus-policy metrics. The deterministic findings are authoritative.

CANONICAL DOCUMENT
{canonical_document}

FROZEN EVIDENCE
{json.dumps(evidence, sort_keys=True, default=str)}

DETERMINISTIC FINDINGS
{json.dumps([item.to_dict() for item in findings], sort_keys=True)}
"""
    try:
        result = subprocess.run(
            [executable, "run", "--standalone", "--agent", f"{agent_name}-contract", "--format", "json", "--archived", prompt],
            cwd=project_root(),
            capture_output=True,
            text=True,
            timeout=timeout_seconds,
            check=False,
            env={**os.environ, "NO_COLOR": "1"},
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        return "UNAVAILABLE", None, f"OpenCode review failed: {error}"
    session_id, narrative = _extract_opencode_output(result.stdout)
    if result.returncode != 0 or not narrative.strip():
        detail = result.stderr.strip() or "no final narrative returned"
        return "UNAVAILABLE", session_id, f"OpenCode review unavailable: {detail}"
    return "COMPLETED", session_id, narrative.strip()


def _report_markdown(
    agent_name: str,
    phase: str,
    evidence: dict[str, Any],
    findings: list[Finding],
    narrative_status: str,
    narrative: str,
) -> str:
    verdict = overall_verdict(findings)
    lines = [
        f"# {agent_name.upper()} contract review — {phase}",
        "",
        f"- Advisory verdict: **{verdict}**",
        f"- Batch: `{evidence['batch_id']}`",
        f"- Evaluation: `{evidence['eval_run_id']}`",
        f"- Evidence hash: `{evidence['evidence_hash']}`",
        f"- Narrative layer: `{narrative_status}`",
        "",
        "## Deterministic findings",
        "",
        "| Requirement | Severity | Result | Evidence |",
        "|---|---|---|---|",
    ]
    for item in findings:
        refs = "<br>".join(item.evidence) or "none"
        lines.append(
            f"| `{item.requirement_id}` {item.title} | {item.severity} | "
            f"**{item.result}** | {refs} |"
        )
    lines.extend(["", "## Narrative review", "", narrative, "", "## Remediation", ""])
    for item in findings:
        if item.result != "PASS":
            lines.append(f"- **{item.requirement_id}:** {item.remediation}")
    return "\n".join(lines).rstrip() + "\n"


def _persist_review(
    agent_name: str,
    phase: str,
    evidence: dict[str, Any],
    evidence_path: Path,
    findings: list[Finding],
    narrative_status: str,
    session_id: str | None,
    narrative: str,
) -> dict[str, Any]:
    settings = get_settings()
    document_hash = evidence["build"][f"{agent_name}_sha256"]
    review_id = hashlib.sha256(
        f"{agent_name}|{phase}|{evidence['batch_id']}|{evidence['eval_run_id']}|"
        f"{evidence['evidence_hash']}".encode()
    ).hexdigest()[:32]
    directory = evidence_path.parent
    report_path = directory / f"{agent_name}-review-{review_id}.md"
    summary = f"{len(findings)} requirements; " + ", ".join(
        f"{result}={sum(item.result == result for item in findings)}"
        for result in ("PASS", "FAIL", "WARNING", "NOT_VERIFIED")
    )
    report = _report_markdown(
        agent_name, phase, evidence, findings, narrative_status, narrative
    )
    report_path.write_text(report)
    completed_at = datetime.now(UTC)
    with connect(settings) as conn:
        ensure_contract_tables(conn)
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO governance.contract_agent_runs (
                    review_id,batch_id,eval_run_id,phase,agent_name,
                    canonical_document_sha256,evidence_sha256,code_sha,
                    opencode_session_id,narrative_status,verdict,summary,
                    evidence_path,report_path,completed_at
                ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                ON CONFLICT (review_id) DO UPDATE SET
                    opencode_session_id = EXCLUDED.opencode_session_id,
                    narrative_status = EXCLUDED.narrative_status,
                    verdict = EXCLUDED.verdict,
                    summary = EXCLUDED.summary,
                    report_path = EXCLUDED.report_path,
                    completed_at = EXCLUDED.completed_at
                """,
                (
                    review_id,
                    evidence["batch_id"],
                    evidence["eval_run_id"],
                    phase,
                    agent_name,
                    document_hash,
                    evidence["evidence_hash"],
                    evidence["build"]["git_sha"],
                    session_id,
                    narrative_status,
                    overall_verdict(findings),
                    summary,
                    str(evidence_path),
                    str(report_path),
                    completed_at,
                ),
            )
            for item in findings:
                cur.execute(
                    """
                    INSERT INTO governance.contract_agent_findings (
                        review_id,requirement_id,severity,result,source_reference,
                        evidence_references,explanation,remediation
                    ) VALUES (%s,%s,%s,%s,%s,%s::jsonb,%s,%s)
                    ON CONFLICT (review_id,requirement_id) DO UPDATE SET
                        severity = EXCLUDED.severity,
                        result = EXCLUDED.result,
                        source_reference = EXCLUDED.source_reference,
                        evidence_references = EXCLUDED.evidence_references,
                        explanation = EXCLUDED.explanation,
                        remediation = EXCLUDED.remediation
                    """,
                    (
                        review_id,
                        item.requirement_id,
                        item.severity,
                        item.result,
                        item.source_reference,
                        json.dumps(item.evidence),
                        item.explanation,
                        item.remediation,
                    ),
                )
        conn.commit()
    return {
        "review_id": review_id,
        "agent": agent_name,
        "verdict": overall_verdict(findings),
        "narrative_status": narrative_status,
        "report_path": str(report_path),
    }


def review_contracts(
    phase: str,
    batch_id: str,
    eval_run_id: str,
    selected_agent: str = "both",
    deterministic_only: bool = False,
) -> list[dict[str, Any]]:
    if phase not in PHASES:
        raise ValueError(f"phase must be one of {PHASES}")
    names = AGENTS if selected_agent == "both" else (selected_agent,)
    evidence = collect_evidence(batch_id, eval_run_id, phase)
    evidence_path = persist_evidence(evidence)
    results: list[dict[str, Any]] = []
    for name in names:
        evaluator, builder = _agent_api(name)
        findings = evaluator(evidence)
        deterministic_review = builder(evidence)
        document = (project_root() / f"{name}.md").read_text()
        if deterministic_only:
            status, session_id = "SKIPPED", None
            narrative = deterministic_review.get("summary", "Deterministic review complete.")
        else:
            status, session_id, narrative = run_opencode_review(
                name, document, evidence, findings
            )
        results.append(
            _persist_review(
                name,
                phase,
                evidence,
                evidence_path,
                findings,
                status,
                session_id,
                narrative,
            )
        )
    return results


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--phase", choices=PHASES, required=True)
    parser.add_argument("--batch-id", required=True)
    parser.add_argument("--eval-run-id", required=True)
    parser.add_argument("--agent", choices=(*AGENTS, "both"), default="both")
    parser.add_argument("--deterministic-only", action="store_true")
    args = parser.parse_args()
    results = review_contracts(
        phase=args.phase,
        batch_id=args.batch_id,
        eval_run_id=args.eval_run_id,
        selected_agent=args.agent,
        deterministic_only=args.deterministic_only,
    )
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
