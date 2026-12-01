import hashlib
import json

import pytest

from pii_workload.__main__ import ingest, main
from pii_workload.data_plane.artifacts import ArtifactStore
from pii_workload.data_plane.experiments import builtin_detectors, evaluate_workspace
from pii_workload.data_plane.policies import (
    builtin_policies,
    privacy_utility_frontier,
    simulate_policy,
)
from pii_workload.data_plane.splits import freeze_split
from pii_workload.workspace.manifest import Workspace


@pytest.fixture
def experiment(tmp_path):
    records = []
    for index in range(100):
        text = f"Fixture {index}: user@example.com"
        records.append({"id": str(index), "text": text,
                        "spans": [{"start": text.index("user"), "end": len(text), "label": "email"}]})
    source = "\n".join(json.dumps(record) for record in records).encode()
    (tmp_path / "source.jsonl").write_bytes(source)
    payload = {"schema_version": 1, "workspace_id": "fixture", "intended_use": "synthetic testing",
               "human_approval_required": True, "sources": [{"id": "fixture", "path": "source.jsonl",
               "format": "jsonl", "sha256": hashlib.sha256(source).hexdigest(), "rights": "synthetic",
               "fields": {"id": "id", "text": "text", "spans": "spans"}}],
               "taxonomy": {"email": "Email"}, "detectors": builtin_detectors(), "policies": builtin_policies(),
               "risk": {"max_leakage_rate": 0.01, "max_utility_loss": 0.3, "max_quarantine_rate": 0.05}}
    path = tmp_path / "workspace.json"
    path.write_text(json.dumps(payload))
    dataset = ingest(path)["dataset_release"]
    workspace = Workspace.load(path)
    store = ArtifactStore(tmp_path / ".pii/artifacts")
    split = freeze_split(workspace, store, dataset)
    return path, workspace, store, dataset, split


def test_workspace_evaluation_consumes_exact_frozen_test_members(experiment):
    _, workspace, store, dataset, split = experiment
    digest = evaluate_workspace(workspace, store, dataset, split, "regex", "run", bootstrap=20)
    assert evaluate_workspace(workspace, store, dataset, split, "regex", "run", bootstrap=20) == digest
    result = store.get(digest)
    predictions = store.get(result["predictions_sha256"])
    expected = {m["document_key"] for m in store.get(split)["members"] if m["partition"] == "test"}
    assert expected
    assert {doc["document_key"] for doc in predictions["documents"]} == expected
    assert result["split_manifest_sha256"] == split
    assert result["dataset_release"] == dataset
    assert result["metric_scope"] == "detector"
    assert result["metrics"]["f1"] == 1.0
    assert result["release_approval"] == "NOT_VERIFIED"
    assert "user@example.com" not in json.dumps(predictions)


def test_guided_research_prepares_but_does_not_execute(experiment, monkeypatch, capsys):
    path, _, store, _, _ = experiment
    answers = iter(["1,1", "0", "1,2", "19", "20", "Compare masking cost", "PLAN"])
    monkeypatch.setattr("builtins.input", lambda _: next(answers))
    from pii_workload.agent_plane import execution
    monkeypatch.setattr(execution, "execute_plan", lambda *a, **k: pytest.fail("planning must not execute"))
    assert main(["research", "--workspace", str(path), "--interactive"]) == 0
    output = capsys.readouterr().out
    assert "AWAITING_OPERATOR_EXECUTION" in output
    assert "--approve-plan" in output
    artifacts = [json.loads(p.read_text()) for p in store.root.glob("*/*") if p.is_file()]
    plan = next(a for a in artifacts if a.get("kind") == "experiment_plan")
    assert len(plan["experiments"]) == 2
    assert all(e["bootstrap"] == 20 for e in plan["experiments"])
    assert plan["scored_partition"] == "validation"


def test_guided_research_cancel_writes_no_plan(experiment, monkeypatch):
    path, _, store, _, _ = experiment
    before = set(store.root.glob("*/*"))
    monkeypatch.setattr("builtins.input", lambda _: ":q")
    with pytest.raises(SystemExit) as error:
        main(["research", "--workspace", str(path), "--interactive"])
    assert error.value.code == 2
    assert set(store.root.glob("*/*")) == before


def test_detector_hash_and_registry_are_enforced(experiment):
    _, workspace, store, dataset, split = experiment
    with pytest.raises(ValueError, match="declared"):
        evaluate_workspace(workspace, store, dataset, split, "unknown", "run")
    # A frozen Workspace cannot be modified; corrupt the runtime identity lookup instead.
    from unittest.mock import patch
    with patch("pii_workload.data_plane.experiments.builtin_detectors", return_value=[{
        **builtin_detectors()[0], "sha256": "0" * 64
    }]), pytest.raises(ValueError, match="hash mismatch"):
        evaluate_workspace(workspace, store, dataset, split, "regex", "run")


def test_workspace_evaluate_cli(experiment, capsys):
    path, _, _, dataset, split = experiment
    assert main(["evaluate", "--workspace", str(path), "--dataset-release", dataset,
                 "--split-manifest", split, "--detector", "regex", "--eval-run-id", "cli",
                 "--bootstrap", "20"]) == 0
    assert len(json.loads(capsys.readouterr().out)["evaluation_sha256"]) == 64


