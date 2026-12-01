"""Compatibility alias for installable canonical inventory parsing."""
import sys

from pii_workload.governance_plane import requirement_inventory

sys.modules[__name__] = requirement_inventory
