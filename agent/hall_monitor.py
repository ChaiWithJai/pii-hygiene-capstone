"""Explicit, advisory DeepSeek oversight with durable inputs and failure receipts."""

import argparse
import json
import shutil
import subprocess
from datetime import UTC, datetime
from pathlib import Path

from agent.contract_review import _extract_opencode_output
from pii_workload.data_plane.artifacts import ArtifactStore
from pii_workload.runtime.evidence_metrics import valid_measurement

ROOT = Path(__file__).resolve().parents[1]


def validate_packet(packet):
    if not isinstance(packet, dict) or set(packet) != {"task", "elapsed_minutes", "acceptance", "evidence"}:
        raise ValueError("packet requires task, elapsed_minutes, acceptance and evidence")
    if not isinstance(packet["task"], str) or not packet["task"].strip():
        raise ValueError("task required")
    if not valid_measurement(packet["elapsed_minutes"]):
        raise ValueError("invalid elapsed minutes")
    acceptance = packet["acceptance"]
    if not isinstance(acceptance, dict) or not acceptance or any(
        not isinstance(k, str) or not k or v not in ("PASS", "FAIL", "NOT_VERIFIED")
        for k, v in acceptance.items()
    ):
        raise ValueError("explicit acceptance results required")
    evidence = packet["evidence"]
    if not isinstance(evidence, dict) or not evidence or any(
        not isinstance(k, str) or not k or not isinstance(v, str) or not v
        for k, v in evidence.items()
    ):
        raise ValueError("named text evidence required")


def parse_review(text, references):
    review = json.loads(text)
    if not isinstance(review, dict) or set(review) != {"summary", "objections"}:
        raise ValueError("invalid review schema")
    if not isinstance(review["summary"], str) or not review["summary"].strip():
        raise ValueError("summary required")
    if not isinstance(review["objections"], list):
        raise ValueError("objections must be a list")
    for item in review["objections"]:
        if not isinstance(item, dict) or set(item) != {"severity", "evidence_refs", "explanation", "resolution"}:
            raise ValueError("invalid objection schema")
        if item["severity"] not in ("CRITICAL", "HIGH", "MEDIUM", "LOW"):
            raise ValueError("invalid severity")
        refs = item["evidence_refs"]
        if not isinstance(refs, list) or not refs or any(not isinstance(r, str) or r not in references for r in refs):
            raise ValueError("objection must cite supplied evidence")
        if any(not isinstance(item[k], str) or not item[k].strip() for k in ("explanation", "resolution")):
            raise ValueError("explanation and resolution required")
    return review


def review_packet(packet, store, *, timeout_seconds=120):
    validate_packet(packet)
    packet_ref = store.put(packet)  # Persist before contacting the model.
    contracts = {name: (ROOT / name).read_text() for name in ("prd.md", "rfc.md", ".opencode/agents/hall-monitor.md")}
    contracts_ref = store.put(contracts)
    fraction = sum(v == "PASS" for v in packet["acceptance"].values()) / len(packet["acceptance"])
    result = {"schema_version": 1, "kind": "hall_monitor_review", "authority": "ADVISORY",
              "packet_sha256": packet_ref, "contracts_sha256": contracts_ref,
              "started_at": datetime.now(UTC).isoformat(),
              "acceptance_fraction": fraction,
              "parent_takeover_required": packet["elapsed_minutes"] >= 30 and fraction < 0.5,
              "acceptance_evidence_attestation": "NOT_VERIFIED",
              "status": "UNAVAILABLE", "session_id": None, "review": None,
              "release_approval": "NOT_VERIFIED"}
    prompt = ('Review this delegation packet against the canonical contracts. Return JSON only: '
              '{"summary":string,"objections":[{"severity":"HIGH",'
              '"evidence_refs":["exact key from packet.evidence"],"explanation":string,"resolution":string}]}. '
              'No objections is not approval. Cite only supplied evidence keys. '
              'Check the parent as critically as the delegated models.\nCONTRACTS\n'
              + json.dumps(contracts) + '\nPACKET\n' + json.dumps(packet))
    executable = shutil.which("opencode")
    if executable is None:
        result["reason"] = "CLI_MISSING"
    else:
        try:
            process = subprocess.run([executable, "run", "--standalone", "--agent", "hall-monitor",
                                      "--format", "json", "--archived", prompt],
                                     cwd=ROOT, capture_output=True, text=True,
                                     timeout=timeout_seconds, check=False)
            result["response_sha256"] = store.put({"stdout": process.stdout, "stderr": process.stderr,
                                                    "returncode": process.returncode})
            session, narrative = _extract_opencode_output(process.stdout)
            result["session_id"] = session
            if process.returncode or not narrative or not session:
                result["reason"] = "SESSION_FAILED"
            else:
                result["review"] = parse_review(narrative, packet["evidence"])
                result["status"] = "COMPLETED"
        except subprocess.TimeoutExpired:
            result["reason"] = "TIMEOUT"
        except OSError:
            result["reason"] = "PROCESS_FAILED"
        except (ValueError, TypeError):
            result["reason"] = "MALFORMED_REVIEW"
    result["finished_at"] = datetime.now(UTC).isoformat()
    return store.put(result)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--packet", type=Path, required=True,
                        help="Explicitly selected, non-sensitive engineering evidence JSON sent to DeepSeek")
    parser.add_argument("--store", type=Path, required=True)
    args = parser.parse_args()
    store = ArtifactStore(args.store)
    digest = review_packet(json.loads(args.packet.read_text()), store)
    print(json.dumps({"hall_monitor_review_sha256": digest, **store.get(digest)}))


if __name__ == "__main__":
    main()
