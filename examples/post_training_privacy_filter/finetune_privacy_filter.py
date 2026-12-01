"""Benchmark detectors and fine-tune OpenAI Privacy Filter for PII redaction."""

import argparse
import hashlib
import json
import random
from collections import Counter
from pathlib import Path

import numpy as np
import pyarrow.parquet as pq
import torch
from transformers import AutoModelForTokenClassification, AutoTokenizer

from examples.post_training_privacy_filter.privacy_scoring import (
    GLINER_LABELS,
    LOOKUP,
    MATRIX_LABELS,
    score_by_source,
)
from ingestion import make_span, span_validation_error
from ingestion.fixtures import render_template
from pii_workload.data_plane.evaluation import detect_regex


def eligible(record):
    text = record["raw_text"]
    spans = record["spans_json"] or []
    if not text or any(span_validation_error(span, text) for span in spans):
        return None
    return text, spans


def instantiate_spy(text, spans, document_key):
    """Replace released SPY placeholders with synthetic values and new offsets."""
    generators = {"NAME": "PERSON", "PHONE_NUM": "PHONE", "ID_NUM": "ACCOUNT_NUMBER"}
    rng = random.Random(document_key)
    cursor = length = 0
    parts, reference = [], []
    for span in sorted(spans, key=lambda entry: entry["start"]):
        start, end, label = span["start"], span["end"], span["label"]
        original = text[start:end]
        if start < cursor or original.strip() != f"<{label}>":
            raise ValueError("Expected non-overlapping SPY placeholder annotations")
        literal = text[cursor:start] + original[:len(original) - len(original.lstrip())]
        suffix = original[len(original.rstrip()):]
        value, generated = render_template("{" + generators.get(label, label) + "}", rng)
        if len(generated) != 1:
            raise ValueError(f"No synthetic generator for SPY label {label}")
        length += len(literal)
        reference.append(make_span(length, length + len(value), value, label))
        parts.extend((literal, value, suffix))
        length += len(value) + len(suffix)
        cursor = end
    parts.append(text[cursor:])
    return "".join(parts), reference


def load_data(path, train_size, test_size, instantiate_placeholders=False, test_size_skip=0):
    """Cap records by source and split by the stored template hash."""
    samples = {"train": {}, "test": {}}
    counts = {"train": Counter(), "test": Counter()}
    skipped_test = Counter()
    columns = ["source_dataset", "record_id", "document_key", "raw_text", "spans_json", "template_hash"]
    for batch in pq.ParquetFile(path).iter_batches(columns=columns, batch_size=512):
        for row in batch.to_pylist():
            source = row["source_dataset"]
            spy = source == "mks-logic/SPY"
            if spy and row["record_id"].startswith(("spy_medical:", "spy_legal:")):
                domain = row["record_id"].split(":", 1)[0].removeprefix("spy_")
                if instantiate_placeholders:
                    source = f"{source}/instantiated"
                source = f"{source}/{domain}"
            fixture = source.startswith("synthetic-fixture/")
            if counts["test"][source] >= test_size and (
                fixture or counts["train"][source] >= train_size
            ):
                continue
            data = eligible(row)
            if data is None or not row["template_hash"]:
                continue
            group = row["template_hash"]
            fold = int(hashlib.sha256(group.encode()).hexdigest()[:8], 16) % 5
            split, limit = ("test", test_size) if fixture or fold == 0 else ("train", train_size)
            if split == "test" and skipped_test[source] < test_size_skip:
                skipped_test[source] += 1
                continue
            if counts[split][source] < limit:
                if spy and instantiate_placeholders:
                    data = instantiate_spy(*data, row["document_key"])
                samples[split][row["document_key"]] = (source, *data)
                counts[split][source] += 1
    return samples, counts


def token_targets(offsets, spans, classes):
    targets = [0 if end > start else -100 for start, end in offsets]
    assigned = set()
    for span in sorted(spans, key=lambda s: s["end"] - s["start"], reverse=True):
        positions = [
            i for i, (start, end) in enumerate(offsets)
            if end > start and start < span["end"] and end > span["start"]
        ]
        source_label = str(span["label"]).upper()
        key = LOOKUP.get(source_label, f"raw:{source_label}")
        if key not in classes:
            key = "other_annotated"
        if any(i in assigned for i in positions):
            continue
        for i in positions:
            targets[i] = classes[key]
        assigned.update(positions)
    return targets


