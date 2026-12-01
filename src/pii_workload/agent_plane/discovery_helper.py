"""Optional local decision helper; measured facts and action text stay deterministic."""

import hashlib
import json
from time import perf_counter
from urllib.parse import urlsplit
from urllib.request import ProxyHandler, Request, build_opener

from pii_workload.agent_plane.proposals import NoRedirect


def suggest_next(report, *, endpoint, model):
    url = urlsplit(endpoint)
    if (url.scheme != "http" or url.hostname not in {"127.0.0.1", "::1"}
            or url.username or url.password or url.query or url.fragment
            or url.path != "/v1/chat/completions"):
        raise ValueError("explicit loopback chat-completions endpoint required")
    if not isinstance(model, str) or not 1 <= len(model) <= 1024:
        raise ValueError("explicit local model identifier required")
    aggregate = {key: report[key] for key in
                 ("records_scanned", "valid_object_records", "malformed_records", "duplicate_records", "sample_limited")}
    aggregate["fields"] = [{key: field[key] for key in
                            ("absent", "null", "blank", "nonblank_strings", "string_arrays", "mean_string_characters")}
                           for field in report["fields"]]
    choices = {}

    def choice(name, text, evidence):
        choices[name] = {"next_step": text, "evidence": evidence}

    if aggregate["malformed_records"]:
        choice("inspect_malformed", "Inspect malformed records in a separate local copy; do not silently discard them.",
               {"malformed_records": aggregate["malformed_records"]})
    if aggregate["duplicate_records"]:
        choice("inspect_duplicates", "Inspect repeated records before splitting; repetition alone does not justify deletion.",
               {"duplicate_records": aggregate["duplicate_records"]})
    missing = sum(f["absent"] + f["null"] + f["blank"] for f in aggregate["fields"])
    if missing:
        choice("inspect_missingness", "Inspect field missingness in the first-look report before deciding how to handle it.",
               {"missing_field_occurrences": missing})
    if report["text_candidates"]:
        choice("confirm_text", "Confirm the intended text field, then follow its sample-and-preview command below.",
               {"candidate_count": len(report["text_candidates"])})
    if report["token_candidates"]:
        choice("inspect_tokens", "Check whether string arrays are text tokens with preserved spacing before choosing --join-tokens.",
               {"candidate_count": len(report["token_candidates"])})
    if not choices:
        choice("inspect_export", "Inspect the export format locally; this scan offers no usable text candidate.",
               {"records_scanned": aggregate["records_scanned"]})
    evidence = {"aggregate": aggregate, "choices": choices}
    receipt = {"schema_version": 1, "kind": "discovery_helper", "authority": "ADVISORY",
               "evidence_sha256": hashlib.sha256(json.dumps(evidence, sort_keys=True).encode()).hexdigest(),
               **evidence, "requested_model": model, "status": "UNAVAILABLE", "selection": None,
               "source_mutated": False, "execution": "NOT_STARTED", "release_approval": "NOT_VERIFIED",
               "model_identity_attestation": "NOT_VERIFIED"}
    prompt = ("Choose one useful next investigation for a solo builder. Facts are bounded-prefix measurements, "
              "not whole-corpus findings. No labels, safety, model accuracy or release approval can be inferred. "
              'Return only JSON matching {"choice":"CHOICE_ID"}. The literal property name MUST be "choice"; '
              'replace only CHOICE_ID with a listed choice ID. No other properties. '
              "No tools, prose, commands, or invented measurements. " + json.dumps(evidence))
    body = {"model": model, "messages": [{"role": "user", "content": prompt}], "max_tokens": 900,
            "temperature": 0, "stream": False, "response_format": {"type": "json_object"}}
    started = perf_counter()
    try:
        opener = build_opener(ProxyHandler({}), NoRedirect())
        request = Request(endpoint, data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
        with opener.open(request, timeout=15) as response:
            raw = response.read(65537)
        if len(raw) > 65536:
            raise ValueError("oversized response")
        result = json.loads(raw)
        answer = result["choices"][0]
        if answer.get("finish_reason") != "stop" or answer["message"].get("tool_calls"):
            raise ValueError("incomplete or tool-bearing response")
        decision = json.loads(answer["message"]["content"])
        if (not isinstance(decision, dict) or set(decision) != {"choice"}
                or not isinstance(decision["choice"], str) or decision["choice"] not in choices):
            raise ValueError("unsupported decision")
        receipt.update(status="SUGGESTED", selection=decision["choice"])
        for key in ("id", "model", "system_fingerprint"):
            value = result.get(key)
            receipt["reported_" + key] = value[:1024] if isinstance(value, str) else None
    except (OSError, ValueError, KeyError, TypeError, IndexError) as error:
        # Do not echo arbitrary server payloads or error bodies into the terminal.
        receipt["failure_type"] = type(error).__name__
    receipt["elapsed_seconds"] = perf_counter() - started
    return receipt


def render_suggestion(receipt):
    disclosure = "Optional local helper request attempted with aggregate counts only, not field names, paths or corpus text."
    if receipt["status"] != "SUGGESTED":
        return disclosure + "\nHelper unavailable or rejected; use the measured first-look guidance above."
    selected = receipt["choices"][receipt["selection"]]
    return (disclosure + "\nSuggested next investigation (not a verified priority): " + selected["next_step"]
            + "\nMeasured support: " + json.dumps(selected["evidence"]) + "\nNo preparation action was executed.")
