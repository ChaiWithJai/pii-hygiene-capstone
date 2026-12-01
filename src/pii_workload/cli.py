"""Command-scoped help and arguments for the local workload CLI."""

import argparse
from pathlib import Path


def build_parser():
    parser = argparse.ArgumentParser(
        prog="pii-data-agent", description="Inspect a corpus, compare masking, and record evidence locally.",
        epilog="Start here: prepare --source corpus.csv (no labels needed). Try demo --directory example for a synthetic walkthrough. Use COMMAND --help for its options.")
    options = {
        "workspace": {"type": Path, "help": "Workspace manifest path"},
        "source": {"type": Path, "help": "Local source file"},
        "directory": {"type": Path, "help": "New private output directory; existing directories are never overwritten"},
        "sample": {"type": Path, "help": "Private preparation sample.json"},
        "annotations": {"type": Path, "help": "Saved annotation history for diagnostic comparison"},
        "compare": {"action": "store_true", "help": "Compare both local baselines on the same sample and masking policy; not accuracy"},
        "sample-sha256": {"help": "Expected preview sample identity"},
        "annotation-sha256": {"help": "Expected annotation revision identity"},
        "helper-report": {"type": Path, "help": "New receipt file for optional local discovery helper"},
        "text-field": {"help": "Explicit source field containing intended text"},
        "join-tokens": {"action": "store_true", "help": "Concatenate string tokens without adding separators"},
        "preview": {"action": "store_true", "help": "Also run the local regex/span-masking preview; no accuracy claim"},
        "interactive": {"action": "store_true", "help": "Gather explicit choices without a JSON file"},
        "format": {"choices": ["jsonl", "csv", "parquet"]},
        "contract": {"type": Path, "help": "Explicit setup decisions JSON (alternative to --interactive)"},
        "proposal": {"type": Path, "help": "Bounded experiments JSON (alternative to --interactive for research)"},
        "bootstrap": {"type": int, "default": 1000},
        "simulation": {"action": "append"},
        "status": {"choices": ["OPEN", "APPROVED", "DISMISSED", "ESCALATED"]},
        "review-state": {"help": "Prior decision snapshot; omit to start a separate review"},
    }
    for name in ("execution", "task", "reason", "dataset-release", "split-manifest", "detector", "eval-run-id",
                 "evaluation", "policy", "profile", "plan", "approve-plan", "endpoint", "model"):
        options[name] = {}
    parser.set_defaults(**{name.replace("-", "_"): spec.get("default", False if spec.get("action") == "store_true" else None)
                           for name, spec in options.items()})
    commands = [
        ("prepare", "Discover text and quality issues without labels", "source text-field directory join-tokens preview workspace endpoint model helper-report"),
        ("preview", "Inspect local masking and optional annotation drafts", "sample directory detector policy annotations compare sample-sha256 annotation-sha256"),
        ("annotate", "Save or resume private annotation drafts", "sample directory"),
        ("demo", "Run a fixed offline synthetic example", "directory"),
        ("init", "Create a workspace from explicit decisions", "source format directory contract interactive"),
        ("research", "Prepare a bounded validation experiment plan", "workspace proposal interactive"),
        ("execute", "Run an exactly approved plan", "workspace plan approve-plan"),
        ("review", "Inspect or record local experiment-task decisions", "workspace execution review-state task status reason"),
        ("validate", "Validate a workspace input contract", "workspace"),
        ("profile", "Profile workspace source data", "workspace"),
        ("ingest", "Validate and quarantine workspace records", "workspace"),
        ("split", "Freeze dataset membership", "workspace dataset-release"),
        ("evaluate", "Evaluate a declared detector on frozen test data", "workspace dataset-release split-manifest detector eval-run-id bootstrap"),
        ("propose", "Request a bounded local-model proposal", "workspace dataset-release split-manifest endpoint model"),
        ("plan", "Validate an explicit proposal and artifact references", "workspace profile proposal dataset-release split-manifest"),
        ("detectors", "List built-in detector definitions", ""),
        ("policies", "List built-in masking policies", ""),
        ("simulate", "Measure a masking policy against evaluation evidence", "workspace evaluation policy"),
        ("frontier", "Compare masking simulations", "workspace simulation"),
        ("recommend", "Prepare an advisory release candidate, not approval", "workspace simulation"),
    ]
    subparsers = parser.add_subparsers(dest="command", required=True, title="commands")
    for name, description, arguments in commands:
        child = subparsers.add_parser(name, help=description, description=description)
        if name == "prepare":
            child.epilog = ("Start: pii-data-agent prepare --source corpus.csv. "
                            "Then choose a text field from the printed commands to create a private masking preview. "
                            "No labels, model server or workspace contract required. "
                            "Discovery and preview do not measure accuracy or establish dataset safety.")
        for argument in arguments.split():
            spec = dict(options[argument])
            if name == "annotate" and argument == "directory":
                spec["help"] = "Private annotation history directory; reuse to resume"
            child.add_argument("--" + argument, **spec)
    return parser
