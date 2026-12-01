"""Loopback-only, tool-free proposal generation with deterministic admission."""

import json
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from pii_workload.agent_plane.plans import prepare_plan
from pii_workload.data_plane.profiling import profile_corpus


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise ValueError("local proposal endpoint must not redirect")


def propose_local(workspace, store, dataset_ref, split_ref, *, endpoint, model):
    url = urlsplit(endpoint)
    if (url.scheme != "http" or url.hostname not in {"127.0.0.1", "::1"}
            or url.username or url.password or url.query or url.fragment
            or url.path != "/v1/chat/completions"):
        raise ValueError("explicit loopback chat-completions endpoint required")
    if not isinstance(model, str) or not model or len(model) > 1024:
        raise ValueError("explicit local model identifier required")
    profile_ref = profile_corpus(workspace, store)
    profile = store.get(profile_ref)
    # Exclude raw values, source names/paths, intended-use prose and arbitrary taxonomy strings.
    aggregate = [{k: source[k] for k in ("records", "malformed_records", "mapped_fields",
                                        "empty_annotation_records", "invalid_annotation_container_records",
                                        "unknown_label_occurrences")}
                 for source in profile["sources"]]
    choices = {"detectors": [d["id"] for d in workspace.detectors],
               "policies": [p["id"] for p in workspace.policies]}
    prompt = ("Propose a small validation-only detector/policy comparison. Return only JSON with exactly "
              "rationale (short string) and experiments (1 to 8 objects containing detector, policy, bootstrap). "
              "Choose only listed IDs, distinct detector/policy pairs, and bootstrap=100. "
              "Do not claim safety or approval; empty annotations are not verified negatives. "
              "No tools, code, commands, or paths. Data: " + json.dumps({"sources": aggregate, **choices}))
    request_body = {"model": model, "messages": [{"role": "user", "content": prompt}],
                    "max_tokens": 1500, "temperature": 0, "stream": False,
                    "response_format": {"type": "json_object"}}
    request = Request(endpoint, data=json.dumps(request_body).encode(),
                      headers={"Content-Type": "application/json"}, method="POST")
    opener = build_opener(ProxyHandler({}), NoRedirect())
    with opener.open(request, timeout=60) as response:
        raw = response.read(65537)
    if len(raw) > 65536:
        raise ValueError("proposal response exceeds 64 KiB")
    response = json.loads(raw)
    choice = response["choices"][0]
    if choice.get("finish_reason") != "stop" or choice["message"].get("tool_calls"):
        raise ValueError("incomplete or tool-bearing proposal rejected")
    proposal = json.loads(choice["message"]["content"])
    plan_ref = prepare_plan(workspace, store, profile_ref, dataset_ref, split_ref, proposal)
    return store.put({"schema_version": 1, "kind": "agent_proposal",
                      "workspace_id": workspace.workspace_id,
                      "workspace_manifest_sha256": workspace.manifest_sha256,
                      "plan_sha256": plan_ref, "corpus_profile_sha256": profile_ref,
                      "requested_model": model, "reported_model": response.get("model"),
                      "runtime_fingerprint": response.get("system_fingerprint"),
                      "usage": response.get("usage"), "model_identity_attestation": "NOT_VERIFIED",
                      "authority": "ADVISORY", "execution": "NOT_STARTED",
                      "release_approval": "NOT_VERIFIED"})
