import json

import pytest

from agent.requirement_inventory import load_inventory, parse_inventory


def document(**changes):
    payload = {"schema_version": 1, "contract": "prd", "version": "v1", "requirements": [
        {"requirement_id": "PRD-X", "title": "Measured obligation", "severity": "HIGH",
         "source_reference": "prd.md#obligation"}
    ], **changes}
    return "```contract-inventory\n" + json.dumps(payload) + "\n```"


def test_canonical_inventories_are_parsed():
    for kind in ("prd", "rfc"):
        version, requirements = load_inventory(kind)
        assert version == "workspace-2026-12-01.1"
        assert requirements
        assert all(r.requirement_id.startswith(kind.upper() + "-") for r in requirements)


@pytest.mark.parametrize("changes", [{"schema_version": True}, {"contract": "rfc"},
                                    {"version": ""}, {"requirements": []}])
def test_invalid_inventory_rejected(changes):
    with pytest.raises(ValueError):
        parse_inventory(document(**changes), "prd")


def test_duplicate_inventory_or_requirement_rejected():
    with pytest.raises(ValueError):
        parse_inventory(document() + document(), "prd")
    item = {"requirement_id": "PRD-X", "title": "Title", "severity": "HIGH", "source_reference": "prd.md"}
    with pytest.raises(ValueError, match="duplicate"):
        parse_inventory(document(requirements=[item, item]), "prd")


def test_rfc_inventory_order_does_not_change_checker_binding(monkeypatch):
    from agent import rfc_architecture_agent as rfc
    original = {f.requirement_id: f.result for f in rfc.evaluate_rfc({})}
    monkeypatch.setattr(rfc, "RFC_REQUIREMENTS", tuple(reversed(rfc.RFC_REQUIREMENTS)))
    assert {f.requirement_id: f.result for f in rfc.evaluate_rfc({})} == original
