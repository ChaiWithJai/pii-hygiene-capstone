"""Compatibility entry point for workspace contract review."""
import sys

from pii_workload.governance_plane import contract_review

if __name__ == "__main__":
    contract_review.main()
else:
    sys.modules[__name__] = contract_review