def gliner_predictions(path, texts, device):
    from gliner2 import GLiNER2

    model = GLiNER2.from_pretrained(str(path)).to(device).eval()
    predictions = model.batch_extract_entities_long(
        texts,
        GLINER_LABELS,
        batch_size=16,
        threshold=0.5,
        include_spans=True,
    )
    return [
        [
            (entity["start"], entity["end"])
            for values in result["entities"].values()
            for entity in values
        ]
        for result in predictions
    ]


def decode_bioes(logits, offsets, labels):
    tags = [label.partition("-")[::2] for label in labels]
    transitions = np.full((len(tags), len(tags)), -np.inf)
    for i, (previous, previous_type) in enumerate(tags):
        for j, (current, current_type) in enumerate(tags):
            if previous in ("B", "I"):
                allowed = current in ("I", "E") and previous_type == current_type
            else:
                allowed = current in ("O", "B", "S")
            if allowed:
                transitions[i, j] = 0
    scores = logits[0] + [0 if tag in ("O", "B", "S") else -np.inf for tag, _ in tags]
    backtrack = []
    for token in logits[1:]:
        choices = scores[:, None] + transitions
        backtrack.append(choices.argmax(axis=0))
        scores = choices.max(axis=0) + token
    index = (scores + [0 if tag in ("O", "E", "S") else -np.inf for tag, _ in tags]).argmax()
    path = [index]
    for choices in reversed(backtrack):
        index = choices[index]
        path.append(index)
    spans = []
    for index, (start, end) in zip(reversed(path), offsets, strict=True):
        tag, _ = tags[index]
        if tag == "B":
            begin = start
        elif tag == "E" and end > begin:
            spans.append((begin, end))
        elif tag == "S" and end > start:
            spans.append((start, end))
    return spans


class LowRankProjection(torch.nn.Module):
    """Train a rank-limited residual on top of an unchanged projection."""

    def __init__(self, projection, rank):
        super().__init__()
        self.projection = projection
        device = projection.weight.device
        self.down = torch.nn.Linear(projection.in_features, rank, bias=False, device=device)
        self.up = torch.nn.Linear(rank, projection.out_features, bias=False, device=device)
        torch.nn.init.zeros_(self.up.weight)

    def forward(self, values):
        update = self.up(self.down(values.float()))
        return self.projection(values) + update.to(values.dtype)


def add_adapters(model, rank):
    attention = model.base_model.layers[-1].self_attn
    adapters = {}
    for name in ("q_proj", "v_proj"):
        adapter = LowRankProjection(getattr(attention, name), rank)
        setattr(attention, name, adapter)
        adapters[name] = adapter
    return adapters


