"""Validate untrusted experiment proposals before admitting any execution."""

from pii_workload.data_plane.experiments import builtin_detectors
from pii_workload.data_plane.policies import builtin_policies
from pii_workload.data_plane.profiling import profile_corpus
from pii_workload.data_plane.splits import verified_split_documents

MAX_EXPERIMENTS = 8
MAX_BOOTSTRAP = 2000
MAX_VALIDATION_DOCUMENTS = 10000


def prepare_plan(workspace, store, profile_ref, dataset_ref, split_ref, proposal):
    """Proposal text never becomes shell, paths, imports, or release approval."""
    if not isinstance(proposal, dict) or set(proposal) != {"rationale", "experiments"}:
        raise ValueError("proposal requires only rationale and experiments")
    rationale = proposal["rationale"]
    if not isinstance(rationale, str) or not 1 <= len(rationale.strip()) <= 4000:
        raise ValueError("bounded rationale required")
    experiments = proposal["experiments"]
    if not isinstance(experiments, list) or not 1 <= len(experiments) <= MAX_EXPERIMENTS:
        raise ValueError("experiment count exceeds allowed budget")
    detectors = {entry["id"]: dict(entry) for entry in workspace.detectors}
    policies = {entry["id"]: dict(entry) for entry in workspace.policies}
    runtime_detectors, runtime_policies = builtin_detectors(), builtin_policies()
    validated, seen = [], set()
    for experiment in experiments:
        if not isinstance(experiment, dict) or set(experiment) != {"detector", "policy", "bootstrap"}:
            raise ValueError("only detector, policy and bootstrap actions are allowed")
        detector, policy, bootstrap = (experiment[k] for k in ("detector", "policy", "bootstrap"))
        if not isinstance(detector, str) or detectors.get(detector) not in runtime_detectors:
            raise ValueError("detector is not a declared supported implementation")
        if not isinstance(policy, str) or policies.get(policy) not in runtime_policies:
            raise ValueError("policy is not a declared supported implementation")
        if type(bootstrap) is not int or not 20 <= bootstrap <= MAX_BOOTSTRAP:
            raise ValueError("bootstrap exceeds allowed budget")
        if (detector, policy) in seen:
            raise ValueError("duplicate detector-policy experiment")
        seen.add((detector, policy))
        validated.append({"detector": detectors[detector], "policy": policies[policy], "bootstrap": bootstrap})
    partitions = verified_split_documents(store, dataset_ref, split_ref, workspace.workspace_id, workspace.manifest_sha256)
    test_count = len(partitions["validation"])
    if not 1 <= test_count <= MAX_VALIDATION_DOCUMENTS:
        raise ValueError("validation document count exceeds allowed budget")
    # Recompute the source profile; an arbitrary content-addressed claim is insufficient.
    if profile_corpus(workspace, store) != profile_ref:
        raise ValueError("profile does not match current source measurements")
    dataset = store.get(dataset_ref)
    if dataset.get("source_hashes") != {s["id"]: s["sha256"] for s in workspace.sources}:
        raise ValueError("dataset source identities differ from workspace")
    return store.put({"schema_version": 1, "kind": "experiment_plan",
                      "workspace_id": workspace.workspace_id,
                      "workspace_manifest_sha256": workspace.manifest_sha256,
                      "corpus_profile_sha256": profile_ref, "dataset_release": dataset_ref,
                      "split_manifest_sha256": split_ref, "rationale": rationale,
                      "experiments": validated, "validation_documents": test_count, "scored_partition": "validation",
                      "budget": {"max_experiments": MAX_EXPERIMENTS, "max_bootstrap": MAX_BOOTSTRAP,
                                 "max_validation_documents": MAX_VALIDATION_DOCUMENTS},
                      "status": "AWAITING_OPERATOR_EXECUTION", "authority": "ADVISORY",
                      "release_approval": "NOT_VERIFIED"})