def test_corpus_profile_measures_raw_missingness_without_exposing_values(experiment):
    from pii_workload.data_plane.profiling import profile_corpus
    path, _, store, _, _ = experiment
    source = b'not json\n{}\n{"id":null,"text":"  ","spans":[]}\n{"id":"private-id","text":"private text","spans":[{"label":"secret-label"}]}\n'
    (path.parent / "source.jsonl").write_bytes(source)
    manifest = json.loads(path.read_text())
    manifest["sources"][0]["sha256"] = hashlib.sha256(source).hexdigest()
    path.write_text(json.dumps(manifest))
    workspace = Workspace.load(path)
    digest = profile_corpus(workspace, store)
    assert profile_corpus(workspace, store) == digest
    report = store.get(digest)
    measured = report["sources"][0]
    assert measured["records"] == 4
    assert measured["malformed_records"] == 1
    assert measured["mapped_fields"]["id"]["absent"] == 1
    assert measured["mapped_fields"]["id"]["null"] == 1
    assert measured["mapped_fields"]["text"]["blank"] == 1
    assert measured["empty_annotation_records"] == 1
    assert measured["invalid_annotation_container_records"] == 1
    assert measured["unknown_label_occurrences"] == 1
    assert report["annotation_completeness"] == "NOT_VERIFIED"
    assert all(value not in json.dumps(report) for value in ("private-id", "private text", "secret-label"))
    (path.parent / "source.jsonl").write_text("mutated")
    with pytest.raises(ValueError, match="source changed"):
        profile_corpus(workspace, store)


def test_profile_cli(experiment, capsys):
    path, _, store, _, _ = experiment
    assert main(["profile", "--workspace", str(path)]) == 0
    report = store.get(json.loads(capsys.readouterr().out)["corpus_profile_sha256"])
    assert report["records"] == 100
    assert report["sources"][0]["known_label_occurrences"] == {"email": 100}


def test_research_handoff_binds_review_to_exact_plan(experiment, capsys):
    import shlex

    from pii_workload.agent_plane.research import render_handoff, research_corpus
    path, _, store, dataset, split = experiment
    proposal = {"rationale": "Compare a reference baseline", "experiments": [
        {"detector": "regex", "policy": "mask_detected_spans", "bootstrap": 20}]}
    receipt, digest = research_corpus(path, proposal)
    assert receipt["dataset_release"] == dataset
    assert receipt["split_manifest_sha256"] == split
    assert receipt["execution"] == "NOT_STARTED"
    assert store.get(digest) == receipt
    rendered = render_handoff(path, receipt, digest)
    command = next(line for line in rendered.splitlines() if line.startswith("pii-data-agent execute"))
    args = shlex.split(command)
    assert args[args.index("--plan") + 1] == receipt["plan_sha256"]
    assert args[args.index("--approve-plan") + 1] == receipt["plan_sha256"]
    assert "user@example.com" not in rendered
    assert main(args[1:]) == 0
    output = json.loads(capsys.readouterr().out)
    assert store.get(output["execution_sha256"])["status"] == "COMPLETED"
    # Exact same confirmation cannot bypass source validation after mutation.
    (path.parent / "source.jsonl").write_text("changed")
    with pytest.raises(ValueError, match="hash mismatch"):
        main(args[1:])


def test_research_hold_never_prepares_a_split(experiment, monkeypatch):
    from pii_workload.agent_plane import research
    path, _, store, _, _ = experiment
    source = b'{"id":"no-annotations","text":"unknown annotation status"}\n'
    (path.parent / "source.jsonl").write_bytes(source)
    manifest = json.loads(path.read_text())
    manifest["sources"][0]["sha256"] = hashlib.sha256(source).hexdigest()
    path.write_text(json.dumps(manifest))
    monkeypatch.setattr(research, "freeze_split", lambda *a: pytest.fail("HOLD must not split"))
    receipt, digest = research.research_corpus(path, {})
    assert receipt["status"] == "HOLD"
    assert receipt["plan_sha256"] is None and receipt["split_manifest_sha256"] is None
    assert receipt["quarantined_records"] == 1
    assert store.get(digest) == receipt


def test_research_preserves_empty_validation_split_as_durable_hold(experiment, monkeypatch):
    from pii_workload.agent_plane import research
    path, _, store, _, _ = experiment
    source = b'{"id":"one","text":"one template","spans":[]}\n'
    (path.parent / "source.jsonl").write_bytes(source)
    manifest = json.loads(path.read_text())
    manifest["sources"][0]["sha256"] = hashlib.sha256(source).hexdigest()
    path.write_text(json.dumps(manifest))
    monkeypatch.setattr(research, "prepare_plan", lambda *a: pytest.fail("empty validation must not plan"))
    receipt, digest = research.research_corpus(path, {})
    assert receipt["quality_gate"] == "PASS"
    assert receipt["validation_documents"] == 0
    assert receipt["hold_reason"] == "VALIDATION_DOCUMENT_BUDGET"
    assert receipt["split_manifest_sha256"] is not None
    assert receipt["plan_sha256"] is None
    assert store.get(digest) == receipt
    assert "do not change split seeds" in research.render_handoff(path, receipt, digest)


