from types import SimpleNamespace

import pytest

from pii_workload.runtime.evaluation_evidence import publish_receipt, read_receipts, split_manifest


def document(key="one", batch="batch"):
    return SimpleNamespace(document_key=key, batch_id=batch, source_dataset="fixture",
                           modality="text", raw_text="private content", language="en",
                           domain="test", spans=[])


def manifest(doc):
    return split_manifest([doc], {"test": [doc]}, ["group"], batch_id="batch", eval_run_id="eval")


def test_manifest_has_exact_membership_without_plaintext():
    doc = document()
    result = manifest(doc)
    assert result["members"][0]["split"] == "test"
    assert "private content" not in str(result)
    before = result["members"][0]["input_sha256"]
    doc.raw_text = "changed"
    assert manifest(doc)["members"][0]["input_sha256"] != before
    assert result["split_before_preprocessing"] == "NOT_VERIFIED"


def test_manifest_rejects_missing_duplicate_and_cross_batch_members():
    doc = document()
    for splits in ({}, {"test": [doc, doc]}):
        with pytest.raises(ValueError):
            split_manifest([doc], splits, ["group"], batch_id="batch", eval_run_id="eval")
    with pytest.raises(ValueError, match="scope"):
        manifest(document(batch="other"))


def test_manifest_rejects_group_leakage():
    first, second = document(), document("two")
    with pytest.raises(ValueError, match="crosses"):
        split_manifest([first, second], {"train": [first], "test": [second]}, ["g", "g"],
                       batch_id="batch", eval_run_id="eval")


def test_receipt_is_immutable_idempotent_and_rejects_path_escape(tmp_path):
    payload = manifest(document())
    digest, path = publish_receipt(tmp_path, payload, "split_manifest")
    assert publish_receipt(tmp_path, payload, "split_manifest") == (digest, path)
    with pytest.raises(ValueError, match="conflict"):
        publish_receipt(tmp_path, {**payload, "seed": 1}, "split_manifest")
    with pytest.raises(ValueError, match="identifier"):
        publish_receipt(tmp_path, {**payload, "batch_id": "../escape"}, "split_manifest")


def test_completion_requires_linked_content_addressed_receipts(tmp_path):
    assert read_receipts(tmp_path, "batch", "eval") is None
    digest, _ = publish_receipt(tmp_path, manifest(document()), "split_manifest")
    assert read_receipts(tmp_path, "batch", "eval") is None
    publish_receipt(tmp_path, {"kind": "evaluation_completion", "batch_id": "batch",
                              "eval_run_id": "eval", "split_manifest_sha256": digest}, "completion")
    assert read_receipts(tmp_path, "batch", "eval")["split_manifest"]["sha256"] == digest


def test_completion_rejects_wrong_manifest_link(tmp_path):
    publish_receipt(tmp_path, manifest(document()), "split_manifest")
    publish_receipt(tmp_path, {"kind": "evaluation_completion", "batch_id": "batch",
                              "eval_run_id": "eval", "split_manifest_sha256": "0" * 64}, "completion")
    with pytest.raises(ValueError, match="linkage"):
        read_receipts(tmp_path, "batch", "eval")
