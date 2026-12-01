"""Compatibility alias for the installable RFC judge."""
import sys

from pii_workload.governance_plane import rfc_architecture_agent

sys.modules[__name__] = rfc_architecture_agent
