"""Compatibility alias for the installable PRD judge."""
import sys

from pii_workload.governance_plane import prd_product_agent

sys.modules[__name__] = prd_product_agent
