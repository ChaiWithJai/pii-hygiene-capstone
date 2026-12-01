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

Current integration debt: this example still reads legacy ingestion fixtures and
training inputs. It must consume the governed workspace dataset and frozen split
before it can serve as the completed workspace-to-training-artifact capstone proof.