def run(args):
    training_contract = None
    if args.workspace:
        from examples.post_training_privacy_filter.workspace_inputs import load_workspace_inputs
        if args.output.exists() and any(args.output.iterdir()):
            raise ValueError("workspace training requires an empty output directory; prior artifacts are immutable")
        if args.data or not args.dataset_release or not args.split_manifest:
            raise ValueError("workspace mode requires dataset-release and split-manifest, without --data")
        if args.instantiate_spy or args.skip_test_per_source or args.train_per_source is not None or args.test_per_source is not None:
            raise ValueError("workspace mode forbids resampling or placeholder changes after split freezing")
        samples, counts, training_contract = load_workspace_inputs(
            args.workspace, args.dataset_release, args.split_manifest
        )
    else:
        if not args.data or args.dataset_release or args.split_manifest:
            raise ValueError("legacy mode requires --data; workspace references require --workspace")
        samples, counts = load_data(
            args.data, args.train_per_source if args.train_per_source is not None else 256,
            args.test_per_source if args.test_per_source is not None else 96,
            args.instantiate_spy, args.skip_test_per_source
        )
    torch.manual_seed(42)
    device = "cuda" if torch.cuda.is_available() else "cpu"
    model = AutoModelForTokenClassification.from_pretrained(
        args.model, local_files_only=True, dtype=torch.bfloat16
    ).to(device).eval()
    model.requires_grad_(False)
    tokenizer = AutoTokenizer.from_pretrained(args.model, local_files_only=True)
    extra_labels = Counter(
        str(span["label"]).upper()
        for _, _, spans in samples["train"].values()
        for span in spans
        if str(span["label"]).upper() not in LOOKUP
    )
    labels_to_train = [*sorted(MATRIX_LABELS), "other_annotated"]
    if args.raw_label_min_support:
        labels_to_train.extend(
            f"raw:{label}" for label, support in sorted(extra_labels.items())
            if support >= args.raw_label_min_support
        )
    classes = {key: index for index, key in enumerate(labels_to_train, 1)}
    head = torch.nn.Linear(model.config.hidden_size, len(classes) + 1).to(device)

    def batches(split, order, train_encoder=False):
        rows = list(samples[split].values())
        for start in range(0, len(order), args.batch_size):
            chunk = [rows[i] for i in order[start:start + args.batch_size]]
            texts = [text for _, text, _ in chunk]
            spans = [spans for _, _, spans in chunk]
            inputs = tokenizer(texts, padding=True, add_special_tokens=False, return_tensors="pt",
                               return_offsets_mapping=True)
            offsets = inputs.pop("offset_mapping").tolist()
            with torch.set_grad_enabled(train_encoder):
                features = model.base_model(**inputs.to(device)).last_hidden_state.float()
            yield texts, spans, offsets, features

    labels = [model.config.id2label[i] for i in range(model.config.num_labels)]

    def evaluate(fine_tuned):
        predictions = []
        for _, _, offsets, features in batches("test", list(range(len(samples["test"])))):
            with torch.no_grad():
                logits = (head(features) if fine_tuned else model.score(features.to(model.dtype)))
            for positions, values in zip(offsets, logits.float().cpu(), strict=True):
                length = max((i + 1 for i, (s, e) in enumerate(positions) if e > s), default=0)
                if fine_tuned:
                    predicted = [(s, e) for (s, e), tag in zip(positions, values.argmax(-1).tolist(), strict=True)
                                 if tag and e > s]
                else:
                    predicted = decode_bioes(values[:length].numpy(), positions[:length], labels) if length else []
                predictions.append(predicted)
        return predictions

    test_rows = list(samples["test"].values())
    texts = [text for _, text, _ in test_rows]
    baseline_predictions = evaluate(False)
    benchmarks = {
        "privacy_filter": score_by_source(test_rows, baseline_predictions),
        "regex": score_by_source(test_rows, [
            [(span.start, span.end) for span in detect_regex(text)] for text in texts
        ]),
    }
    if args.gliner:
        gliner_spans = gliner_predictions(args.gliner, texts, device)
        benchmarks["gliner2"] = score_by_source(test_rows, gliner_spans)
        stock_union = [first + second for first, second in zip(baseline_predictions, gliner_spans, strict=True)]
        benchmarks["stock_model_union"] = score_by_source(test_rows, stock_union)
    args.output.mkdir(parents=True, exist_ok=True)
    (args.output / "baselines.json").write_text(json.dumps(benchmarks, indent=2))
    if args.compare_checkpoints:
        combined = [
            first + second for first, second in zip(baseline_predictions, gliner_spans, strict=True)
        ] if args.gliner else baseline_predictions
        for path in args.compare_checkpoints:
            checkpoint = torch.load(path, map_location=device, weights_only=True)
            if training_contract and (checkpoint.get("training_contract") or {}).get("training_inputs_sha256") != training_contract["training_inputs_sha256"]:
                raise ValueError(f"Checkpoint {path} is not bound to these governed training inputs")
            if Path(checkpoint["model"]).resolve() != args.model.resolve():
                raise ValueError(f"Checkpoint {path} uses a different base model")
            projections = model.base_model.layers[-1].self_attn
            adapters = add_adapters(model, checkpoint["lora_rank"]) if checkpoint["lora_rank"] else {}
            for name, adapter in adapters.items():
                adapter.down.load_state_dict(checkpoint["adapters"][name]["down"])
                adapter.up.load_state_dict(checkpoint["adapters"][name]["up"])
            head = torch.nn.Linear(
                model.config.hidden_size, len(checkpoint["classes"]) + 1, device=device
            )
            head.load_state_dict(checkpoint["head"])
            combined = [first + second for first, second in zip(combined, evaluate(True), strict=True)]
            for name, adapter in adapters.items():
                setattr(projections, name, adapter.projection)
        benchmarks["stock_plus_checkpoint_union"] = score_by_source(test_rows, combined)
        stages = [("privacy_filter", baseline_predictions)]
        if args.gliner:
            stages.append(("gliner2", gliner_spans))
        stages.append(("ensemble", combined))
        with (args.output / "predictions.jsonl").open("w", encoding="utf-8") as cache:
            for name, predictions in stages:
                for (source, text, spans), predicted in zip(test_rows, predictions, strict=True):
                    cache.write(json.dumps({
                        "model": name,
                        "source": source,
                        "text": text,
                        "predicted": predicted,
                        "reference": [
                            [span["start"], span["end"], str(span["label"])]
                            for span in spans
                        ],
                    }) + "\n")
        for stage, predictions in (("stock", stock_union), ("checkpoints", combined)):
            flagged = [
                [
                    (span["start"], span["end"])
                    for span in spans
                    if any(predicted[0] < span["end"] and predicted[1] > span["start"] for predicted in document)
                ]
                for (_, _, spans), document in zip(test_rows, predictions, strict=True)
            ]
            truth = [
                [(span["start"], span["end"]) for span in spans] for _, _, spans in test_rows
            ]
            benchmarks.setdefault("oracle", {})[stage] = score_by_source(test_rows, truth)
            benchmarks.setdefault("oracle_correct_boundaries", {})[stage] = score_by_source(test_rows, flagged)
            # Treat the stage as a recall gate: valid spans it flags are inputs
            # to a boundary-normalizing second pass.
            accepted = [
                [
                    (span["start"], span["end"])
                    for span in spans
                    if any(predicted[0] < span["end"] and predicted[1] > span["start"] for predicted in document)
                ]
                for document, (_, _, spans) in zip(predictions, test_rows, strict=True)
            ]
            benchmarks.setdefault("cascade", {})[stage] = score_by_source(test_rows, accepted)
        (args.output / "metrics.json").write_text(
            json.dumps({"training_contract": training_contract, "sample_counts": counts, "benchmarks": benchmarks}, indent=2)
        )
        return
    train_support = Counter(
        LOOKUP.get(str(span["label"]).upper(), "unmapped")
        for _, _, spans in samples["train"].values()
        for span in spans
    )
    losses = []
    adapters = add_adapters(model, args.lora_rank) if args.lora_rank else {}
    optimizer = torch.optim.AdamW(
        [
            {"params": head.parameters(), "lr": 0.001},
            {
                "params": (
                    p for adapter in adapters.values() for p in adapter.parameters() if p.requires_grad
                ),
                "lr": 0.0003,
            },
        ]
    )
    weights = torch.ones(len(classes) + 1, device=device)
    weights[0] = args.background_weight
    for epoch in range(args.epochs):
        order = torch.randperm(len(samples["train"])).tolist()
        for _, spans, offsets, features in batches("train", order, train_encoder=bool(adapters)):
            targets = torch.tensor([token_targets(o, s, classes) for o, s in zip(offsets, spans, strict=True)], device=device)
            logits = head(features)
            loss = torch.nn.functional.cross_entropy(
                logits.flatten(0, 1), targets.flatten(), ignore_index=-100, weight=weights
            )
            optimizer.zero_grad()
            loss.backward()
            optimizer.step()
            losses.append(loss.item())
        print(f"epoch {epoch + 1}: mean loss {sum(losses) / len(losses):.4f}", flush=True)
    tuned = evaluate(True)
    benchmarks["tuned"] = score_by_source(test_rows, tuned)
    benchmarks["stock_plus_tuned"] = score_by_source(test_rows, [
        first + second for first, second in zip(baseline_predictions, tuned, strict=True)
    ])
    if args.gliner:
        benchmarks["both_stock_plus_tuned"] = score_by_source(test_rows, [
            first + second for first, second in zip(stock_union, tuned, strict=True)
        ])
    torch.save(
        {
            "training_contract": training_contract,
            "classes": classes,
            "head": head.state_dict(),
            "model": str(args.model),
            "lora_rank": args.lora_rank,
            "adapters": {
                name: {"down": adapter.down.state_dict(), "up": adapter.up.state_dict()}
                for name, adapter in adapters.items()
            },
        },
        args.output / "head.pt",
    )
    (args.output / "metrics.json").write_text(
        json.dumps({
            "training_contract": training_contract,
            "sample_counts": counts, "train_support": train_support,
            "benchmarks": benchmarks, "loss": losses,
        }, indent=2)
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", type=Path, required=True)
    parser.add_argument("--gliner", type=Path)
    parser.add_argument("--data", type=Path)
    parser.add_argument("--workspace", type=Path)
    parser.add_argument("--dataset-release")
    parser.add_argument("--split-manifest")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--train-per-source", type=int)
    parser.add_argument("--test-per-source", type=int)
    parser.add_argument("--skip-test-per-source", type=int, default=0)
    parser.add_argument("--batch-size", type=int, default=4)
    parser.add_argument("--epochs", type=int, default=2)
    parser.add_argument("--background-weight", type=float, default=0.4)
    parser.add_argument("--lora-rank", type=int, default=0)
    parser.add_argument("--instantiate-spy", action="store_true")
    parser.add_argument("--raw-label-min-support", type=int, default=0)
    parser.add_argument("--compare-checkpoints", type=Path, nargs="+")
    run(parser.parse_args())