def test_preparation_is_offline_cited_and_non_mutating(experiment, monkeypatch, capsys):
    import socket

    from pii_workload.agent_plane.preparation import prepare_corpus
    path, workspace, store, _, _ = experiment
    original = (path.parent / "source.jsonl").read_bytes()
    monkeypatch.setattr(socket, "create_connection", lambda *a, **k: pytest.fail("must be offline"))
    digest = prepare_corpus(workspace, store)
    assert prepare_corpus(workspace, store) == digest
    report = store.get(digest)
    profile = store.get(report["corpus_profile_sha256"])
    for finding in report["findings"]:
        ref, pointer = finding["evidence_ref"].split("#")
        assert ref == report["corpus_profile_sha256"]
        value = profile
        for part in pointer.strip("/").split("/"):
            value = value[int(part)] if isinstance(value, list) else value[part]
        if finding["code"].startswith("MISSING_"):
            assert finding["measured_value"] == {k: value.get(k, 0) for k in ("absent", "null", "blank")}
        else:
            assert finding["measured_value"] == value
    assert report["execution"] == "NOT_STARTED"
    assert report["release_approval"] == "NOT_VERIFIED"
    assert "user@example.com" not in json.dumps(report)
    assert main(["prepare", "--workspace", str(path)]) == 0
    assert "Operator checklist" in capsys.readouterr().out
    assert (path.parent / "source.jsonl").read_bytes() == original


def test_preparation_preserves_unknown_annotations_and_warns(experiment):
    from pii_workload.agent_plane.preparation import prepare_corpus
    path, _, store, _, _ = experiment
    source = b'bad json\n{}\n{"id":null,"text":" ","spans":[]}\n'
    (path.parent / "source.jsonl").write_bytes(source)
    manifest = json.loads(path.read_text())
    manifest["sources"][0]["sha256"] = hashlib.sha256(source).hexdigest()
    path.write_text(json.dumps(manifest))
    workspace = Workspace.load(path)
    report = store.get(prepare_corpus(workspace, store))
    findings = {f["code"]: f for f in report["findings"]}
    assert findings["MALFORMED_RECORDS"]["result"] == "WARNING"
    assert findings["MISSING_TEXT"]["measured_value"] == {"absent": 1, "null": 0, "blank": 1}
    assert findings["EMPTY_ANNOTATION_RECORDS"]["result"] == "WARNING"
    assert findings["ANNOTATION_COMPLETENESS"]["result"] == "NOT_VERIFIED"
    assert (path.parent / "source.jsonl").read_bytes() == source
    (path.parent / "source.jsonl").write_text("changed")
    with pytest.raises(ValueError, match="source changed"):
        prepare_corpus(workspace, store)


def test_experiment_plan_is_bounded_and_not_executed(experiment):
    from pii_workload.agent_plane.plans import prepare_plan
    from pii_workload.data_plane.profiling import profile_corpus
    _, workspace, store, dataset, split = experiment
    profile = profile_corpus(workspace, store)
    proposal = {"rationale": "Compare annotation leakage with masking cost", "experiments": [
        {"detector": "regex", "policy": "mask_detected_spans", "bootstrap": 20}]}
    digest = prepare_plan(workspace, store, profile, dataset, split, proposal)
    plan = store.get(digest)
    assert prepare_plan(workspace, store, profile, dataset, split, proposal) == digest
    assert plan["status"] == "AWAITING_OPERATOR_EXECUTION"
    assert plan["release_approval"] == "NOT_VERIFIED"
    assert plan["experiments"][0]["detector"] == builtin_detectors()[0]
    with pytest.raises(ValueError, match="profile"):
        prepare_plan(workspace, store, "0" * 64, dataset, split, proposal)


@pytest.mark.parametrize("mutation", ["shell", "unknown_detector", "budget", "boolean", "duplicate", "too_many"])
def test_untrusted_plan_rejects_unbounded_actions(experiment, mutation):
    from pii_workload.agent_plane.plans import prepare_plan
    _, workspace, store, dataset, split = experiment
    action = {"detector": "regex", "policy": "mask_detected_spans", "bootstrap": 20}
    proposal = {"rationale": "test", "experiments": [action]}
    if mutation == "shell":
        action["shell"] = "echo forbidden"
    elif mutation == "unknown_detector":
        action["detector"] = "arbitrary-import"
    elif mutation == "budget":
        action["bootstrap"] = 1000000
    elif mutation == "boolean":
        action["bootstrap"] = True
    elif mutation == "duplicate":
        proposal["experiments"] *= 2
    else:
        proposal["experiments"] *= 9
    with pytest.raises(ValueError):
        prepare_plan(workspace, store, "0" * 64, dataset, split, proposal)


@pytest.mark.parametrize("mutation", ["source", "plan", "malformed"])
def test_failed_plan_revalidation_is_measured_and_durable(experiment, monkeypatch, mutation):
    from pii_workload.agent_plane import execution
    from pii_workload.agent_plane.plans import prepare_plan
    from pii_workload.data_plane.profiling import profile_corpus
    path, workspace, store, dataset, split = experiment
    proposal = {"rationale": "Test validation failure", "experiments": [
        {"detector": "regex", "policy": "mask_detected_spans", "bootstrap": 20}]}
    plan_ref = prepare_plan(workspace, store, profile_corpus(workspace, store), dataset, split, proposal)
    if mutation == "source":
        (path.parent / "source.jsonl").write_text("private changed data")
    else:
        plan = store.get(plan_ref)
        if mutation == "plan":
            plan["validation_documents"] += 1
        else:
            del plan["experiments"]
        plan_ref = store.put(plan)
    monkeypatch.setattr(execution, "evaluate_workspace", lambda *a, **k: pytest.fail("must not evaluate"))
    result = store.get(execution.execute_plan(workspace, store, plan_ref, approved_plan=plan_ref))
    assert result["status"] == "FAILED"
    assert result["results"] == [] and result["privacy_utility_frontier_sha256"] is None
    assert result["elapsed_seconds"] == 0.0
    assert result["failure_type"] in {"ValueError", "KeyError"}
    assert "private changed data" not in json.dumps(result)
    profile = result["attempt_profile"]
    assert len(profile["stages"]) == 1
    assert profile["stages"][0]["stage"] == "plan_revalidation"
    assert profile["stages"][0]["status"] == "FAILED"
    assert profile["elapsed_seconds"] >= profile["stages"][0]["elapsed_seconds"] >= 0
    assert profile["revalidation_failure_receipt"] == "RECORDED"


