"""Installed CLI acceptance fixture: no handwritten decision/proposal JSON."""

import hashlib
import json
import shlex
import subprocess
import sys
import time
from pathlib import Path

cli, destination = sys.argv[1:]
root = Path(destination)
root.mkdir(mode=0o700)
source = root / "labeled.jsonl"
rows = []
for i in range(100):
    text = f"Fixture {i}: sample@example.com"
    rows.append({"key": str(i), "body": text, "annotations": [
        {"start": text.index("sample"), "end": len(text), "label": "email"}]})
source.write_text("\n".join(json.dumps(row) for row in rows), encoding="utf-8")
source_hash = hashlib.sha256(source.read_bytes()).hexdigest()
stages = []


def run(name, args, answers=None):
    start = time.perf_counter()
    result = subprocess.run([cli, *args], cwd=root, input=answers, text=True, capture_output=True)
    stages.append({"name": name, "elapsed_seconds": time.perf_counter() - start, "exit_code": result.returncode})
    if result.returncode:
        raise RuntimeError(f"{name}: {result.stderr}")
    return result.stdout


workspace = root / "workspace/workspace.json"
run("guided_init", ["init", "--source", str(source), "--format", "jsonl", "--directory", str(workspace.parent),
                    "--interactive"],
    "guided-fixture\nSynthetic research\nGenerated synthetic fixture\nkey\nbody\nannotations\n"
    "email\nEmail address\nno\n0.01\n0.3\n0.05\nCREATE\n")
handoff = run("guided_plan", ["research", "--workspace", str(workspace), "--interactive"],
              "1,2\n20\nCompare span masking with whole-document masking\nPLAN\n")
command = next(line for line in handoff.splitlines() if line.startswith("pii-data-agent execute"))
execution = json.loads(run("approved_execution", shlex.split(command)[1:]))
assert execution["status"] == "COMPLETED"
assert Path(execution["report"]).is_file()
review_ref = execution["experiment_review_sha256"]
artifacts = workspace.parent / ".pii/artifacts"
review_path = artifacts / review_ref[:2] / review_ref
review_bytes = review_path.read_bytes()
review = json.loads(review_bytes)
decision = json.loads(run("record_demo_escalation", [
    "review", "--workspace", str(workspace), "--execution", execution["execution_sha256"],
    "--task", review["review_tasks"][0]["task_id"], "--status", "ESCALATED",
    "--reason", "Synthetic automated walkthrough, not a human approval; coverage needs review."]))
resumed = json.loads(run("reopen_review_snapshot", [
    "review", "--workspace", str(workspace), "--execution", execution["execution_sha256"],
    "--review-state", decision["review_state_sha256"]]))
assert resumed["report"] == decision["report"]
assert "1 ESCALATED" in Path(resumed["report"]).read_text()
assert review_path.read_bytes() == review_bytes
assert all(t["status"] == "OPEN" for t in json.loads(review_bytes)["review_tasks"])
assert source_hash == hashlib.sha256(source.read_bytes()).hexdigest()
assert decision["release_approval"] == "NOT_VERIFIED"
report = {"status": "PASS", "source_sha256": source_hash, "stages": stages,
          "execution_sha256": execution["execution_sha256"], "review_state_sha256": decision["review_state_sha256"],
          "report": resumed["report"], "source_unchanged": True, "original_review_unchanged": True,
          "release_approval": "NOT_VERIFIED",
          "limits": "Scripted synthetic labeled corpus. Excludes human deliberation; not unfamiliar-user acceptance, annotation export, trained-model reproduction or final release certification."}
(root / "verification.json").write_text(json.dumps(report, indent=2))
print(json.dumps(report, indent=2))
