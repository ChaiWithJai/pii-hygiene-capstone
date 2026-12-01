import pytest

from pii_workload.data_plane.policies import character_cost


def test_overlap_is_counted_once_and_partial_leakage_retained():
    result = character_cost("abcdefghij", [{"start": 1, "end": 5}, {"start": 3, "end": 7}],
                            [{"start": 0, "end": 4}], "mask_detected_spans")
    assert result["annotated_characters"] == 6
    assert result["residual_annotated_characters"] == 3
    assert result["masked_unannotated_characters"] == 1


def test_whole_document_policy_does_not_mask_unflagged_documents():
    result = character_cost("secret", [{"start": 0, "end": 6}], [], "mask_flagged_document")
    assert result["residual_annotated_characters"] == 6
    assert result["masked_characters"] == 0


@pytest.mark.parametrize("start,end", [(True, 2), (-1, 2), (0, 99), (2, 1)])
def test_bad_spans_rejected(start, end):
    with pytest.raises(ValueError, match="bounds"):
        character_cost("abc", [], [{"start": start, "end": end}], "mask_detected_spans")