@pytest.mark.parametrize("fail_second", [False, True])
def test_operator_plan_execution_preserves_evidence_and_separates_approval(experiment, monkeypatch, fail_second, capsys):
    from pii_workload.agent_plane import execution
    from pii_workload.agent_plane.plans import prepare_plan
    from pii_workload.data_plane.profiling import profile_corpus
    path, workspace, store, dataset, split = experiment
    profile = profile_corpus(workspace, store)
    proposal = {"rationale": "Compare masking cost", "experiments": [
        {"detector": "regex", "policy": policy, "bootstrap": 20}
        for policy in ("mask_detected_spans", "mask_flagged_document")]}
    plan = prepare_plan(workspace, store, profile, dataset, split, proposal)
    with pytest.raises(ValueError, match="exact plan"):
        execution.execute_plan(workspace, store, plan, approved_plan="wrong")
    original = execution.simulate_policy

    def simulate(*args):
        if fail_second and args[-1] == "mask_flagged_document":
            raise RuntimeError("sensitive exception value")
        return original(*args)

    monkeypatch.setattr(execution, "simulate_policy", simulate)
    result = store.get(execution.execute_plan(workspace, store, plan, approved_plan=plan))
    assert result["status"] == ("FAILED" if fail_second else "COMPLETED")
    assert len(result["results"]) == (1 if fail_second else 2)
    assert result["release_approval"] == "NOT_VERIFIED"
    assert result["operator_identity"] == "NOT_VERIFIED"
    assert "sensitive exception value" not in json.dumps(result)
    assert result["elapsed_seconds"] >= 0
    profile = result["attempt_profile"]
    stages = profile["stages"]
    assert stages[0]["stage"] == "plan_revalidation"
    assert profile["elapsed_seconds"] >= sum(s["elapsed_seconds"] for s in stages)
    assert profile["cpu_seconds"] >= 0
    assert profile["peak_ram_bytes"] is None
    assert all(s["cpu_seconds"] >= 0 and s["elapsed_seconds"] >= 0 for s in stages)
    assert len([s for s in stages if s["stage"].endswith("_evaluation")]) == 1
    if fail_second:
        assert stages[-1]["stage"] == "experiment_1_simulation"
        assert stages[-1]["status"] == "FAILED"
        assert "frontier" not in [s["stage"] for s in stages]
    else:
        assert stages[-1]["stage"] == "frontier"
        assert all(s["status"] == "COMPLETED" for s in stages)
    if not fail_second:
        evaluated = store.get(result["results"][0]["evaluation_sha256"])
        assert evaluated["scored_partition"] == "validation"
        predicted = store.get(evaluated["predictions_sha256"])
        expected = {m["document_key"] for m in store.get(split)["members"] if m["partition"] == "validation"}
        assert {row["document_key"] for row in predicted["documents"]} == expected
        assert result["results"][0]["evaluation_sha256"] == result["results"][1]["evaluation_sha256"]
        assert result["timings"][1]["evaluation_reused_within_attempt"]
        assert store.get(result["privacy_utility_frontier_sha256"])["kind"] == "privacy_utility_frontier"
        retry = store.get(execution.execute_plan(workspace, store, plan, approved_plan=plan))
        assert retry["results"] == result["results"]
        from app.workspace_review import review_artifact
        assert main(["execute", "--workspace", str(path), "--plan", plan, "--approve-plan", plan]) == 0
        output = json.loads(capsys.readouterr().out)
        from pathlib import Path
        report_path = Path(output["report"])
        report_html = report_path.read_text()
        assert "Your corpus comparison" in report_html
        assert "Detector F1" in report_html
        assert "No dataset release approved" in report_html
        assert "user@example.com" not in report_html
        from pii_workload.agent_plane.comparison_report import write_comparison_report
        assert write_comparison_report(workspace, store, output["execution_sha256"])[0] == report_path
        review_ref = output["experiment_review_sha256"]
        review = store.get(review_ref)
        projected = review_artifact(path, review_ref)
        reasons = {task["reason"] for task in review["review_tasks"]}
        assert "UTILITY_PROXY_THRESHOLD_EXCEEDED" in reasons
        assert "ANNOTATION_COMPLETENESS_UNVERIFIED" in reasons
        assert "DOWNSTREAM_TRAINING_UTILITY_UNVERIFIED" in reasons
        assert all(task["status"] == "OPEN" for task in projected["review_tasks"])
        assert projected["execution_profile"]["stages"]
        assert "user@example.com" not in json.dumps(projected)
        from pii_workload.governance_plane.disposition import record_disposition, reviewed_execution
        task_id = review["review_tasks"][0]["task_id"]
        execution_ref = output["execution_sha256"]
        state = record_disposition(workspace, store, execution_ref, task_id, "ESCALATED", "Need <coverage> evidence")
        assert record_disposition(workspace, store, execution_ref, task_id, "ESCALATED", "Need <coverage> evidence") == state
        changed_path, _ = write_comparison_report(workspace, store, execution_ref, state_ref=state)
        assert changed_path != report_path and report_path.read_text() == report_html
        assert "Need &lt;coverage&gt; evidence" in changed_path.read_text()
        assert "1 ESCALATED" in changed_path.read_text()
        assert main(["review", "--workspace", str(path), "--execution", execution_ref,
                     "--task", task_id, "--status", "ESCALATED", "--reason", "Need <coverage> evidence"]) == 0
        cli_review = json.loads(capsys.readouterr().out)
        assert cli_review["review_state_sha256"] == state
        assert cli_review["report"] == str(changed_path)
        assert all(t["status"] == "OPEN" for t in store.get(review_ref)["review_tasks"])
        for status in ("APPROVED", "DISMISSED", "OPEN"):
            next_state = record_disposition(workspace, store, execution_ref, task_id, status, "Local judgment", state_ref=state)
            projection = reviewed_execution(workspace, store, execution_ref, next_state)
            assert projection["review_tasks"][0]["status"] == status
            assert projection["release_approval"] == "NOT_VERIFIED"
        for bad_task, bad_status, bad_reason in (("unknown", "APPROVED", "reason"), (task_id, "SAFE", "reason"),
                                                 (task_id, "APPROVED", " ")):
            with pytest.raises(ValueError):
                record_disposition(workspace, store, execution_ref, bad_task, bad_status, bad_reason)
        forged = store.get(state)
        forged["execution_sha256"] = "0" * 64
        with pytest.raises(ValueError, match="does not belong"):
            reviewed_execution(workspace, store, execution_ref, store.put(forged))
        review["review_tasks"][0]["status"] = "APPROVED"
        with pytest.raises(ValueError, match="differs"):
            review_artifact(path, store.put(review))
    else:
        from pii_workload.governance_plane.experiment_review import execution_review
        with pytest.raises(ValueError, match="completed"):
            execution_review(workspace, store, store.put(result))


