"""Advisory preparation checklist derived exclusively from measured aggregates."""

from pii_workload.data_plane.profiling import profile_corpus
from pii_workload.runtime.provenance import workload_identity


def prepare_corpus(workspace, store):
    """Recompute evidence; never accept a model's measurements or mutate sources."""
    profile_ref = profile_corpus(workspace, store)
    profile = store.get(profile_ref)
    findings = []

    def finding(code, result, value, pointer, explanation, next_step):
        findings.append({"code": code, "result": result, "measured_value": value,
                         "evidence_ref": f"{profile_ref}#{pointer}",
                         "explanation": explanation, "next_step": next_step})

    finding("CORPUS_VOLUME", "WARNING" if not profile["records"] else "PASS",
            profile["records"], "/records", "Number of source records read, not validated documents.",
            "Review source coverage against intended use; volume alone does not prove suitability.")
    for index, source in enumerate(profile["sources"]):
        prefix = f"/sources/{index}"
        for role in ("id", "text", "spans"):
            counts = source["mapped_fields"][role]
            missing = {state: counts.get(state, 0) for state in ("absent", "null", "blank")}
            finding("MISSING_" + role.upper(), "WARNING" if sum(missing.values()) else "PASS",
                    missing, f"{prefix}/mapped_fields/{role}",
                    f"Mapped {role} missingness among object records; malformed records are separate.",
                    "Confirm the field mapping. Preserve missingness; do not silently impute or drop rows.")
        for key, explanation, action in (
            ("malformed_records", "Records that could not be read as objects.",
             "Inspect locally and quarantine invalid records; retain original bytes."),
            ("invalid_annotation_container_records", "Annotations absent or not a parseable list.",
             "Review annotation format; missing annotations must not become negative labels."),
            ("unknown_label_occurrences", "Annotation labels outside the declared taxonomy.",
             "Review taxonomy mappings explicitly; do not silently relabel."),
            ("empty_annotation_records", "Records with empty annotation lists, not verified PII-free negatives.",
             "Confirm annotation completeness with the data owner before interpreting detector scores."),
        ):
            finding(key.upper(), "WARNING" if source[key] else "PASS", source[key],
                    f"{prefix}/{key}", explanation, action)
    finding("ANNOTATION_COMPLETENESS", "NOT_VERIFIED", profile["annotation_completeness"],
            "/annotation_completeness", "The profile cannot establish label correctness or completeness.",
            "Review annotation quality; report detector metrics separately from policy outcomes.")
    return store.put({"schema_version": 1, "kind": "corpus_preparation",
                      "workspace_id": workspace.workspace_id,
                      "workspace_manifest_sha256": workspace.manifest_sha256,
                      "corpus_profile_sha256": profile_ref, "findings": findings,
                      "workload": workload_identity("corpus_preparation", {"helper": __file__}),
                      "authority": "ADVISORY", "mode": "DETERMINISTIC",
                      "execution": "NOT_STARTED", "release_approval": "NOT_VERIFIED",
                      "next_steps": [
                          "Review mappings, intended use, rights and risk thresholds with the operator.",
                          "Validate and quarantine before freezing group-aware splits.",
                          "Fit any learned preprocessing on training data only; keep test data untouched.",
                          "Compare detectors on identical validation splits using an explicitly confirmed plan.",
                          "Report intervals, error counts, slices and cost; mark unperformed checks explicitly.",
                      ]})


def render_preparation(report):
    lines = ["Corpus preparation — advisory; no data changes or experiments", ""]
    for item in report["findings"]:
        lines.extend([f"{item['result']} {item['code']}: {item['measured_value']}",
                      f"  {item['explanation']}", f"  Next: {item['next_step']}",
                      f"  Evidence: {item['evidence_ref']}"])
    lines.extend(["", "Operator checklist:", *[f"- {step}" for step in report["next_steps"]],
                  "", "Dataset release approval: NOT_VERIFIED"])
    return "\n".join(lines)
