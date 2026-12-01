# Privacy Filter reference workload

This is an example consumer, not the framework's adoption unit. It preserves the
existing fine-tuning, checkpoint export, error diagnosis and detector-plus-policy
benchmark scripts. The workspace framework must support other teams' corpora and
detectors without requiring this checkpoint.

Run modules from the repository root, for example:

```bash
python -m examples.post_training_privacy_filter.finetune_privacy_filter --help
python -m examples.post_training_privacy_filter.report_privacy_benchmark --help
```

The corresponding `python -m ml.<module>` commands remain compatibility adapters.
PyTorch/Transformers and training dependencies are optional for the framework and
are required for the training/export commands. They are not currently installed
in the verified lightweight development environment. Relocation alone does not
verify training execution or reproduce benchmark scores.

The original experiment notes remain in `ml/PII_STRATEGY.md` when available locally.
The reported 98.39% document-redaction result is detector-plus-policy performance,
not standalone detector performance. Original checkpoint heads and prediction
artifacts have not been recovered, so exact reproduction remains NOT_VERIFIED.
Do not change the held-out membership, annotation/scoring policy or reference
numbers to make a replacement experiment appear equivalent.

Inventory recovered artifacts before attempting reproduction:

```bash
python -m examples.post_training_privacy_filter.benchmark_preflight --artifact-root /tmp/opencode
```

Exit 2 means required artifacts are missing. Exit 0 means files exist, **not** that
their identity or scores match the original run. Current hashes are recorded without
loading checkpoints or inspecting raw prediction contents. The compatibility tests
compare actual legacy/example report outputs using a synthetic scoring fixture;
they do not verify the published benchmark.

## Governed workspace inputs

Preview and freeze the exact training-input receipt without loading a model:

```bash
python -m examples.post_training_privacy_filter.workspace_inputs \
  --workspace WORKSPACE_JSON --dataset-release DATASET_SHA --split-manifest SPLIT_SHA
```

With the optional training dependencies installed, pass the same three arguments
to `finetune_privacy_filter` instead of `--data`, plus `--model` and an empty
`--output` directory. Workspace mode consumes all frozen train/test members,
reserves validation members, and rejects legacy sampling caps, test skips and
post-split SPY instantiation. Its checkpoint and metrics retain the input receipt.
Checkpoint comparisons in this mode require the same training-input binding.

This path has verified input-consumer tests, not a completed model-training run.
The legacy `--data` path retains its original caps and split behavior for benchmark
reproduction; workspace-mode results must not be presented as that original benchmark.