def test_exploratory_results_cannot_mix_with_test_or_form_release_candidate(experiment):
    from pii_workload.governance_plane.candidates import prepare_candidate
    _, workspace, store, dataset, split = experiment
    simulations = []
    for partition in ("validation", "test"):
        evaluation = evaluate_workspace(workspace, store, dataset, split, "regex", partition,
                                        bootstrap=20, partition=partition)
        simulations.append(simulate_policy(workspace, store, evaluation, "mask_detected_spans"))
    with pytest.raises(ValueError, match="incomparable"):
        privacy_utility_frontier(store, simulations)
    with pytest.raises(ValueError, match="final test"):
        prepare_candidate(workspace, store, simulations[0])


@pytest.mark.parametrize("finish", ["stop", "length"])
def test_local_proposal_is_metadata_only_and_validated(experiment, monkeypatch, finish):
    from io import BytesIO

    from pii_workload.agent_plane import proposals
    _, workspace, store, dataset, split = experiment
    proposal = {"rationale": "Compare masking cost", "experiments": [
        {"detector": "regex", "policy": "mask_detected_spans", "bootstrap": 100}]}

    class Client:
        def open(self, request, timeout):
            assert timeout == 60
            assert b"user@example.com" not in request.data
            assert b"source.jsonl" not in request.data
            assert "tools" not in json.loads(request.data)
            return BytesIO(json.dumps({"model": "local", "choices": [{"finish_reason": finish,
                "message": {"content": json.dumps(proposal)}}]}).encode())

    monkeypatch.setattr(proposals, "build_opener", lambda *args: Client())
    kwargs = {"endpoint": "http://127.0.0.1:8192/v1/chat/completions", "model": "local"}
    if finish == "length":
        with pytest.raises(ValueError, match="incomplete"):
            proposals.propose_local(workspace, store, dataset, split, **kwargs)
    else:
        result = store.get(proposals.propose_local(workspace, store, dataset, split, **kwargs))
        assert result["execution"] == "NOT_STARTED"
        assert store.get(result["plan_sha256"])["scored_partition"] == "validation"
    with pytest.raises(ValueError, match="loopback"):
        proposals.propose_local(workspace, store, dataset, split, endpoint="http://example.com/v1/chat/completions", model="local")


def test_two_detectors_use_identical_frozen_test_inputs(experiment):
    _, workspace, store, dataset, split = experiment
    reports = [store.get(evaluate_workspace(workspace, store, dataset, split, detector, detector, bootstrap=20))
               for detector in ("regex", "contextual")]
    memberships = [store.get(report["predictions_sha256"])["documents"] for report in reports]
    assert [(row["document_key"], row["input_sha256"]) for row in memberships[0]] == [
        (row["document_key"], row["input_sha256"]) for row in memberships[1]
    ]
    assert reports[0]["detector"]["implementation"] != reports[1]["detector"]["implementation"]
    assert all(report["detector_family"] == "deterministic_reference_baseline" for report in reports)


def test_policy_simulation_and_frontier_share_frozen_inputs(experiment):
    _, workspace, store, dataset, split = experiment
    evaluation = evaluate_workspace(workspace, store, dataset, split, "regex", "policy", bootstrap=20)
    spans = simulate_policy(workspace, store, evaluation, "mask_detected_spans")
    whole = simulate_policy(workspace, store, evaluation, "mask_flagged_document")
    assert store.get(spans)["residual_annotated_character_rate"] == 0
    assert store.get(spans)["unannotated_masking_rate"] == 0
    assert store.get(whole)["unannotated_masking_rate"] == 1
    frontier = store.get(privacy_utility_frontier(store, [spans, whole]))
    assert frontier["nondominated_simulations"] == [spans]
    assert frontier["human_approval"] == "NOT_VERIFIED"
    wrong = store.get(whole)
    wrong["dataset_release"] = "0" * 64
    with pytest.raises(ValueError, match="incomparable"):
        privacy_utility_frontier(store, [spans, store.put(wrong)])


