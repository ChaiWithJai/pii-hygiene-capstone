import hashlib
import html
import json
import re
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
first_page = root / "corpus-review/regex-preview/review.html"
first_bytes = first_page.read_bytes()
comparison_command = next(html.unescape(block) for block in re.findall(r"<pre>(.*?)</pre>", first_page.read_text(), re.S)
                          if "--compare" in block)
run("paired_diagnostic_comparison", shlex.split(comparison_command)[1:])
paired = json.loads((first_page.parent / "comparison/preview.json").read_text())
assert paired["changed_examples"] == 1
assert paired["sample_sha256"] == hashlib.sha256(sample.read_bytes()).hexdigest()
assert paired["accuracy"] == "NOT_MEASURED" and not paired["evaluation_eligible"]
assert first_page.read_bytes() == first_bytes
comparison_page = first_page.parent / "comparison/review.html"
annotation_command = next(html.unescape(block) for block in re.findall(r"<pre>(.*?)</pre>", comparison_page.read_text(), re.S)
                          if block.startswith("pii-data-agent annotate"))
annotation_args = shlex.split(annotation_command)[1:]
notes = Path(annotation_args[annotation_args.index("--directory") + 1])
annotation_output = run("annotation_save", annotation_args,
    "mark\nsynthetic@example.com\nEMAIL\ndone\nemail addresses\nuncertain\n")
draft_command = next(line for line in annotation_output.splitlines() if line.startswith("pii-data-agent preview"))
run("printed_draft_comparison", shlex.split(draft_command)[1:])
resume = run("annotation_resume", annotation_args, "next\nq\n")
assert "[UNCERTAIN]" in resume
saved_notes = {p.name: p.read_bytes() for p in notes.glob("revision-*.json")}
for detector in ("regex", "contextual"):
    run(detector + "_preview", ["preview", "--sample", str(sample), "--detector", detector,
        "--policy", "mask_detected_spans", "--annotations", str(notes), "--directory", str(root / detector)])
assert hashlib.sha256(source.read_bytes()).hexdigest() == before
receipts = [json.loads((root / name / "preview.json").read_text()) for name in ("regex", "contextual")]
assert receipts[0]["sample_sha256"] == receipts[1]["sample_sha256"]
assert all(r["accuracy"] == "NOT_MEASURED" and r["evaluation_eligible"] is False for r in receipts)
for receipt in receipts:
    drafts = [row["annotation_draft"] for row in receipt["results"]]
    assert [d["status"] for d in drafts] == ["REVIEWED", "UNCERTAIN"]
    assert drafts[0]["marks"][0]["masked_characters"] == len("synthetic@example.com")
    assert drafts[1]["marks"] == []
    assert receipt["annotation_revision_sha256"] == hashlib.sha256(saved_notes[sorted(saved_notes)[-1]]).hexdigest()
assert saved_notes == {p.name: p.read_bytes() for p in notes.glob("revision-*.json")}
report = {"status": "PASS", "stages": steps, "summed_stage_seconds": sum(s["elapsed_seconds"] for s in steps),
          "source_sha256": before, "sample_sha256": receipts[0]["sample_sha256"],
          "source_unchanged": True, "annotation_resume_verified": True, "draft_comparison_verified": True,
          "paired_diagnostic_comparison_verified": True,
          "printed_annotation_handoff_verified": True,
          "printed_draft_comparison_handoff_verified": True,
          "detectors": [{"id": r["detector"]["id"], "predicted_spans": sum(len(row["predictions"]) for row in r["results"])} for r in receipts],
          "limits": "Scripted synthetic walkthrough, not unseen-user usability, original benchmark, human approval, or before/after speedup. Draft marks inform diagnostic coverage only, not performance scoring."}
(root / "verification.json").write_text(json.dumps(report, indent=2))
print(json.dumps(report, indent=2))
