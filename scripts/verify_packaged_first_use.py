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
steps = []

def run(name, args, answers=None):
    started = time.perf_counter()
    result = subprocess.run([cli, *args], cwd=root, input=answers, text=True, capture_output=True)
    steps.append({"name": name, "elapsed_seconds": time.perf_counter()-started, "exit_code": result.returncode})
    if result.returncode:
        raise RuntimeError(f"{name} failed: {result.stderr}")
    return result.stdout

source = root / "support.csv"
source.write_text('body\n"Contact synthetic@example.com about delivery."\n"My name is Rowan Example; keep this feedback useful."\n', encoding="utf-8")
before = hashlib.sha256(source.read_bytes()).hexdigest()
first = run("discovery", ["prepare", "--source", str(source)])
suggested = next(line for line in first.splitlines() if line.startswith("pii-data-agent prepare"))
run("sample_and_first_preview", shlex.split(suggested)[1:])
sample = root / "corpus-review/sample.json"
assert (root / "corpus-review/regex-preview/review.html").exists()
notes = root / "annotations"
run("annotation_save", ["annotate", "--sample", str(sample), "--directory", str(notes)], "uncertain\nq\n")
resume = run("annotation_resume", ["annotate", "--sample", str(sample), "--directory", str(notes)], "q\n")
assert "[UNCERTAIN]" in resume
for detector in ("regex", "contextual"):
    run(detector + "_preview", ["preview", "--sample", str(sample), "--detector", detector,
        "--policy", "mask_detected_spans", "--directory", str(root / detector)])
assert hashlib.sha256(source.read_bytes()).hexdigest() == before
receipts = [json.loads((root / name / "preview.json").read_text()) for name in ("regex", "contextual")]
assert receipts[0]["sample_sha256"] == receipts[1]["sample_sha256"]
assert all(r["accuracy"] == "NOT_MEASURED" and r["evaluation_eligible"] is False for r in receipts)
report = {"status": "PASS", "stages": steps, "summed_stage_seconds": sum(s["elapsed_seconds"] for s in steps),
          "source_sha256": before, "sample_sha256": receipts[0]["sample_sha256"],
          "source_unchanged": True, "annotation_resume_verified": True,
          "detectors": [{"id": r["detector"]["id"], "predicted_spans": sum(len(row["predictions"]) for row in r["results"])} for r in receipts],
          "limits": "Scripted synthetic walkthrough, not unseen-user usability, original benchmark, human approval, or before/after speedup. No annotation decisions consumed by preview."}
(root / "verification.json").write_text(json.dumps(report, indent=2))
print(json.dumps(report, indent=2))