def test_policy_rejects_predictions_for_different_input(experiment):
    _, workspace, store, dataset, split = experiment
    ref = evaluate_workspace(workspace, store, dataset, split, "regex", "policy", bootstrap=20)
    evaluation = store.get(ref)
    predictions = store.get(evaluation["predictions_sha256"])
    predictions["documents"][0]["input_sha256"] = "0" * 64
    evaluation["predictions_sha256"] = store.put(predictions)
    with pytest.raises(ValueError, match="input hash"):
        simulate_policy(workspace, store, store.put(evaluation), "mask_detected_spans")


def test_training_consumer_preserves_frozen_membership_and_content(experiment):
    from examples.post_training_privacy_filter.workspace_inputs import load_workspace_inputs
    path, _, store, dataset, split = experiment
    samples, counts, receipt = load_workspace_inputs(path, dataset, split)
    for partition in ("train", "validation", "test"):
        expected = {m["document_key"] for m in store.get(split)["members"] if m["partition"] == partition}
        assert set(samples[partition]) == expected
        assert sum(counts[partition].values()) == len(expected)
        for _, text, spans in samples[partition].values():
            assert all(text[s["start"]:s["end"]] == s["value"] for s in spans)
    assert not (set(samples["train"]) & set(samples["test"]))
    assert receipt["subsampling"] == "NOT_PERFORMED"
    assert receipt["human_release_approval"] == "NOT_VERIFIED"
    assert store.get(receipt["training_inputs_sha256"])["dataset_release"] == dataset
    assert load_workspace_inputs(path, dataset, split)[2] == receipt


def test_training_consumer_rejects_foreign_split(experiment):
    from examples.post_training_privacy_filter.workspace_inputs import load_workspace_inputs
    path, _, store, dataset, split = experiment
    altered = store.get(split)
    altered["members"][0]["document_key"] = "foreign"
    with pytest.raises(ValueError, match="membership"):
        load_workspace_inputs(path, dataset, store.put(altered))


def test_workspace_contract_checkpoints_preserve_unknowns_and_bind_evidence(experiment, monkeypatch):
    import agent.workspace_contract_review as contract_module
    from agent.workspace_contract_review import review_candidate
    from pii_workload.governance_plane.candidates import prepare_candidate
    _, workspace, store, dataset, split = experiment
    monkeypatch.setattr(contract_module, "run_opencode_review",
                        lambda *args: ("UNAVAILABLE", None, "provider unavailable"))
    evaluation = evaluate_workspace(workspace, store, dataset, split, "regex", "contracts", bootstrap=20)
    candidate = prepare_candidate(workspace, store, simulate_policy(workspace, store, evaluation, "mask_detected_spans"))
    checkpoints = [store.get(review_candidate(workspace, store, candidate, phase=phase))
                   for phase in ("preliminary", "final")]
    assert checkpoints[0]["reviews"] != checkpoints[1]["reviews"]
    for checkpoint in checkpoints:
        assert checkpoint["candidate_sha256"] == candidate
        assert checkpoint["release_approval"] == "NOT_VERIFIED"
        bundle = store.get(checkpoint["evidence_sha256"])
        assert bundle["data_quality"]["validated_documents"] == 100
        assert "fixed_identical_splits" not in bundle["ml"]
        for kind, digest in checkpoint["reviews"].items():
            report = store.get(digest)
            assert report["narrative_status"] == "NOT_REQUESTED"
            assert report["evidence_sha256"] == checkpoint["evidence_sha256"]
            assert store.get(report["canonical_snapshot_sha256"])["document"].startswith("# " + kind.upper())
            findings = {f["requirement_id"]: f for f in report["findings"]}
            if kind == "prd":
                assert findings["PRD-2.1-ATTRIBUTION"]["result"] == "PASS"
                assert findings["PRD-DOGFOOD-001"]["result"] == "NOT_VERIFIED"
                assert findings["PRD-RELEASE-001"]["result"] == "NOT_VERIFIED"
            else:
                assert findings["RFC-HUMAN-001"]["result"] == "NOT_VERIFIED"
                assert findings["RFC-IDENTITY-001"]["result"] == "NOT_VERIFIED"
    with_narrative = store.get(review_candidate(workspace, store, candidate, narrative=True))
    for kind, digest in with_narrative["reviews"].items():
        report = store.get(digest)
        assert report["narrative_status"] == "UNAVAILABLE"
        assert report["findings"] == store.get(checkpoints[1]["reviews"][kind])["findings"]


def test_workspace_contract_review_cannot_hide_changed_source(experiment):
    from agent.workspace_contract_review import review_candidate
    from pii_workload.governance_plane.candidates import prepare_candidate
    path, workspace, store, dataset, split = experiment
    evaluation = evaluate_workspace(workspace, store, dataset, split, "regex", "changed", bootstrap=20)
    candidate = prepare_candidate(workspace, store, simulate_policy(workspace, store, evaluation, "mask_detected_spans"))
    (path.parent / "source.jsonl").write_text("changed after workspace loading")
    checkpoint = store.get(review_candidate(workspace, store, candidate))
    report = store.get(checkpoint["reviews"]["rfc"])
    assert report["verdict"] == "FAIL"
    assert next(f for f in report["findings"] if f["requirement_id"] == "RFC-IDENTITY-001")["result"] == "FAIL"


