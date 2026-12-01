"""Private readable results for an explicitly executed workspace comparison."""

import hashlib
import html
import json
import os
import shlex

from pii_workload.agent_plane.sample_review import _write_private
from pii_workload.governance_plane.disposition import reviewed_execution


def write_comparison_report(workspace, store, execution_ref, *, state_ref=None):
    review = reviewed_execution(workspace, store, execution_ref, state_ref)
    review_ref = store.put(review)
    execution = store.get(execution_ref)
    directory = workspace.root / ".pii" / "reports"
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    rows, evidence = [], {"Execution": execution_ref, "Review tasks": review_ref,
                          "Privacy–utility frontier": review["frontier_sha256"]}
    if state_ref:
        evidence["Local review decisions"] = state_ref
    for index, result in enumerate(execution["results"]):
        evaluation = store.get(result["evaluation_sha256"])
        simulation = store.get(result["simulation_sha256"])
        metrics = evaluation["metrics"]
        values = [evaluation["detector"]["id"], simulation["policy"]["id"], evaluation["documents_scored"],
                  metrics["f1"], metrics["f1_ci95"], f'{metrics["tp"]}/{metrics["fp"]}/{metrics["fn"]}',
                  simulation["residual_annotated_character_rate"], simulation["unannotated_masking_rate"]]
        rows.append("<tr>" + "".join(f"<td>{html.escape(str(value))}</td>" for value in values) + "</tr>")
        evidence[f"Comparison {index + 1}: detector evaluation"] = result["evaluation_sha256"]
        evidence[f"Comparison {index + 1}: masking simulation"] = result["simulation_sha256"]
    tasks = "".join("<li>" + html.escape(f"{task['detector']} / {task['policy']}: {task['reason']} — {task['status']}")
                    + '<br>Task ID: <code>' + task['task_id'] + '</code>'
                    + '<br>' + html.escape(task.get('human_reason', 'No operator decision recorded'))
                    + "</li>" for task in review["review_tasks"])
    command = shlex.join(["pii-data-agent", "review", "--workspace", str(workspace.root / "workspace.json"),
                          "--execution", execution_ref] + (["--review-state", state_ref] if state_ref else []))
    links = "".join(f'<li><a href="{html.escape(os.path.relpath(store.path(ref), directory), quote=True)}">'
                    f'{html.escape(name)}</a></li>' for name, ref in evidence.items())
    page = (
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; style-src \'unsafe-inline\'; base-uri \'none\'">'
        '<title>Your corpus comparison</title><style>body{font:17px system-ui;margin:2rem auto;max-width:1100px;padding:1rem;line-height:1.5}'
        'td,th{padding:.5rem;text-align:left;border-bottom:1px solid #ccc}.table{overflow:auto}pre{white-space:pre-wrap}</style></head><body>'
        '<h1>Your corpus comparison</h1>'
        f'<p>{len(rows)} detector–policy combinations evaluated on frozen validation data. '
        f'{sum(t["status"] == "OPEN" for t in review["review_tasks"])} OPEN; '
        f'{sum(t["status"] == "ESCALATED" for t in review["review_tasks"])} ESCALATED. No dataset release approved.</p>'
        '<p>Compare residual annotated PII against the cost of masking unannotated text. '
        'Neither a low residual rate nor high detector F1 establishes that this corpus is safe.</p>'
        '<div class="table"><table><tr><th>Detector</th><th>Policy</th><th>Documents</th><th>Detector F1</th>'
        '<th>95% bootstrap CI</th><th>TP/FP/FN</th><th>Residual annotated character rate</th><th>Unannotated masking rate</th></tr>'
        + "".join(rows) + '</table></div>'
        '<p>F1 and error counts measure the detector alone. Residual and masking rates measure detector plus policy. '
        'Unannotated masking is a utility proxy, not downstream training quality. Intervals do not by themselves prove a significant difference. '
        'Annotation completeness and downstream utility remain unverified; this report does not reproduce the original checkpoint benchmark.</p>'
        '<h2>What needs your attention</h2><ul>' + tasks + '</ul>'
        '<p>Review annotation coverage and the flagged threshold tradeoffs before choosing another experiment. '
        'These tasks are snapshots. Use the review command to record a local decision; this page itself is read-only. '
        'Operator statements are not authenticated. Closing a task does not verify annotation completeness or downstream utility.</p>'
        '<p>Use your actual workspace manifest path if it is not workspace.json. Copy a task ID above, '
        'choose APPROVED, DISMISSED, ESCALATED or OPEN, and replace the reason below. '
        'OPEN reopens a decision. Keep the returned review-state hash for subsequent decisions; omitting it starts a separate snapshot.</p><pre>'
        + html.escape(command + ' --task TASK_ID --status ESCALATED --reason "Explain your decision"') + '</pre>'
        '<details><summary>Measured execution workload</summary><pre>'
        + html.escape(json.dumps(execution["attempt_profile"], indent=2)) + '</pre></details>'
        '<details><summary>Trace the evidence</summary><p>Keep this workspace private. Linked artifacts may contain sensitive data.</p><ul>'
        + links + '</ul></details></body></html>'
    )
    path = directory / f"{hashlib.sha256(page.encode()).hexdigest()}.html"
    if path.exists():
        if path.read_text(encoding="utf-8") != page:
            raise ValueError("Existing comparison report differs; refusing overwrite")
    else:
        _write_private(path, page)
    return path, review_ref
