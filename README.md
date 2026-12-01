# PII Hygiene Capstone

A local-first agentic PII data-engineering framework for helping ML teams turn
heterogeneous corpora into evidence-backed, human-approved training datasets.
The adoption unit is a workspace with an intended-use contract, source manifest,
taxonomy, detector registry, risk thresholds, and frozen dataset/split artifacts—not
a pretrained checkpoint. Model fine-tuning is a downstream dogfood workload.

The reference training and benchmark implementation lives in
`examples/post_training_privacy_filter/`; `ml.*` imports and commands remain
compatibility adapters. Moving those scripts does not claim that their original
checkpoint benchmark has been reproduced.

The PostgreSQL evaluation job is also an example adapter:
`examples/post_training_privacy_filter/warehouse_evaluation.py`. The documented
`python -m ml.evaluate_pii_detectors` entry point remains available. The installable
detector/scoring core does not import the capstone database layer. Code-identity
changes invalidate old detector registrations; do not rewrite historical manifests
or claim new code reproduced their results without rerunning it.

**Refactor in progress:** workspace ingestion, quarantine, frozen splits and bounded
regex evaluation are implemented, alongside two bounded masking simulations and a
same-input privacy–utility-proxy frontier. Agent-led experiment planning and
human-approved release certification are not yet a complete workspace workflow.
The existing PostgreSQL/Airflow path remains available.

## Start with your own data — no labels or setup contract

Requires Python 3.12 or newer with `venv` support. From this checkout, in a POSIX
shell (Linux/macOS), install into an isolated environment:

```bash
python3 -m venv .venv
. .venv/bin/activate
python -m pip install .
pii-data-agent prepare --source conversations.csv
```

