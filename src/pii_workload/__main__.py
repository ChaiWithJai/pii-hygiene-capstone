"""Workspace entry point; no model or network access is needed to ingest."""

from __future__ import annotations

import argparse
import csv
import json
import shlex
from pathlib import Path

from pii_workload.data_plane.artifacts import ArtifactStore
from pii_workload.data_plane.connectors import normalize
from pii_workload.data_plane.splits import freeze_split
from pii_workload.workspace.manifest import Workspace, scoped_path


def ingest(path: Path) -> dict:
    workspace = Workspace.load(path)
    documents, rejected = normalize(workspace)
    # Keep corpus-bearing artifacts local to the workspace, not shared model prompts.
    store = ArtifactStore(scoped_path(workspace.root, ".pii/artifacts"))
    documents_ref = store.put({"schema_version": 1, "kind": "documents",
                               "workspace_id": workspace.workspace_id, "documents": documents})
    quarantine_ref = store.put({"schema_version": 1, "kind": "quarantine",
                                "workspace_id": workspace.workspace_id, "records": rejected})
    total = len(documents) + len(rejected)
    rate = len(rejected) / total if total else None
    hold = not documents or rate is None or rate > workspace.risk["max_quarantine_rate"]
    dataset = {
        "schema_version": 1, "kind": "dataset", "workspace_id": workspace.workspace_id,
        "workspace_manifest_sha256": workspace.manifest_sha256,
        "source_hashes": {source["id"]: source["sha256"] for source in workspace.sources},
        "documents_sha256": documents_ref, "quarantine_sha256": quarantine_ref,
        "accepted_documents": len(documents), "quarantined_records": len(rejected),
        "quarantine_rate": rate, "quality_gate": "HOLD" if hold else "PASS",
        "rights_review": "NOT_VERIFIED", "release_approval": "NOT_VERIFIED",
        "scope": "schema, annotation bounds, duplicate identity and quarantine threshold only",
    }
    digest = store.put(dataset)
    return {"workspace_id": workspace.workspace_id, "dataset_release": digest, **dataset}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["review", "preview", "annotate", "init", "demo", "prepare", "research", "validate", "profile", "propose", "plan", "execute", "ingest", "split", "evaluate", "detectors", "policies", "simulate", "frontier", "recommend"])
    parser.add_argument("--execution")
    parser.add_argument("--review-state", help="Prior local decision snapshot; omit to start a separate review")
    parser.add_argument("--task")
    parser.add_argument("--status", choices=["OPEN", "APPROVED", "DISMISSED", "ESCALATED"])
    parser.add_argument("--reason")
    parser.add_argument("--sample", type=Path, help="Private preparation sample.json for annotation")
    parser.add_argument("--annotations", type=Path, help="Saved annotation revision directory for preview inspection only")
    parser.add_argument("--compare", action="store_true", help="Compare both local baselines on the same preview sample and policy")
    parser.add_argument("--sample-sha256", help="Expected preview sample identity")
    parser.add_argument("--annotation-sha256", help="Expected annotation revision identity")
    parser.add_argument("--directory", type=Path, help="New directory for init or demo")
    parser.add_argument("--source", type=Path)
    parser.add_argument("--text-field", help="Confirm a source field for a private local review sample")
    parser.add_argument("--join-tokens", action="store_true", help="Explicitly concatenate a string-array text field without separators")
    parser.add_argument("--preview", action="store_true",
                        help="With prepare --source, create a private sample and run local regex/span masking; no accuracy measurement")
    parser.add_argument("--format", choices=["jsonl", "csv", "parquet"])
    parser.add_argument("--contract", type=Path, help="Explicit corpus decisions for init, as JSON")
    parser.add_argument("--interactive", action="store_true", help="Guide init or research decisions before preparing a workspace or plan")
    parser.add_argument("--workspace", type=Path)
    parser.add_argument("--dataset-release")
    parser.add_argument("--split-manifest")
    parser.add_argument("--detector")
    parser.add_argument("--eval-run-id")
    parser.add_argument("--bootstrap", type=int, default=1000)
    parser.add_argument("--evaluation")
    parser.add_argument("--policy")
    parser.add_argument("--simulation", action="append")
    parser.add_argument("--profile")
    parser.add_argument("--proposal", type=Path)
    parser.add_argument("--plan")
    parser.add_argument("--approve-plan")
    parser.add_argument("--endpoint")
    parser.add_argument("--model")
    parser.add_argument("--helper-report", type=Path, help="New JSON receipt for optional local discovery helper")
    args = parser.parse_args(argv)
    if args.helper_report and args.command != "prepare":
        parser.error("--helper-report is supported only by prepare --source")
    if args.command == "prepare" and any((args.endpoint, args.model, args.helper_report)):
        if not all((args.endpoint, args.model, args.helper_report, args.source)) or args.text_field:
            parser.error("Discovery helper requires --source, --endpoint, --model and --helper-report; omit --text-field")
        if args.helper_report.exists() or args.helper_report.is_symlink() or not args.helper_report.parent.is_dir():
            parser.error("Choose a new --helper-report file in an existing directory; prior evidence is never overwritten")
    if (args.compare or args.sample_sha256 or args.annotation_sha256) and args.command != "preview":
        parser.error("Comparison options are supported only by preview")
    if args.interactive and args.command not in {"init", "research"}:
        parser.error("--interactive is supported only by init or research")
    if args.annotations and args.command != "preview":
        parser.error("--annotations is supported only by preview")
    if args.join_tokens and not (args.command == "prepare" and args.source and args.text_field and args.directory):
        parser.error("--join-tokens requires prepare --source, --text-field and --directory")
    if args.preview and not (args.command == "prepare" and args.source and args.text_field and args.directory):
        parser.error("--preview requires prepare --source, --text-field and --directory")
    if args.command == "preview":
        from pii_workload.agent_plane.preview import preview_sample
        if not all((args.sample, args.directory, args.detector, args.policy)):
            parser.error("preview requires --sample, --directory, --detector and --policy")
        try:
            report = preview_sample(args.sample, args.directory, args.detector, args.policy, annotations=args.annotations,
                                    compare=args.compare, sample_sha256=args.sample_sha256,
                                    annotation_sha256=args.annotation_sha256)
        except (OSError, ValueError, TypeError) as error:
            parser.exit(2, f"Could not preview: {error}\n")
        print(f"Inspect your private masking preview: {report}\nExploratory examples only; accuracy NOT_MEASURED.")
        return 0
    if args.command == "annotate":
        from pii_workload.agent_plane.annotation import annotate
        if not args.sample or not args.directory:
            parser.error("annotate requires --sample and --directory (private revision history)")
        try:
            annotate(args.sample, args.directory)
        except (OSError, ValueError, KeyError, TypeError) as error:
            parser.exit(2, f"Could not annotate: {error}\n")
        print("Annotation drafts saved locally. Not evaluation data or release approval.")
        return 0
    if args.command == "prepare" and args.source:
        from pii_workload.data_plane.discovery import discover, render_discovery
        if args.workspace:
            parser.error("prepare accepts either --source for discovery or --workspace for contract checks")
        if bool(args.text_field) != bool(args.directory):
            parser.error("For a private sample, supply both --text-field and --directory (new folder)")
        try:
            if args.text_field:
                from pii_workload.agent_plane.sample_review import prepare_sample
                path = prepare_sample(args.source, args.text_field, args.directory,
                                      join_tokens=args.join_tokens, with_preview=args.preview)
                print(f"Open your private review sample: {path}\nContains raw text; do not publish this folder. No labels created.")
                if args.preview:
                    preview_path = args.directory.resolve() / "regex-preview/review.html"
                    print(f"Inspect your private masking preview: {preview_path}\n"
                          "Local regex detector with span masking. Accuracy NOT_MEASURED; review remaining sensitive text.")
            else:
                report = discover(args.source)
                print(render_discovery(report, helper_requested=bool(args.helper_report)))
                if args.helper_report:
                    from pii_workload.agent_plane.discovery_helper import (
                        render_suggestion,
                        suggest_next,
                    )
                    from pii_workload.agent_plane.sample_review import _write_private
                    receipt = suggest_next(report, endpoint=args.endpoint, model=args.model)
                    _write_private(args.helper_report, json.dumps(receipt, indent=2))
                    print("\n" + render_suggestion(receipt))
                    print(f"Helper evidence: {args.helper_report.resolve()}")
                if report["text_candidates"]:
                    print("\nChoose the field you intend to inspect; run only its command (ordering is not endorsement):")
                    for candidate in report["text_candidates"]:
                        print(shlex.join([
                            "pii-data-agent", "prepare", "--source", str(args.source.resolve()),
                            "--text-field", candidate, "--directory", "corpus-review", "--preview"]))
                for candidate in report.get("token_candidates", []):
                    print("\nOnly if this array contains text tokens whose spacing is already preserved:\n" + shlex.join([
                        "pii-data-agent", "prepare", "--source", str(args.source.resolve()),
                        "--text-field", candidate, "--join-tokens", "--directory", "corpus-review", "--preview"]))
        except (OSError, ValueError, UnicodeError, csv.Error) as error:
            parser.exit(2, f"Could not prepare this source: {error}\n")
        return 0
    if args.command == "init":
        from pii_workload.workspace.initialize import collect_contract, initialize_workspace
        if not all((args.directory, args.source, args.format)) or bool(args.contract) == args.interactive:
            parser.error("init requires --directory, --source, --format and exactly one of --contract or --interactive")
        try:
            if args.directory.exists() or args.directory.is_symlink():
                raise ValueError("Choose a new directory; existing destinations are never overwritten")
            if not args.source.is_file() or args.source.is_symlink():
                raise ValueError("Source must be an existing regular file, not a symlink")
            contract = collect_contract() if args.interactive else json.loads(args.contract.read_text())
            result = initialize_workspace(args.directory, args.source, contract, source_format=args.format)
        except (OSError, ValueError, EOFError, KeyboardInterrupt) as error:
            parser.exit(2, f"Could not initialize workspace: {error or 'Setup interrupted'}\n")
        print(f"Workspace ready: {result['workspace']}\nPreparation report: {result['report']}")
        print("Original source preserved. No experiments started; release approval NOT_VERIFIED.")
        return 0
    if args.command == "demo":
        from pii_workload.workspace.demo import run_demo
        if not args.directory:
            parser.error("demo requires --directory (must not already exist)")
        print(json.dumps(run_demo(args.directory)))
        return 0
    if args.command == "detectors":
        from pii_workload.data_plane.experiments import builtin_detectors
        print(json.dumps(builtin_detectors()))
        return 0
    if args.command == "policies":
        from pii_workload.data_plane.policies import builtin_policies
        print(json.dumps(builtin_policies()))
        return 0
    if not args.workspace:
        parser.error("--workspace is required")
    if args.command == "review":
        from pii_workload.agent_plane.comparison_report import write_comparison_report
        from pii_workload.governance_plane.disposition import record_disposition
        if not args.execution or (any((args.task, args.status, args.reason)) and not all((args.task, args.status, args.reason))):
            parser.error("review requires --execution; to record a decision supply --task, --status and --reason together")
        try:
            workspace = Workspace.load(args.workspace)
            store = ArtifactStore(scoped_path(workspace.root, ".pii/artifacts"))
            state = args.review_state
            if args.task:
                state = record_disposition(workspace, store, args.execution, args.task, args.status, args.reason,
                                           state_ref=state)
            path, review_ref = write_comparison_report(workspace, store, args.execution, state_ref=state)
        except (OSError, ValueError, KeyError, TypeError) as error:
            parser.exit(2, f"Could not review execution: {error}\n")
        print(json.dumps({"report": str(path), "review_sha256": review_ref, "review_state_sha256": state,
                          "release_approval": "NOT_VERIFIED",
                          "continuation": "Pass --review-state with this state hash to retain these decisions on the next command"}))
        return 0
    if args.command == "research":
        from pii_workload.agent_plane.research import (
            collect_proposal,
            render_handoff,
            research_corpus,
        )
        if bool(args.proposal) == args.interactive:
            parser.error("research requires exactly one of --proposal or --interactive")
        try:
            if args.interactive:
                proposal = collect_proposal(Workspace.load(args.workspace))
            else:
                if args.proposal.stat().st_size > 65536:
                    parser.error("proposal exceeds 64 KiB")
                proposal = json.loads(args.proposal.read_text())
            receipt, digest = research_corpus(args.workspace, proposal)
        except (OSError, ValueError, EOFError, KeyboardInterrupt) as error:
            parser.exit(2, f"Could not prepare research: {error or 'Planning interrupted'}\n")
        print(render_handoff(args.workspace, receipt, digest))
        return 0 if receipt["status"] == "AWAITING_OPERATOR_EXECUTION" else 2
    if args.command == "prepare":
        from pii_workload.agent_plane.preparation import prepare_corpus, render_preparation
        workspace = Workspace.load(args.workspace)
        store = ArtifactStore(scoped_path(workspace.root, ".pii/artifacts"))
        digest = prepare_corpus(workspace, store)
        print(render_preparation(store.get(digest)))
        print(f"\nSaved preparation evidence: {store.path(digest)}")
        return 0
    if args.command == "propose":
        from pii_workload.agent_plane.proposals import propose_local
        if not all((args.dataset_release, args.split_manifest, args.endpoint, args.model)):
            parser.error("propose requires dataset-release, split-manifest, endpoint and model")
        workspace = Workspace.load(args.workspace)
        store = ArtifactStore(scoped_path(workspace.root, ".pii/artifacts"))
        digest = propose_local(workspace, store, args.dataset_release, args.split_manifest,
                               endpoint=args.endpoint, model=args.model)
        print(json.dumps({"proposal_sha256": digest, "plan_sha256": store.get(digest)["plan_sha256"],
                          "execution": "NOT_STARTED"}))
        return 0
    if args.command == "execute":
        from pii_workload.agent_plane.comparison_report import write_comparison_report
        from pii_workload.agent_plane.execution import execute_plan
        if not args.plan or args.approve_plan != args.plan:
            parser.error("execute requires --plan and matching --approve-plan")
        workspace = Workspace.load(args.workspace)
        store = ArtifactStore(scoped_path(workspace.root, ".pii/artifacts"))
        digest = execute_plan(workspace, store, args.plan, approved_plan=args.approve_plan)
        status = store.get(digest)["status"]
        report, review = write_comparison_report(workspace, store, digest) if status == "COMPLETED" else (None, None)
        print(json.dumps({"execution_sha256": digest, "experiment_review_sha256": review,
                          "report": str(report) if report else None,
                          "status": status, "release_approval": "NOT_VERIFIED"}))
        return 0 if status == "COMPLETED" else 2
    if args.command == "plan":
        from pii_workload.agent_plane.plans import prepare_plan
        if not all((args.profile, args.proposal, args.dataset_release, args.split_manifest)):
            parser.error("plan requires profile, proposal, dataset-release and split-manifest")
        workspace = Workspace.load(args.workspace)
        store = ArtifactStore(scoped_path(workspace.root, ".pii/artifacts"))
        if args.proposal.stat().st_size > 65536:
            parser.error("proposal exceeds 64 KiB")
        proposal = json.loads(args.proposal.read_text())
        digest = prepare_plan(workspace, store, args.profile, args.dataset_release, args.split_manifest, proposal)
        print(json.dumps({"experiment_plan_sha256": digest, "execution": "NOT_STARTED"}))
        return 0
    if args.command == "profile":
        from pii_workload.data_plane.profiling import profile_corpus
        workspace = Workspace.load(args.workspace)
        store = ArtifactStore(scoped_path(workspace.root, ".pii/artifacts"))
        print(json.dumps({"corpus_profile_sha256": profile_corpus(workspace, store)}))
        return 0
    if args.command == "recommend":
        from pii_workload.governance_plane.candidates import prepare_candidate
        from pii_workload.governance_plane.contract_review import review_candidate
        if not args.simulation or len(args.simulation) != 1:
            parser.error("recommend requires exactly one --simulation")
        workspace = Workspace.load(args.workspace)
        store = ArtifactStore(scoped_path(workspace.root, ".pii/artifacts"))
        digest = prepare_candidate(workspace, store, args.simulation[0])
        checkpoint = review_candidate(workspace, store, digest, phase="preliminary")
        print(json.dumps({"release_candidate_sha256": digest,
                          "contract_checkpoint_sha256": checkpoint,
                          "release_approval": "NOT_VERIFIED"}))
        return 0
    if args.command in {"simulate", "frontier"}:
        from pii_workload.data_plane.policies import privacy_utility_frontier, simulate_policy
        workspace = Workspace.load(args.workspace)
        store = ArtifactStore(scoped_path(workspace.root, ".pii/artifacts"))
        if args.command == "simulate":
            if not args.evaluation or not args.policy:
                parser.error("simulate requires --evaluation and --policy")
            digest = simulate_policy(workspace, store, args.evaluation, args.policy)
        else:
            if not args.simulation:
                parser.error("frontier requires --simulation references")
            digest = privacy_utility_frontier(store, args.simulation)
        print(json.dumps({"artifact_sha256": digest, "human_approval": "NOT_VERIFIED"}))
        return 0
    if args.command == "evaluate":
        from pii_workload.data_plane.experiments import evaluate_workspace
        if not all((args.dataset_release, args.split_manifest, args.detector, args.eval_run_id)):
            parser.error("evaluate requires dataset-release, split-manifest, detector and eval-run-id")
        workspace = Workspace.load(args.workspace)
        store = ArtifactStore(scoped_path(workspace.root, ".pii/artifacts"))
        digest = evaluate_workspace(workspace, store, args.dataset_release, args.split_manifest,
                                    args.detector, args.eval_run_id, bootstrap=args.bootstrap)
        print(json.dumps({"evaluation_sha256": digest, "release_approval": "NOT_VERIFIED"}))
        return 0
    if args.command == "split":
        if not args.dataset_release:
            parser.error("split requires --dataset-release")
        workspace = Workspace.load(args.workspace)
        store = ArtifactStore(scoped_path(workspace.root, ".pii/artifacts"))
        digest = freeze_split(workspace, store, args.dataset_release)
        print(json.dumps({"split_manifest_sha256": digest}))
        return 0
    if args.command == "validate":
        workspace = Workspace.load(args.workspace)
        print(json.dumps({"workspace_id": workspace.workspace_id,
                          "manifest_sha256": workspace.manifest_sha256,
                          "status": "INPUT_CONTRACT_VALID", "release_approval": "NOT_VERIFIED"}))
        return 0
    result = ingest(args.workspace)
    print(json.dumps(result, sort_keys=True))
    return 2 if result["quality_gate"] == "HOLD" else 0


if __name__ == "__main__":
    raise SystemExit(main())