def test_recommend_cli_returns_preliminary_contract_checkpoint(experiment, capsys):
    path, workspace, store, dataset, split = experiment
    evaluation = evaluate_workspace(workspace, store, dataset, split, "regex", "recommend_cli", bootstrap=20)
    simulation = simulate_policy(workspace, store, evaluation, "mask_detected_spans")
    assert main(["recommend", "--workspace", str(path), "--simulation", simulation]) == 0
    output = json.loads(capsys.readouterr().out)
    checkpoint = store.get(output["contract_checkpoint_sha256"])
    assert checkpoint["phase"] == "preliminary"
    assert checkpoint["candidate_sha256"] == output["release_candidate_sha256"]
    assert output["release_approval"] == "NOT_VERIFIED"
    assert set(checkpoint["reviews"]) == {"prd", "rfc"}


def test_reviewer_projection_is_metadata_only_and_never_certifies(experiment):
    from app.workspace_review import review_artifact
    path, workspace, store, dataset, split = experiment
    evaluation = evaluate_workspace(workspace, store, dataset, split, "regex", "review", bootstrap=20)
    simulation = simulate_policy(workspace, store, evaluation, "mask_detected_spans")
    frontier = privacy_utility_frontier(store, [simulation])
    report = review_artifact(path, frontier)
    assert report["artifact_graph"] == "VERIFIED"
    assert report["release_certification"] == "NOT_VERIFIED"
    assert report["rows"][0]["residual_annotated_character_rate"] == 0
    assert "user@example.com" not in json.dumps(report)
    assert report["measurement_reexecution"] == "DETECTOR_NOT_PERFORMED"
    assert report["policy_character_coverage_recomputation"] == "VERIFIED"
    assert report["unmet_requirements"]
    with pytest.raises(ValueError, match="select"):
        review_artifact(path, dataset)


@pytest.mark.parametrize("field", ["residual_annotated_character_rate", "unannotated_masking_rate", "counts", "documents"])
def test_forged_policy_measurements_rejected_by_frontier_and_reviewer(experiment, field):
    from app.workspace_review import review_artifact
    path, workspace, store, dataset, split = experiment
    evaluation = evaluate_workspace(workspace, store, dataset, split, "regex", "forged", bootstrap=20)
    report = store.get(simulate_policy(workspace, store, evaluation, "mask_detected_spans"))
    if field == "counts":
        report[field]["masked_characters"] += 1
    elif field == "documents":
        report[field][0]["masked_characters"] += 1
    else:
        report[field] = 0.5
    forged = store.put(report)  # Valid content hash does not make a measurement true.
    with pytest.raises(ValueError, match="recomputed"):
        privacy_utility_frontier(store, [forged])
    with pytest.raises(ValueError, match="recomputed"):
        review_artifact(path, forged)


@pytest.mark.parametrize("candidate_view", [False, True, "checkpoint"])
def test_streamlit_workspace_panel_renders_evidence(experiment, monkeypatch, candidate_view):
    pytest.importorskip("streamlit.testing.v1")
    from streamlit.testing.v1 import AppTest
    path, workspace, store, dataset, split = experiment
    evaluation = evaluate_workspace(workspace, store, dataset, split, "regex", "ui", bootstrap=20)
    simulation = simulate_policy(workspace, store, evaluation, "mask_detected_spans")
    if candidate_view:
        from pii_workload.governance_plane.candidates import prepare_candidate
        simulation = prepare_candidate(workspace, store, simulation)
    if candidate_view == "checkpoint":
        from agent.workspace_contract_review import review_candidate
        simulation = review_candidate(workspace, store, simulation)
    monkeypatch.setenv("PII_WORKSPACE_MANIFEST", str(path))
    monkeypatch.setenv("PII_WORKSPACE_REVIEW_ARTIFACT", simulation)
    app = AppTest.from_string("from app.streamlit_app import render_workspace_evidence\nrender_workspace_evidence()").run(timeout=20)
    assert not app.exception
    if candidate_view == "checkpoint":
        assert [error.value for error in app.error] == ["PRD: FAIL"]
    else:
        assert not app.error
    assert len(app.dataframe) == (6 if candidate_view == "checkpoint" else 4 if candidate_view else 2)
    assert "NOT_VERIFIED" in app.warning[0].value


@pytest.mark.parametrize("tamper", [None, "release_sha256", "evidence_sha256", "canonical_document_sha256"])
def test_contract_checkpoint_projection_checks_graph_bindings(experiment, tamper):
    from agent.workspace_contract_review import review_candidate
    from app.workspace_review import review_artifact
    from pii_workload.governance_plane.candidates import prepare_candidate
    path, workspace, store, dataset, split = experiment
    evaluation = evaluate_workspace(workspace, store, dataset, split, "regex", "projection", bootstrap=20)
    candidate = prepare_candidate(workspace, store, simulate_policy(workspace, store, evaluation, "mask_detected_spans"))
    checkpoint = store.get(review_candidate(workspace, store, candidate))
    if tamper:
        report = store.get(checkpoint["reviews"]["prd"])
        report[tamper] = "0" * 64
        checkpoint["reviews"]["prd"] = store.put(report)
        with pytest.raises(ValueError, match="mismatch"):
            review_artifact(path, store.put(checkpoint))
    else:
        report = review_artifact(path, store.put(checkpoint))
        assert report["contract_execution_attestation"] == "NOT_VERIFIED"
        assert report["release_certification"] == "NOT_VERIFIED"
        assert len(report["contract_reviews"]) == 2
        assert "user@example.com" not in json.dumps(report)


