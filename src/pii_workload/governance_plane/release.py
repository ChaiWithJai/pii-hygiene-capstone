"""Verify a release's complete compatibility graph, not just its version labels.

This module establishes artifact integrity and scope, not the truth of an ML
measurement or a human identity. A valid tuple is ELIGIBLE_FOR_REVIEW, never an
automatic declaration that a corpus is safe or approved.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass

from pii_workload.data_plane.artifacts import ArtifactStore
from pii_workload.data_plane.splits import verified_split_documents
from pii_workload.governance_plane.evidence_graph import inspect_artifact
from pii_workload.workspace.manifest import (
    SHA256,
    Workspace,
    content_hash,
    file_hash,
    identifier,
    scoped_path,
)


@dataclass(frozen=True)
class ReleaseTuple:
    workspace_id: str
    workspace_manifest_sha256: str
    dataset_release: str
    split_manifest_sha256: str
    model_release: str
    policy_release: str
    workload_release: str
    eval_run_id: str
    evidence_sha256: str

    def __post_init__(self):
        identifier(self.workspace_id)
        identifier(self.eval_run_id)
        for field, value in asdict(self).items():
            if field not in {"workspace_id", "eval_run_id"} and (
                not isinstance(value, str) or not SHA256.fullmatch(value)
            ):
                raise ValueError(f"{field} must identify a content-addressed artifact")

    @property
    def sha256(self) -> str:
        return content_hash(asdict(self))


def verify_tuple(release: ReleaseTuple, store: ArtifactStore, *, workspace: Workspace | None = None) -> list[dict]:
    """Atomic findings name the exact edge that is missing or inconsistent."""
    bindings = {
        "dataset": (release.dataset_release, {}),
        "split": (release.split_manifest_sha256, {"dataset_release": release.dataset_release}),
        "model": (release.model_release, {
            "dataset_release": release.dataset_release,
            "split_manifest_sha256": release.split_manifest_sha256,
        }),
        "policy": (release.policy_release, {"model_release": release.model_release}),
        "workload": (release.workload_release, {}),
        "evidence": (release.evidence_sha256, {
            "dataset_release": release.dataset_release,
            "split_manifest_sha256": release.split_manifest_sha256,
            "model_release": release.model_release,
            "policy_release": release.policy_release,
            "workload_release": release.workload_release,
            "eval_run_id": release.eval_run_id,
        }),
    }
    manifest_result, source_result = "NOT_VERIFIED", "NOT_VERIFIED"
    if workspace is not None:
        matches = isinstance(workspace, Workspace) and workspace.workspace_id == release.workspace_id and workspace.manifest_sha256 == release.workspace_manifest_sha256
        manifest_result = "PASS" if matches else "FAIL"
        if matches and workspace.sources_verified:
            try:
                source_result = "PASS" if all(file_hash(scoped_path(workspace.root, source["path"])) == source["sha256"] for source in workspace.sources) else "FAIL"
            except OSError:
                source_result = "NOT_VERIFIED"
            except ValueError:
                source_result = "FAIL"
    findings = [
        {"requirement_id": "RELEASE-WORKSPACE-MANIFEST", "result": manifest_result,
         "evidence_ref": release.workspace_manifest_sha256,
         "explanation": "Loaded workspace identity comparison; a hash label alone is insufficient"},
        {"requirement_id": "RELEASE-SOURCE-IDENTITY", "result": source_result,
         "evidence_ref": release.workspace_manifest_sha256,
         "explanation": "Current source bytes checked separately from manifest identity; rights remain a human obligation"},
    ]
    for kind, (digest, edges) in bindings.items():
        requirement = f"RELEASE-{kind.upper()}-BINDING"
        try:
            artifact = store.get(digest)
        except FileNotFoundError:
            findings.append({"requirement_id": requirement, "result": "NOT_VERIFIED",
                             "evidence_ref": digest, "explanation": "artifact absent"})
            continue
        except ValueError:
            findings.append({"requirement_id": requirement, "result": "FAIL",
                             "evidence_ref": digest, "explanation": "artifact integrity failed"})
            continue
        expected = {"kind": kind, "schema_version": 1,
                    "workspace_id": release.workspace_id,
                    "workspace_manifest_sha256": release.workspace_manifest_sha256, **edges}
        mismatches = [key for key, value in expected.items()
                      if not isinstance(artifact, dict) or artifact.get(key) != value
                      or type(artifact.get(key)) is not type(value)]
        findings.append({"requirement_id": requirement, "result": "FAIL" if mismatches else "PASS",
                         "evidence_ref": digest,
                         "explanation": "mismatched fields: " + ", ".join(mismatches)
                         if mismatches else "artifact integrity and compatibility edges verified"})
    try:
        verified_split_documents(store, release.dataset_release, release.split_manifest_sha256,
                                 release.workspace_id, release.workspace_manifest_sha256)
        result, explanation = "PASS", "exact dataset membership and group isolation verified"
    except FileNotFoundError:
        result, explanation = "NOT_VERIFIED", "split or dataset document artifact absent"
    except (ValueError, KeyError, TypeError, AttributeError) as error:
        result, explanation = "FAIL", f"invalid split membership: {error}"
    findings.append({"requirement_id": "RELEASE-SPLIT-MEMBERSHIP", "result": result,
                     "evidence_ref": release.split_manifest_sha256, "explanation": explanation})
    result, explanation = "NOT_VERIFIED", "loaded workspace and measured experiment graph required"
    if manifest_result == "PASS":
        try:
            evidence = store.get(release.evidence_sha256)
            simulation_ref = evidence.get("policy_simulation_sha256")
            evaluation_ref = evidence.get("detector_evaluation_sha256")
            if not simulation_ref or not evaluation_ref:
                raise LookupError("measured experiment references absent")
            inspect_artifact(workspace, store, simulation_ref)
            simulation, evaluation = store.get(simulation_ref), store.get(evaluation_ref)
            model, policy = store.get(release.model_release), store.get(release.policy_release)
            workload = store.get(release.workload_release)
            checks = [
                simulation["detector_evaluation_sha256"] == evaluation_ref,
                evaluation["dataset_release"] == release.dataset_release,
                evaluation["split_manifest_sha256"] == release.split_manifest_sha256,
                evaluation["eval_run_id"] == release.eval_run_id,
                evaluation.get("scored_partition") == "test",
                model["detector"] == evaluation["detector"],
                policy["definition"] == simulation["policy"],
                policy["simulation_sha256"] == simulation_ref,
                workload["components"] == {"detector": evaluation["workload_release"],
                                           "policy": simulation["workload_release"]},
            ]
            for digest in workload["components"].values():
                component = store.get(digest)
                checks.append(component.get("kind") == "workload"
                              and component.get("workspace_id") == release.workspace_id
                              and component.get("workspace_manifest_sha256") == release.workspace_manifest_sha256
                              and bool(component.get("source_sha256")))
            if not all(checks):
                raise ValueError("experiment, registry or workload binding mismatch")
            result, explanation = "PASS", "measured experiment and component workload edges verified; detector not rerun"
        except FileNotFoundError:
            explanation = "measured experiment artifact absent"
        except (KeyError, ValueError, TypeError, AttributeError) as error:
            result, explanation = "FAIL", f"invalid measured experiment graph: {error}"
        except LookupError as error:
            explanation = str(error)
    findings.append({"requirement_id": "RELEASE-MEASURED-EXPERIMENT", "result": result,
                     "evidence_ref": release.evidence_sha256, "explanation": explanation})
    return findings


def review_readiness(release: ReleaseTuple, store: ArtifactStore, tasks: list[dict], *, workspace: Workspace | None = None) -> dict:
    """Scope every human task to this tuple; escalation is never approval.

    Queue completeness and reviewer authentication must be verified by the
    caller's authoritative queue adapter. Even a clean list cannot certify.
    """
    findings = verify_tuple(release, store, workspace=workspace)
    for task in tasks:
        scoped = (isinstance(task, dict) and task.get("release_sha256") == release.sha256
                  and task.get("workspace_id") == release.workspace_id)
        status = task.get("status") if isinstance(task, dict) else None
        result = "PASS" if scoped and status in {"APPROVED", "DISMISSED"} else "NOT_VERIFIED"
        if not scoped or status not in {"OPEN", "APPROVED", "DISMISSED", "ESCALATED"}:
            result = "FAIL"
        findings.append({"requirement_id": "RELEASE-HUMAN-TASK", "result": result,
                         "evidence_ref": task.get("id") if isinstance(task, dict) else None,
                         "explanation": "scoped terminal task" if result == "PASS" else "unresolved or invalid task"})
    eligible = all(f["result"] == "PASS" for f in findings)
    return {"release_sha256": release.sha256, "authority": "ADVISORY",
            "status": "ELIGIBLE_FOR_REVIEW" if eligible else "NOT_VERIFIED",
            "human_approval": "NOT_VERIFIED", "queue_completeness": "NOT_VERIFIED",
            "findings": findings}
