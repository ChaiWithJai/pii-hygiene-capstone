"""Parse versioned judge inventories embedded in the canonical contracts."""

import json
import re
from pathlib import Path

from pii_workload.governance_plane.contract_types import Requirement


def parse_inventory(document: str, kind: str):
    blocks = re.findall(r"```contract-inventory\n(.*?)\n```", document, re.DOTALL)
    if len(blocks) != 1:
        raise ValueError("canonical contract must contain exactly one inventory")
    payload = json.loads(blocks[0])
    if set(payload) != {"schema_version", "contract", "version", "requirements"} or payload["schema_version"] != 1 or type(payload["schema_version"]) is not int:
        raise ValueError("invalid inventory schema")
    if payload["contract"] != kind or not isinstance(payload["version"], str) or not payload["version"]:
        raise ValueError("invalid inventory contract or version")
    if not isinstance(payload["requirements"], list) or not payload["requirements"]:
        raise ValueError("nonempty requirements inventory required")
    requirements, seen = [], set()
    for item in payload["requirements"]:
        if not isinstance(item, dict) or set(item) != {"requirement_id", "title", "severity", "source_reference"}:
            raise ValueError("invalid requirement fields")
        if any(not isinstance(value, str) or not value.strip() for value in item.values()):
            raise ValueError("requirement fields must be nonempty strings")
        key = item["requirement_id"]
        if not key.startswith(kind.upper() + "-") or key in seen:
            raise ValueError("invalid or duplicate requirement ID")
        if item["severity"] not in {"CRITICAL", "HIGH", "MEDIUM", "LOW"}:
            raise ValueError("invalid requirement severity")
        seen.add(key)
        requirements.append(Requirement(**item))
    return payload["version"], tuple(requirements)


def canonical_path(kind: str):
    if kind not in {"prd", "rfc"}:
        raise ValueError("unknown contract")
    bundled = Path(__file__).with_name("contracts") / f"{kind}.md"
    if bundled.is_file():
        return bundled
    source = Path(__file__).resolve().parents[3] / f"{kind}.md"
    if not source.is_file():
        raise FileNotFoundError("canonical contract is missing from installation")
    return source


def load_inventory(kind: str):
    return parse_inventory(canonical_path(kind).read_text(), kind)