CSV and JSONL work without a model, service, workspace manifest or annotations.
The first look identifies possible text fields, missing values, malformed records
and exact repeated records, then explains the next useful investigation. It reads
at most 1,000 records (16 MiB input budget), emits no example values, and changes
nothing. Field suggestions are heuristics, not accepted mappings; numeric IDs or
long codes can be mistaken for text. Nested text is not flattened automatically.
This is corpus discovery, not PII detection or an accuracy measurement.
String-array fields (such as SPY's `tokens`) are also listed. When the array really
contains text tokens with spacing preserved, add `--join-tokens` to the confirmed
sample command. This concatenates without separators and records that conversion;
it does not infer spacing, annotation offsets, labels, or values for placeholders.
Mixed-type arrays and empty results are not usable text samples.

The first-look output offers a ready-to-copy command for each candidate. Choose
the field you intend to inspect; length ordering is not endorsement. Names such
as `masked_text` trigger a warning because transformed text can hide the original
detector problem, but field names alone do not prove meaning. For example:

```bash
pii-data-agent prepare --source conversations.csv --text-field conversation_body --directory corpus-review --preview
```

Open `corpus-review/regex-preview/review.html` to see original versus masked text.
The opt-in `--preview` runs the fixed local regex detector and span masking immediately;
no annotations or model download are needed. Omit it to inspect the sample without
running a detector. No accuracy or release-safety claim is made.

<details>
<summary>Optional: use an existing local model to suggest what to investigate</summary>

If you already run a local OpenAI-compatible model server, an optional preparation
helper can suggest which measured issue to investigate first:

```bash
pii-data-agent prepare --source conversations.csv \
  --endpoint http://127.0.0.1:8192/v1/chat/completions --model YOUR_LOCAL_MODEL_ID \
  --helper-report preparation-helper.json
```

Use a new report filename. The helper receives numeric aggregates, not field
names, source paths or text. It chooses from supported next investigations; it
cannot alter data, accept mappings, create labels or execute experiments. Its
priority is advisory, not verified. All measured warnings remain visible. A
timeout or invalid response is saved as `UNAVAILABLE`, and ordinary discovery
remains useful. No model server is required unless you opt into this command.

</details>

The preview includes a ready-to-copy comparison command. It runs both local
baselines on the same sample with the same masking policy and shows changed
examples first in one report. Sample identity (and any saved annotation revision)
is pinned; if it changed, inspect a fresh preview first. No workspace contract or
labels are needed. Differences in detections and masked characters are diagnostic,
not a ranking of detector accuracy or measured downstream training utility.

`corpus-review/review.html` contains up to 12 distinct examples spread across
observed text lengths. This explicitly creates a local copy of raw text: keep the
folder private. Files have owner-only permissions; existing directories are not
overwritten. The sample is not random or representative and must not be used as
an evaluation set. The page does not save decisions or invent labels.

If you omitted `--preview`, run that same baseline separately. No labels are needed:

```bash
pii-data-agent preview --sample corpus-review/sample.json --detector regex \
  --policy mask_detected_spans --directory corpus-review/regex-preview
```

Open the printed report to compare original text, predicted spans and masked text.
Both files remain private and may still contain sensitive data. The command runs
only the chosen built-in detector (`regex` or `contextual`) and policy
(`mask_detected_spans` or `mask_flagged_document`), without a model download or
network access. It accepts up to 12 examples, 100,000 characters each, in a sample
file no larger than 2 MiB. Use a new directory for each preview. Detector misses
and excessive masking help identify the next annotation or experiment question;
no accuracy, corpus-wide risk or downstream utility is measured.

Optionally, after inspecting the preview, save annotation drafts for sensitive
text you want detectors to recognize:

```bash
pii-data-agent annotate --sample corpus-review/sample.json --directory corpus-review/annotations
```

The terminal shows each full example. `mark` asks for exact sensitive text and your
label; repeated text requires choosing its occurrence. `undo` removes the last
mark while retaining prior revisions. `done` completes a marked
example, while `none` explicitly records a reviewed empty example. Both require
your review scope. `uncertain` and `skip` never become negative labels. `q` quits;
repeat the command to resume; completed examples offer `reopen` for corrections.
Each change saves a private revision without copying
raw text again. Keep the original sample unchanged. These are human annotation
drafts, not automatically accepted labels: taxonomy mapping and an evaluation-data
export remain unimplemented. Do not use this length-selected sample as a benchmark.

On exit, the annotation command prints a ready-to-run comparison against your saved
marks. It pins the sample and annotation revision and chooses a new report folder;
both local baselines use the same masking policy. Run it to inspect what each one
misses or masks unnecessarily. Changed drafts require a fresh command; unknown
examples remain unknown. This is diagnostic mark coverage, not an accuracy score.

To see how masking treats your saved marks, add the revision directory to a new preview:

```bash
pii-data-agent preview --sample corpus-review/sample.json --annotations corpus-review/annotations \
  --detector regex --policy mask_detected_spans --directory corpus-review/annotated-preview
```

The report shows each draft's status, review scope and how many characters of each
mark the policy masked. It verifies the sample identity and revision chain, and
records the exact revision hash without changing the drafts. Unknown or skipped
examples remain unknown; unmarked text is not assumed safe. This is a diagnostic
comparison against your marks, not detector label accuracy, F1 or corpus recall.

After inspecting examples, the explicit workspace flow below supports reproducible
evaluations. Guided transition from inspection to a confirmed workspace remains
unfinished; no labels or risk thresholds are inferred.

## Try a complete synthetic example

After the isolated installation above (keep that environment activated):

```bash
pii-data-agent demo --directory my-first-project
```

Open `my-first-project/review.html`. This single command creates a synthetic
workspace, profiles 101 records, quarantines one deliberately malformed annotation,
freezes splits, compares two deterministic baselines and two masking policies on
validation data, and creates persistent OPEN review tasks. It uses no Docker,
database, credentials, model downloads or runtime network access. Installation may
download Python dependencies. Existing directories are never overwritten.

The report shows measured missingness, error counts, bootstrap intervals, policy
tradeoffs, scoped timings and links to the evidence. `run.json` records artifact
identities and measured time to the report. This is an onboarding demonstration,
not the original checkpoint benchmark, a production model comparison, or approval
to release a dataset. Running `demo` authorizes only this fixed synthetic workload;
real-corpus experiments still require an explicitly confirmed plan.

For your own corpus, answer the setup questions without writing a configuration file:

```bash
pii-data-agent init --source corpus.jsonl --format jsonl --directory my-corpus --interactive
```

Setup asks for intended use, rights, column mappings, label definitions and explicit
risk thresholds. It shows the decisions and requires `CREATE` before copying data.
Enter `:q` to cancel; if those decisions are not known yet, use `prepare --source`
instead. No thresholds or labels are inferred. This does not export inspection
drafts, join token arrays or make an unlabeled corpus ready for evaluation.

For repeatable noninteractive setup, pass the same decisions as JSON:

```bash
pii-data-agent init --source corpus.jsonl --format jsonl \
  --contract decisions.json --directory my-corpus
```

`decisions.json` contains exactly `workspace_id`, `intended_use`, `rights`,
`fields` (mapping `id`, `text`, `spans` to source column names), `taxonomy`
(label-to-description mapping), and `risk` (the three numeric thresholds
`max_leakage_rate`, `max_utility_loss`, `max_quarantine_rate`, each from 0 to 1).
These are your decisions, not inferred defaults. Rights are declarations, not
verified permission. JSONL and CSV work with the base install; Parquet requires
the connector's optional dependencies.

The command creates a new private directory, copies source bytes, verifies hashes,
and writes `workspace.json`, `preparation.txt`, `initialization.json` and immutable
profile evidence. Read `preparation.txt` first. Missing annotations remain missing;
no records are repaired or removed, no split is selected, and no experiment starts.
Existing destinations and source symlinks are rejected. If initialization fails
after copying begins, the incomplete directory is retained for inspection and no
successful initialization receipt is written; retry with a new directory.
This is not automatic annotation or a declaration that arbitrary data is safe.

For an existing workspace, `pii-data-agent prepare --workspace workspace.json`
provides a readable preparation checklist and saves immutable, source-cited JSON
evidence locally. This deterministic helper explains measured missingness, malformed
records and annotation uncertainty without a model or network connection. It does
not repair data, infer labels, change risk thresholds, fit preprocessing or execute
experiments. Findings are advisory; a PASS means only that the specific measured
condition was absent, not that the dataset is safe. Model-generated preparation
suggestions and guided workspace creation are not implemented yet.

## Workspace evaluation

To prepare a real-corpus comparison without assembling intermediate artifact hashes:

```bash
pii-data-agent research --workspace my-corpus/workspace.json --interactive
```

Choose displayed detector/policy pairs, a bounded bootstrap count and the question
you want to answer. `PLAN` confirms preparation, not execution; `:q` cancels.
Only implementations both declared in your workspace and matching the installed
runtime are offered. The printed handoff still requires separate exact-plan approval.

For repeatable noninteractive runs, replace `--interactive` with
`--proposal experiments.json`. The proposal is explicit JSON, for example:

```json
{"rationale":"Compare reference masking costs","experiments":[{"detector":"regex","policy":"mask_detected_spans","bootstrap":100}]}
```

This profiles, validates/quarantines and freezes the dataset split, then displays
the exact validation experiments and a ready-to-copy confirmation command.
It does not run experiments. A failed quality gate saves a HOLD handoff without
preparing a split or plan. Validation membership outside the allowed budget saves
a HOLD handoff retaining the frozen split; an invalid proposal is an error. Neither
permits resplitting or substituting defaults. Before execution,
review the displayed detector/policy choices and bootstrap budget. The confirmation
binds the exact plan; changed source bytes invalidate it. This is a bounded local
handoff, not an autonomous research loop or release approval.

Successful `execute` output includes a `report` path. Open that private HTML page
to compare detector F1/error counts and confidence intervals alongside masking
tradeoffs, OPEN review tasks and measured execution time. The report links to the
underlying evidence and distinguishes detector performance from detector-plus-policy
results. To record an experiment-task decision locally, copy its task ID from the
report and use the execution hash printed by `execute`:

```bash
pii-data-agent review --workspace my-corpus/workspace.json --execution EXECUTION_HASH \
  --task TASK_ID --status ESCALATED --reason "Need annotation coverage evidence"
```

The command saves an immutable decision snapshot and prints an updated report.
For the next decision, add `--review-state` with the returned state hash to retain
earlier decisions. Omitting it starts a separate review snapshot, not an implicit
merge. Status can be `APPROVED`, `DISMISSED`, `ESCALATED`, or `OPEN` to reopen.
Decisions are local operator statements, not authenticated identities; approving
a task never approves dataset release or turns unknown measurements into facts.
Original evidence and previous reports remain unchanged. Reasons are stored
locally, so avoid including sensitive text unnecessarily.

After installing the development dependencies and `pip install -e .`, use:

```bash
pii-data-agent detectors
pii-data-agent policies
pii-data-agent validate --workspace path/to/workspace.json
pii-data-agent ingest --workspace path/to/workspace.json
pii-data-agent split --workspace path/to/workspace.json --dataset-release DATASET_SHA
pii-data-agent evaluate --workspace path/to/workspace.json \
  --dataset-release DATASET_SHA --split-manifest SPLIT_SHA \
  --detector regex --eval-run-id experiment_001
pii-data-agent evaluate --workspace path/to/workspace.json \
  --dataset-release DATASET_SHA --split-manifest SPLIT_SHA \
  --detector contextual --eval-run-id experiment_002
pii-data-agent simulate --workspace path/to/workspace.json \
  --evaluation EVALUATION_SHA --policy mask_detected_spans
pii-data-agent simulate --workspace path/to/workspace.json \
  --evaluation EVALUATION_SHA --policy mask_flagged_document
pii-data-agent frontier --workspace path/to/workspace.json \
  --simulation SPAN_SIMULATION_SHA --simulation DOCUMENT_SIMULATION_SHA
pii-data-agent recommend --workspace path/to/workspace.json \
  --simulation CHOSEN_SIMULATION_SHA
```

Declare the detector and policy entries returned by `detectors` and `policies` in
the workspace before ingestion.
The implementation hash is checked before execution. Evaluation uses the exact
frozen test membership; an empty test partition is an error, not permission to
resplit after observing results. Artifacts remain under the workspace's
`.pii/artifacts` directory. Detector metrics are not redaction-policy metrics and
never constitute dataset-release approval. The synthetic end-to-end contract is
exercised by `tests/test_workspace_experiments.py`.

The `regex` and `contextual` implementations are explicitly deterministic reference
baselines; the latter adds contextual lexicon rules. They are not pretrained model
checkpoints. Their comparison shares exact frozen test documents and input hashes.

Policy simulations report residual **annotated** PII characters and the fraction
of **unannotated** characters masked. Missing annotations limit privacy conclusions;
unannotated masking is not a downstream training-utility measurement. Zero-denominator
rates remain unknown. Neither a nondominated frontier point nor zero measured leakage
authorizes release. These simulations preserve local inputs and do not export a
redacted training dataset.

`recommend` assembles the measured detector/policy artifacts and execution-source
identities into a release compatibility tuple, then creates six immutable OPEN
review obligations. It does not approve, export or certify the dataset. Missing
execution identity prevents candidate creation; container identity and reviewer
authentication remain explicitly unverified. A deterministic detector is labeled
as an implementation artifact, not a trained checkpoint.

Before preprocessing, run `pii-data-agent profile --workspace workspace.json`.
It persists a content-addressed corpus profile with per-source record counts,
mapped-field missingness/type counts, annotation-container validity and known-label
inventory. It emits no raw text, identifiers or unknown label values. Empty
annotations do not establish a PII-free negative; annotation completeness remains
`NOT_VERIFIED`. This is measured input for research planning, not an implemented
autonomous planning loop or a replacement for quarantine and split validation.

`pii-data-agent plan --workspace workspace.json --profile PROFILE_HASH
--dataset-release DATASET_HASH --split-manifest SPLIT_HASH --proposal proposal.json`
validates an untrusted JSON proposal and persists an advisory experiment plan.
The proposal has exactly `rationale` and `experiments`; each experiment has
`detector`, `policy`, and `bootstrap` (20–2000). Only declared built-in implementations
are accepted, with at most eight distinct detector/policy pairs and 10,000 validation
documents. Source profile measurements are recomputed and split membership is
verified. The plan remains `AWAITING_OPERATOR_EXECUTION`; this command does not
execute model-supplied code, experiments, or approvals.

`pii-data-agent propose --workspace workspace.json --dataset-release DATASET_HASH
--split-manifest SPLIT_HASH --endpoint http://127.0.0.1:8192/v1/chat/completions
--model LOCAL_MODEL_ID` requests a plan from a locally served model. Only aggregate
missingness/annotation statistics and registry IDs are sent; raw corpus records,
source paths and intended-use prose are excluded. Proxies and redirects are disabled,
responses are size-limited, and truncated/tool-bearing/malformed proposals are rejected.
Accepted output must pass the same deterministic plan admission checks. The returned
proposal records the reported model identity (not an attested identity) and starts no
execution. This local adapter does not provide an iterative research agent or model
quality guarantee.

To explicitly execute a reviewed plan locally, use `pii-data-agent execute
--workspace workspace.json --plan PLAN_HASH --approve-plan PLAN_HASH`.
The executor revalidates the full plan before any evaluation, reuses a detector
evaluation across policy alternatives, and persists result references, a frontier,
attempt timings and failure status. Retries preserve content-addressed results but
create separate timing records; they may recompute work. Confirmation is a local
operator action, not authenticated dataset approval. Current limits bound counts,
not wall-clock runtime or whole-system memory; this is not a process sandbox.
Completed executions now also return `experiment_review_sha256`: a verified
validation comparison with stable-ID OPEN tasks for annotation/utility uncertainty
and exceeded risk thresholds. Paste that hash into the workspace reviewer panel.
Failure-stage elapsed and current-process CPU timings are recorded; RAM remains
unknown. Revalidation failures for a readable experiment plan save a FAILED receipt
with no experiment results and measured validation time. Unreadable/corrupt plan
artifacts, workspace-loading errors and mismatched confirmation still fail before
that receipt; a storage failure can also prevent publication. Legacy execution-only
elapsed time is zero when revalidation fails; `attempt_profile` includes that work.
Exploratory plans score only the frozen validation partition. Predictions,
simulations and frontiers carry an explicit partition; validation and test results
cannot be combined into one frontier. The separate `evaluate` command scores the
test partition, and only test evidence can form a release candidate. This separation
does not yet enforce one-time holdout access: operators must not tune against repeated
test evaluations. Older simulation artifacts without explicit partition bindings
must be regenerated, not silently treated as comparable.

The Streamlit **Workspace release evidence** tab reads a configured local manifest
(`PII_WORKSPACE_MANIFEST`) and a release-candidate, simulation or frontier hash
(`PII_WORKSPACE_REVIEW_ARTIFACT`, or entered in the panel). Mount the workspace
read-only into the app container and use its container-local manifest path. The
panel exposes metadata and artifact references, not raw corpus text, and does not
provide dataset-approval controls. It recomputes policy character coverage from the
bound frozen inputs and predictions; it does not rerun detectors or verify downstream utility.
Candidate views show the exact release identity, recomputed compatibility findings,
and immutable review-task snapshot. Saved verdicts or task labels cannot establish
authenticated approval or queue completeness. Source bytes are not reread by this
read-only metadata view, so source verification remains explicitly unverified there.

OpenCode narrative reviews select the persistent `prd-contract` and `rfc-contract`
profiles under `.opencode/agents/`, with explicit deny-all tool permissions and
separate prompts. The CLI uses a private server to avoid stale shared-server agent
configuration. Profiles use the OpenCode V2 permission schema, verified with local
2.4.2; see [OpenCode permissions](https://opencode.ai/docs/permissions/).
This is tool-level restriction, not OS sandboxing: inherited process environment,
provider configuration and automatic context still require separate isolation work.
Provider limits or CLI failures leave narrative review `UNAVAILABLE`; deterministic
findings remain authoritative and the advisory pipeline continues.

The persistent `hall-monitor` DeepSeek profile reviews delegation decisions,
Bonsai patches, and parent corrections against the same canonical contracts.
Invoke it at task handoff/review with explicitly selected **non-sensitive engineering
evidence**, never raw corpus content:

```bash
PYTHONPATH=.:src python -m agent.hall_monitor --packet packet.json --store artifacts/hall-monitor
```

The packet contains `task` (text), `elapsed_minutes` (measured nonnegative number),
`acceptance` (named PASS/FAIL/NOT_VERIFIED results), and `evidence` (named text excerpts).
Every objection must cite a supplied evidence key and include a resolution criterion.
Inputs, contracts, responses and review receipts are content-addressed; unavailable
or malformed reviews never become approvals. The deterministic takeover flag is
true at 30 minutes or later when fewer than half the acceptance checks pass.
Supplied acceptance claims are not independently attested by this tool. This is
an explicit orchestration command, not an automatic watcher or enforcement gate;
the parent must invoke it and act on takeover flags. Empty objections are not
approval. The tool-level isolation limitations above apply here too.

Workspace release candidates can now be submitted directly to both canonical judges:

```bash
PYTHONPATH=.:src python -m agent.workspace_contract_review --workspace workspace.json --candidate SHA256 --phase final
```

For a standalone installed package, use `python -m pii_workload.governance_plane.contract_review`
with the same arguments.

This rechecks the candidate graph and saves a checkpoint, frozen measured metadata,
canonical document snapshots and both atomic finding reports in the workspace artifact
store. `--narrative` optionally invokes the existing OpenCode judges; failures preserve
deterministic findings. Preliminary and final checkpoints remain separate. Known
binding failures become explicit contract failures; valid local bindings alone do not
pass the broader rights/container/human contracts. A single experiment does not prove
cross-detector split reuse, second-workspace adoption or the original training benchmark.
The reviewer panel accepts the resulting checkpoint hash and displays recorded
preliminary/final verdicts, atomic findings, narrative availability and canonical
snapshot/evidence references. It verifies report bindings but does not attest or
rerun historical judge execution. The `recommend` command automatically creates a
deterministic preliminary contract checkpoint and returns its hash alongside the
candidate hash. A final checkpoint remains an explicit re-review, not human
certification. The complete exploratory execution-to-human-disposition DAG is not
yet implemented. Deterministic judges and build-time snapshots of the root canonical
documents are included in the installable package; old `agent` imports remain
compatibility aliases. Standalone installs do not include the optional checkout
OpenCode/warehouse adapter, so requested narratives there remain `UNAVAILABLE`.

The default runtime is entirely local: Postgres 16, Apache Airflow, OpenTelemetry, dbt,
and Streamlit run through Docker Compose. Downloading the four real corpora is optional;
the pipeline can run with synthetic fixtures. Data and generated documents are intentionally
not committed.

> **Cloud status — UNVERIFIED:** Snowflake, BigQuery, GCP/Cloud Composer, Kubernetes, and
> Helm material describe portability targets only. No cloud deployment or cloud result is
> verified by this repository's local test evidence.

## Architecture

```mermaid
flowchart LR
    S["Structured corpora\nJSONL / Parquet / CSV"] --> I["Ingestion + deterministic batching"]
    U["Synthetic PDFs / PNGs"] --> O["OCR + page/bbox provenance"]
    I --> R[("Postgres raw")]
    O --> R
    A["Airflow\nlocalhost:8088"] --> I
    A --> O
    R --> D["dbt\nstaging → intermediate"]
    D --> Q[("Quarantine")]
    D --> M[("Validated marts")]
    M --> E["ML evaluation\nslices + 95% CIs"]
    M --> T["Quality-gated triage agent"]
    T --> G[("Governance queue + immutable action log")]
    M --> UI["Streamlit reviewer UI\nlocalhost:8501"]
    Q --> UI
    E --> UI
    G --> UI
    A -. "traces + lineage" .-> OBS["Local observability files / OTel collector"]
```

The structured mart is one row per validated `document_key`; spans remain in a separate
fact table to prevent join fan-out. Invalid structured and OCR records are split-routed to
quarantine. dbt test failure gates ML evaluation and agent execution in the Airflow DAG.

See `docs/architecture.md` for component boundaries and data flow. **UNVERIFIED cloud
portability:** the Snowflake, BigQuery, GCP, and Kubernetes mappings in `docs/` and `helm/`
are design guidance, not proof of a deployed system.

## Quickstart

Prerequisites: Docker with Compose v2 and enough local disk for the images and generated
data. Optional host-side development requires Python 3.12, a virtual environment, and
system OCR/PDF dependencies used by `pytesseract` and PyMuPDF.

```bash
cp .env.example .env
docker compose up -d --build
docker compose ps
```

Open:

- Airflow: <http://localhost:8088> (`admin` / `admin`, local development only)
- Streamlit: <http://localhost:8501>
- Postgres: `127.0.0.1:5433`, database `pii_lab`

On a fresh checkout, generate the offline fixtures before triggering the demo:

```bash
docker compose exec airflow-scheduler python -m ingestion.download_sources --offline-fixtures
```

In Airflow, unpause and trigger `pii_hygiene_pipeline`. For a fast demonstration, use:

```json
{
  "batch_id": "smoke_001",
  "limit_per_source": 2000,
  "doc_count": 60,
  "max_agent_actions": 40,
  "eval_max_docs": 4000
}
```

The fast configuration is a functional smoke run and is **not** expected to prove the
1,000,000-document acceptance criterion. Use `limit_per_source: 0` and
`doc_count: 1000` for the full run after making the source data available. Corpus downloads
can be several gigabytes and may require Hugging Face authentication or acceptance of
dataset terms. If PII-SCOPE is inaccessible, the ingestion contract uses an explicitly
identified synthetic fixture and does not present it as the real corpus.

Follow progress without changing state:

```bash
docker compose logs -f airflow-scheduler airflow-webserver
```

To stop the stack while retaining volumes:

```bash
docker compose down
```

Do not use `make reset` unless you intend to destroy local containers, warehouse volumes,
and generated staged/unstructured data.

## Host development

With the warehouse running in Docker:

```bash
python3.12 -m venv .venv
.venv/bin/pip install -r requirements-worker.txt -r requirements-dbt.txt -r requirements-app.txt
PII_DB_HOST=127.0.0.1 PII_DB_PORT=5433 scripts/run_local_pipeline.sh --quick --batch-id smoke_001
```

Host commands default to Postgres at `127.0.0.1:5433`. Container services use
`warehouse:5432`. Configuration belongs in `.env`; never commit `.env`, credentials,
downloaded corpora, generated PDFs/PNGs, or model artifacts.

## One-million-document proof

The project does not treat a configured target or raw row count as evidence. After a full
pipeline run, execute this query against the validated document-grain mart:

```bash
docker compose exec warehouse psql -U pii_admin -d pii_lab -c "
SELECT
  COUNT(*) AS mart_rows,
  COUNT(DISTINCT document_key) AS unique_document_keys,
  COUNT(*) = COUNT(DISTINCT document_key) AS one_row_per_document,
  COUNT(DISTINCT document_key) >= 1000000 AS meets_one_million
FROM marts.fct_pii_documents;"
```

Source-level evidence:

```sql
SELECT
    source_dataset,
    COUNT(*) AS mart_rows,
    COUNT(DISTINCT document_key) AS unique_document_keys,
    MAX(ingested_at) AS last_refreshed
FROM marts.fct_pii_documents
GROUP BY source_dataset
ORDER BY unique_document_keys DESC;
```

Both `one_row_per_document` and `meets_one_million` must be true. This proof covers only
validated rows that reached `marts.fct_pii_documents`; quarantined records are intentionally
excluded.

## Demo commands

Run the quick host pipeline:

```bash
make quick BATCH=smoke_001
```

Exercise quarantine routing with the three-record defect sample:

```bash
make quarantine-demo
```

Exercise the greater-than-5% circuit breaker (a failing dbt test is expected):

```bash
make flood-demo
```

Run the Streamlit app on the host:

```bash
make app
```

Verify acceptance criteria and collect warehouse-backed evidence after a completed run:

```bash
PII_DB_HOST=127.0.0.1 PII_DB_PORT=5433 .venv/bin/python -m scripts.verify_acceptance
make evidence
```

The triage agent reads validated marts only and requires the latest recorded dbt status to
be `PASS`. Its four normal decisions are allowlisted and every decision is written to
`governance.agent_action_log`. External GitHub issue creation is disabled unless both
optional sandbox variables are set.

## Evidence

The [Docker Compose scale run](docs/scale-verification.md) completed with
1,375,254 distinct validated documents, 500 OCR source files, and 39 audited
review tasks. See [local quarantine verification](docs/quarantine-verification.md)
for the separate bad-record and circuit-breaker demonstrations.
The scale run used a synthetic CSV stand-in for gated PII-SCOPE. Cloud
deployments have not been verified.

`make evidence` writes `docs/evidence.md` and records query results, generation time, Git
revision, and warehouse endpoint. Review that file before citing any metric. The executable
acceptance checklist exits nonzero when a criterion is not met.

## Tests and quality checks

```bash
.venv/bin/ruff check .
.venv/bin/python -m pytest tests -q
.venv/bin/dbt parse --project-dir dbt_pii_hygiene --profiles-dir dbt_pii_hygiene --target postgres
docker compose config --quiet
```

Database integration tests skip when no test database is available. The dbt data tests
require a populated local warehouse.

## Documentation

- `docs/architecture.md` — local components, trust boundaries, and flow
- `docs/data-dictionary.md` — table grain and important columns
- `docs/operations.md` — runbook and failure handling
- `docs/ml-evaluation.md` — split, metrics, slices, and limitations
- `docs/agent-policy.md` — quality gate, decisions, tools, and audit behavior
- `docs/contract-agents.md` — persistent PRD/RFC reviews and JTBD certification
- `docs/snowflake-port.md` — **UNVERIFIED** Snowflake portability guidance
- `docs/gcp-portability.md` — **UNVERIFIED** GCP/BigQuery portability guidance
- `CONTRIBUTING.md` — development and contribution workflow

## License

Apache License 2.0. See `LICENSE`.