def test_real_experiment_assembles_traceable_release_candidate(experiment):
    from pii_workload.governance_plane.candidates import prepare_candidate
    from pii_workload.governance_plane.release import ReleaseTuple, verify_tuple
    _, workspace, store, dataset, split = experiment
    evaluation = evaluate_workspace(workspace, store, dataset, split, "regex", "candidate", bootstrap=20)
    simulation = simulate_policy(workspace, store, evaluation, "mask_detected_spans")
    digest = prepare_candidate(workspace, store, simulation)
    assert prepare_candidate(workspace, store, simulation) == digest
    candidate = store.get(digest)
    release = ReleaseTuple(**candidate["release_tuple"])
    assert release.sha256 == candidate["release_sha256"]
    assert all(f["result"] == "PASS" for f in verify_tuple(release, store, workspace=workspace))
    evidence = store.get(release.evidence_sha256)
    assert evidence["detector_evaluation_sha256"] == evaluation
    assert evidence["policy_simulation_sha256"] == simulation
    assert candidate["release_approval"] == "NOT_VERIFIED"
    assert len(candidate["review_tasks"]) == 6
    assert all(t["status"] == "OPEN" and t["release_sha256"] == release.sha256 for t in candidate["review_tasks"])


def test_candidate_cannot_invent_missing_execution_identity(experiment):
    from pii_workload.governance_plane.candidates import prepare_candidate
    _, workspace, store, dataset, split = experiment
    evaluation = evaluate_workspace(workspace, store, dataset, split, "regex", "candidate", bootstrap=20)
    simulation = store.get(simulate_policy(workspace, store, evaluation, "mask_detected_spans"))
    del simulation["workload_release"]
    with pytest.raises(ValueError, match="identity absent"):
        prepare_candidate(workspace, store, store.put(simulation))


def test_candidate_reviewer_recomputes_findings_and_does_not_trust_saved_approval(experiment):
    from app.workspace_review import review_artifact
    from pii_workload.governance_plane.candidates import prepare_candidate
    path, workspace, store, dataset, split = experiment
    evaluation = evaluate_workspace(workspace, store, dataset, split, "regex", "review-candidate", bootstrap=20)
    simulation = simulate_policy(workspace, store, evaluation, "mask_detected_spans")
    candidate = store.get(prepare_candidate(workspace, store, simulation))
    candidate["findings"] = [{"result": "PASS", "explanation": "trust me"}]
    candidate["release_approval"] = "APPROVED"
    for task in candidate["review_tasks"]:
        task["status"] = "APPROVED"
    report = review_artifact(path, store.put(candidate))
    assert report["release_sha256"] == candidate["release_sha256"]
    assert report["human_disposition"] == "NOT_VERIFIED"
    assert report["release_certification"] == "NOT_VERIFIED"
    assert report["queue_completeness"] == "NOT_VERIFIED"
    assert any(f["requirement_id"] == "RELEASE-SOURCE-IDENTITY" and f["result"] == "NOT_VERIFIED"
               for f in report["findings"])
    assert len(report["review_tasks"]) == 6
    assert "user@example.com" not in json.dumps(report)
    candidate["release_sha256"] = "0" * 64
    with pytest.raises(ValueError, match="identity mismatch"):
        review_artifact(path, store.put(candidate))


@pytest.mark.parametrize("edge", ["model", "policy", "workload", "evaluation"])
def test_release_rejects_coherently_rehashed_wrapper_forgery(experiment, edge):
    from dataclasses import replace

    from pii_workload.governance_plane.candidates import prepare_candidate
    from pii_workload.governance_plane.release import ReleaseTuple, verify_tuple
    _, workspace, store, dataset, split = experiment
    evaluation = evaluate_workspace(workspace, store, dataset, split, "regex", "bindings", bootstrap=20)
    simulation = simulate_policy(workspace, store, evaluation, "mask_detected_spans")
    release = ReleaseTuple(**store.get(prepare_candidate(workspace, store, simulation))["release_tuple"])
    evidence = store.get(release.evidence_sha256)
    if edge == "evaluation":
        altered = store.get(evaluation)
        altered["eval_run_id"] = "other"
        evidence["detector_evaluation_sha256"] = store.put(altered)
    else:
        field = edge + "_release"
        altered = store.get(getattr(release, field))
        if edge == "model":
            altered["detector"]["id"] = "invented"
        elif edge == "policy":
            altered["definition"]["id"] = "invented"
        else:
            altered["components"]["policy"] = altered["components"]["detector"]
        digest = store.put(altered)
        release = replace(release, **{field: digest})
        evidence[field] = digest
        if edge == "model":
            policy = store.get(release.policy_release)
            policy["model_release"] = digest
            policy_ref = store.put(policy)
            release = replace(release, policy_release=policy_ref)
            evidence["policy_release"] = policy_ref
    release = replace(release, evidence_sha256=store.put(evidence))
    findings = {f["requirement_id"]: f["result"] for f in verify_tuple(release, store, workspace=workspace)}
    assert findings["RELEASE-EVIDENCE-BINDING"] == "PASS"
    assert findings["RELEASE-MEASURED-EXPERIMENT"] == "FAIL"
