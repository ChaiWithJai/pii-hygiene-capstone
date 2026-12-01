"""Explicit local experiment review snapshots; never dataset release authority."""

from pii_workload.governance_plane.experiment_review import execution_review


def reviewed_execution(workspace, store, execution_ref, state_ref=None):
    review = execution_review(workspace, store, execution_ref)
    if not state_ref:
        return review
    state = store.get(state_ref)
    expected = {"kind": "experiment_review_disposition", "schema_version": 1,
                "workspace_id": workspace.workspace_id,
                "workspace_manifest_sha256": workspace.manifest_sha256,
                "execution_sha256": execution_ref, "release_approval": "NOT_VERIFIED",
                "canonical_review_sha256": store.put(review)}
    if not isinstance(state, dict) or any(state.get(k) != v for k, v in expected.items()):
        raise ValueError("Review state does not belong to this workspace execution")
    decisions = state.get("decisions")
    tasks = {task["task_id"]: task for task in review["review_tasks"]}
    if not isinstance(decisions, dict):
        raise ValueError("Invalid review decisions")
    for task_id, decision in decisions.items():
        if task_id not in tasks or not isinstance(decision, dict):
            raise ValueError("Unknown review task")
        _validate(decision.get("status"), decision.get("reason"))
        tasks[task_id].update(status=decision["status"], human_reason=decision["reason"])
    review["review_state_sha256"] = state_ref
    review["kind"] = "experiment_review_projection"
    review["review_authority"] = "LOCAL_OPERATOR_STATEMENT_NOT_AUTHENTICATED"
    return review


def _validate(status, reason):
    if status not in {"APPROVED", "DISMISSED", "ESCALATED", "OPEN"}:
        raise ValueError("Choose APPROVED, DISMISSED, ESCALATED or OPEN")
    if not isinstance(reason, str) or not reason.strip() or len(reason) > 4000:
        raise ValueError("A nonblank reason of at most 4,000 characters is required")


def record_disposition(workspace, store, execution_ref, task_id, status, reason, *, state_ref=None):
    _validate(status, reason)
    review = reviewed_execution(workspace, store, execution_ref, state_ref)
    if task_id not in {task["task_id"] for task in review["review_tasks"]}:
        raise ValueError("Task is not part of this execution review")
    decisions = dict(store.get(state_ref)["decisions"]) if state_ref else {}
    decisions[task_id] = {"status": status, "reason": reason.strip()}
    return store.put({"kind": "experiment_review_disposition", "schema_version": 1,
                      "workspace_id": workspace.workspace_id,
                      "workspace_manifest_sha256": workspace.manifest_sha256,
                      "execution_sha256": execution_ref, "parent_state_sha256": state_ref,
                      "canonical_review_sha256": store.put(execution_review(workspace, store, execution_ref)),
                      "decisions": decisions, "release_approval": "NOT_VERIFIED",
                      "authority": "LOCAL_OPERATOR_STATEMENT_NOT_AUTHENTICATED"})
