"""Prepare a reviewable experiment handoff without manual artifact plumbing."""

import json
import shlex
from time import perf_counter

from pii_workload.agent_plane.plans import (
    MAX_BOOTSTRAP,
    MAX_EXPERIMENTS,
    MAX_VALIDATION_DOCUMENTS,
    prepare_plan,
)
from pii_workload.data_plane.artifacts import ArtifactStore
from pii_workload.data_plane.experiments import builtin_detectors
from pii_workload.data_plane.policies import builtin_policies
from pii_workload.data_plane.profiling import profile_corpus
from pii_workload.data_plane.splits import freeze_split, verified_split_documents
from pii_workload.workspace.manifest import Workspace, scoped_path


def collect_proposal(workspace, *, ask=None, emit=print):
    """Choose only installed, declared experiments; execution remains separate."""
    ask = ask or input
    detectors = [dict(d) for d in workspace.detectors if dict(d) in builtin_detectors()]
    policies = [dict(p) for p in workspace.policies if dict(p) in builtin_policies()]
    choices = [(d["id"], p["id"]) for d in detectors for p in policies]
    if not choices:
        raise ValueError("No declared detector/policy pair matches this installed runtime")
    emit("Choose local baseline experiments on frozen validation data; this will not run them.")
    emit("regex uses patterns; contextual adds a contextual lexicon. Neither is the trained Privacy Filter.")
    emit("mask_detected_spans masks predictions; mask_flagged_document masks the entire text if anything is detected.")
    for index, (detector, policy) in enumerate(choices, 1):
        emit(f"{index}. {detector} / {policy}")

    def answer(prompt):
        value = ask(prompt).strip()
        if value == ":q":
            raise ValueError("Planning cancelled; no experiment started")
        return value

    while True:
        selected = answer("Select numbers separated by commas (:q cancels): ").split(",")
        try:
            indices = [int(v.strip()) - 1 for v in selected]
        except ValueError:
            emit("Use the displayed numbers only.")
            continue
        if not 1 <= len(indices) <= MAX_EXPERIMENTS or len(set(indices)) != len(indices) or any(i < 0 or i >= len(choices) for i in indices):
            emit("Choose distinct displayed numbers within the experiment budget.")
            continue
        break
    while True:
        value = answer(f"Bootstrap repetitions [20..{MAX_BOOTSTRAP}; more repetitions cost more time]: ")
        if value.isdigit() and 20 <= int(value) <= MAX_BOOTSTRAP:
            bootstrap = int(value)
            break
        emit("Enter a whole number within the displayed range.")
    rationale = answer("What question should this comparison answer? ")
    if not 1 <= len(rationale) <= 4000:
        raise ValueError("A nonblank rationale of at most 4,000 characters is required")
    proposal = {"rationale": rationale, "experiments": [
        {"detector": choices[i][0], "policy": choices[i][1], "bootstrap": bootstrap} for i in indices]}
    emit(json.dumps(proposal, indent=2))
    if answer("Type PLAN to validate data and prepare this plan without executing it: ") != "PLAN":
        raise ValueError("Plan not confirmed; no experiment started")
    return proposal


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
