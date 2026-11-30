# PRD and RFC contract agents

Two persistent advisory agents review every pipeline run against the canonical
contracts. They do not replace dbt gates, change the triage policy, or certify
missing evidence.

- The **PRD Product Agent** evaluates the product JTBD, acceptance criteria,
  ML-best-practice evidence, reviewer workflow, and privacy/utility claim boundary.
- The **RFC Architecture Agent** evaluates runtime sequencing, trust boundaries,
  data grain, idempotency, observability, artifact durability, and portability claims.

Both run after ML evaluation and again after triage and the pipeline summary.
The deterministic checks are authoritative. If the installed OpenCode CLI is
available, it receives only the canonical document, frozen evidence bundle, and
deterministic findings and writes an additional source-cited narrative. A missing
or failed OpenCode invocation is recorded as `UNAVAILABLE` and does not block the
pipeline.

## Manual certification

After a reviewer resolves the queue, rerun the final checkpoint so human
disposition is captured in a new content-addressed evidence bundle:

```bash
python -m agent.contract_review \
  --phase final \
  --batch-id scale_verification \
  --eval-run-id <eval_run_id>
```

Use `--agent prd` or `--agent rfc` to run one contract, and
`--deterministic-only` when OpenCode is intentionally disabled.

Evidence and Markdown reports are stored beneath
`data/evidence/contract_reviews/<batch>/<eval>/<phase>/`. Review metadata and
atomic findings are also written to `governance.contract_agent_runs` and
`governance.contract_agent_findings`. A repeated invocation against identical
evidence is idempotent.

## Interpretation

The verdict is advisory and is never a substitute for the existing dbt gate.
`NOT_VERIFIED` is deliberately distinct from failure and success. In particular,
Snowflake, GCP, BigQuery, and Kubernetes remain unverified until runtime evidence
exists. Detector, fine-tune, ensemble, and redaction-policy metrics must remain
separate; a detector-plus-policy cleanliness score cannot be published as a model
score.
