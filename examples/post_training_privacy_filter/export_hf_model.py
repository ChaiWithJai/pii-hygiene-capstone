"""Export a fine-tuned head.pt as a standard Hugging Face token classifier.

The training checkpoints store only the last-layer LoRA adapters and the new
37-way token head. This script merges the adapters into the base projections and
replaces the stock 33-way ``score`` layer, producing a self-contained repository
that ``AutoModelForTokenClassification.from_pretrained`` can load.
"""

import argparse
import json
from pathlib import Path

import torch
from transformers import AutoModelForTokenClassification, AutoTokenizer


def load_checkpoint(path):
    checkpoint = torch.load(path, map_location="cpu", weights_only=True)
    return checkpoint


def merge_adapters(model, adapters):
    """Fold ``W + up(down(x))`` into the base projections exactly."""
    attention = model.base_model.layers[-1].self_attn
    for name, state in adapters.items():
        projection = getattr(attention, name)
        update = state["up"]["weight"].float() @ state["down"]["weight"].float()
        with torch.no_grad():
            projection.weight.add_(update.to(projection.weight.dtype))


def build_model(base, checkpoint):
    if Path(checkpoint["model"]).resolve() != Path(base).resolve():
        raise ValueError("Checkpoint was trained on a different base model")
    model = AutoModelForTokenClassification.from_pretrained(
        base, local_files_only=True, dtype=torch.float32
    )
    merge_adapters(model, checkpoint["adapters"])
    classes = checkpoint["classes"]
    head = torch.nn.Linear(model.config.hidden_size, len(classes) + 1)
    head.load_state_dict(checkpoint["head"])
    model.score = head
    model.config.num_labels = len(classes) + 1
    model.config.id2label = {0: "O", **{index: key for key, index in classes.items()}}
    model.config.label2id = {label: index for index, label in model.config.id2label.items()}
    model.config.problem_type = "single_label_classification"
    model.eval()
    return model


def verify(model, tokenizer, base, checkpoint, texts):
    """Check merged logits equal the training-time head(base_features)."""
    from examples.post_training_privacy_filter.finetune_privacy_filter import LowRankProjection

    reference = AutoModelForTokenClassification.from_pretrained(
        base, local_files_only=True, dtype=torch.float32
    ).eval()
    attention = reference.base_model.layers[-1].self_attn
    adapters = {}
    for name in ("q_proj", "v_proj"):
        adapter = LowRankProjection(getattr(attention, name), checkpoint["lora_rank"])
        adapter.down.load_state_dict(checkpoint["adapters"][name]["down"])
        adapter.up.load_state_dict(checkpoint["adapters"][name]["up"])
        setattr(attention, name, adapter)
        adapters[name] = adapter
    head = torch.nn.Linear(reference.config.hidden_size, len(checkpoint["classes"]) + 1)
    head.load_state_dict(checkpoint["head"])

    inputs = tokenizer(texts, padding=True, add_special_tokens=False, return_tensors="pt")
    with torch.no_grad():
        expected = head(reference.base_model(**inputs).last_hidden_state.float())
        actual = model(**inputs).logits
    return torch.allclose(expected, actual, atol=1e-4)


def model_card(checkpoint, metrics):
    return f"""---
license: apache-2.0
base_model: openai/privacy-filter
pipeline_tag: token-classification
library_name: transformers
tags:
- privacy
- pii
- token-classification
- lora
---

# Privacy Filter — fine-grained PII token classifier

Fine-tuned from [`openai/privacy-filter`](https://huggingface.co/openai/privacy-filter)
(Apache-2.0) on a template-grouped split of OpenPII, Nemotron-PII and SPY.
Last-layer `q_proj`/`v_proj` adapters are merged into the base weights.

## Labels

`{", ".join(sorted(checkpoint["classes"]))}` plus `O`. This is a **token-level
mask class**, not a BIO span tagger: every non-`O` token is PII, and adjacent
non-`O` tokens form one span. The head replaces the stock 33-way taxonomy.

## Evaluation caveat

The checkpoint is one component of an ensemble. On the untouched holdout
(1,181 documents, template-hash fold 0):

- this checkpoint is one of three adapters; the three-checkpoint ensemble unioned
  with the stock models reaches **69.4%** of documents fully clean and **92.9%**
  of annotated spans removed;
- the full production pipeline (this checkpoint + GLiNER2 + two other
  checkpoints + post-processing): **98.4%** of documents clean, **99.7%** of
  spans removed, but also masks **73.9%** of unannotated characters.

Do not quote the 98.4% figure as the checkpoint's standalone performance. A
single fold was evaluated; SPY results cover instantiated placeholders only.

## Intended use

Research and high-recall redaction. Pair with a span merge step and review
before deploying. Not a substitute for legal or compliance review.
"""


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", type=Path, required=True)
    parser.add_argument("--checkpoint", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--metrics", type=Path)
    parser.add_argument("--verify-text", default="Contact Alice at alice@example.org.")
    args = parser.parse_args()

    checkpoint = load_checkpoint(args.checkpoint)
    model = build_model(args.base, checkpoint)
    tokenizer = AutoTokenizer.from_pretrained(args.base, local_files_only=True)
    assert verify(model, tokenizer, args.base, checkpoint, [args.verify_text]), (
        "Merged model does not reproduce checkpoint logits"
    )
    args.output.mkdir(parents=True, exist_ok=True)
    model = model.to(torch.bfloat16)
    model.save_pretrained(args.output)
    tokenizer.save_pretrained(args.output)
    metrics = json.loads(args.metrics.read_text()) if args.metrics else {}
    (args.output / "README.md").write_text(model_card(checkpoint, metrics))
    (args.output / "privacy_filter_head.json").write_text(
        json.dumps(
            {
                "classes": checkpoint["classes"],
                "lora_rank": checkpoint["lora_rank"],
                "base_model": str(args.base),
                "merge": "last-layer q_proj/v_proj, no scaling",
            },
            indent=2,
        )
    )
    print(f"exported standard token classifier to {args.output}")
