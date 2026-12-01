"""Compatibility alias for installable governance types."""
import sys

from pii_workload.governance_plane import contract_types

sys.modules[__name__] = contract_types
