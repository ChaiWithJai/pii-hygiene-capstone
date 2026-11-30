#!/usr/bin/env bash
# Compatibility entry point; the graph and commands live in scripts.pipeline.
set -euo pipefail
cd "$(dirname "$0")/.."
export PYTHONPATH="$(pwd)/src:$(pwd)${PYTHONPATH:+:$PYTHONPATH}"
PY="${PYTHON:-.venv/bin/python}"
batch="${PII_BATCH_ID:-local_dev_001}"
limit=0
docs=1000
extra=()
for arg in "$@"; do
  case "$arg" in
    --quick) limit=2000; docs=60 ;;
    --limit=*) limit="${arg#*=}" ;;
    --doc-count=*) docs="${arg#*=}" ;;
    --batch-id=*) batch="${arg#*=}" ;;
    --deterministic-only) extra+=(--deterministic-only) ;;
    --skip-generate) echo 'Unverified artifact reuse is no longer supported; use a frozen workspace release.' >&2; exit 2 ;;
    *) echo "unknown argument: $arg" >&2; exit 2 ;;
  esac
done
run="run_$(date -u +%Y%m%dT%H%M%S)_$$"
exec "$PY" -m scripts.pipeline --run-id "$run" --eval-run-id "eval_$run" \
  --batch-id "$batch" --limit "$limit" --doc-count "$docs" \
  --dbt "${DBT:-.venv/bin/dbt}" "${extra[@]}"
