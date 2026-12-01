"""Prepare a reviewable experiment handoff without manual artifact plumbing."""

import json
import shlex
from time import perf_counter

from pii_workload.agent_plane.plans import MAX_VALIDATION_DOCUMENTS, prepare_plan
from pii_workload.data_plane.artifacts import ArtifactStore
from pii_workload.data_plane.profiling import profile_corpus
from pii_workload.data_plane.splits import freeze_split, verified_split_documents
from pii_workload.workspace.manifest import Workspace, scoped_path


def research_corpus(path, proposal):
    from pii_workload.__main__ import ingest

    started = perf_counter()
    workspace = Workspace.load(path)
    store = ArtifactStore(scoped_path(workspace.root, ".pii/artifacts"))
    profile = profile_corpus(workspace, store)
    dataset = ingest(path)
    receipt = {"schema_version": 1, "kind": "research_handoff",
               "workspace_id": workspace.workspace_id,
               "workspace_manifest_sha256": workspace.manifest_sha256,
               "corpus_profile_sha256": profile, "dataset_release": dataset["dataset_release"],
               "accepted_documents": dataset["accepted_documents"],
               "quarantined_records": dataset["quarantined_records"],
               "quality_gate": dataset["quality_gate"], "execution": "NOT_STARTED",
               "split_manifest_sha256": None, "plan_sha256": None,
               "status": "HOLD", "hold_reason": "QUALITY_GATE", "release_approval": "NOT_VERIFIED"}
    if dataset["quality_gate"] == "PASS":
        split = freeze_split(workspace, store, dataset["dataset_release"])
        partitions = verified_split_documents(store, dataset["dataset_release"], split,
                                              workspace.workspace_id, workspace.manifest_sha256)
        receipt["split_manifest_sha256"] = split
        receipt["validation_documents"] = len(partitions["validation"])
        if not 1 <= receipt["validation_documents"] <= MAX_VALIDATION_DOCUMENTS:
            receipt["hold_reason"] = "VALIDATION_DOCUMENT_BUDGET"
        else:
            plan = prepare_plan(workspace, store, profile, dataset["dataset_release"], split, proposal)
            receipt.update(plan_sha256=plan, status="AWAITING_OPERATOR_EXECUTION", hold_reason=None)
    receipt["elapsed_seconds"] = perf_counter() - started
    receipt["telemetry_scope"] = "profile, ingestion and plan preparation; excludes build, execution and human review"
    digest = store.put(receipt)
    return receipt, digest


def render_handoff(path, receipt, digest):
    lines = [f"Research status: {receipt['status']}",
             f"Accepted: {receipt['accepted_documents']}; quarantined: {receipt['quarantined_records']}",
             "No experiments started. Dataset release approval: NOT_VERIFIED."]
    if receipt["plan_sha256"]:
        workspace = Workspace.load(path)
        store = ArtifactStore(scoped_path(workspace.root, ".pii/artifacts"))
        plan = store.get(receipt["plan_sha256"])
        lines.extend([f"Validation documents: {plan['validation_documents']} (test partition untouched)",
                      "Proposed rationale (not verified): " + json.dumps(plan["rationale"]),
                      "Review these experiments before confirming:"])
        for experiment in plan["experiments"]:
            lines.append(json.dumps({"detector": experiment["detector"]["id"],
                                     "policy": experiment["policy"]["id"],
                                     "bootstrap": experiment["bootstrap"]}))
        lines.extend(["To execute exactly this plan:", shlex.join([
            "pii-data-agent", "execute", "--workspace", str(path.resolve()),
            "--plan", receipt["plan_sha256"], "--approve-plan", receipt["plan_sha256"]])])
    elif receipt["hold_reason"] == "VALIDATION_DOCUMENT_BUDGET":
        lines.append(f"Frozen validation membership has {receipt['validation_documents']} documents; "
                     f"required range is 1–{MAX_VALIDATION_DOCUMENTS}. No plan prepared. "
                     "Review corpus coverage; do not change split seeds to force a result.")
    else:
        lines.append("Quality gate HOLD: inspect quarantine evidence; no split or plan was prepared.")
    lines.append(f"Durable handoff evidence: {digest}")
    return "\n".join(lines)
