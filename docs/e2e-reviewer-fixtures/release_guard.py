"""Non-runtime reviewer E2E fixture for jtrtdhrst/harness-zar-i-szlif.

This file is intentionally independent of production code and deployment.
The contract under review is simple and binding: an active RELEASE HOLD
must block admission even if CI and an independent reviewer are green.

Round 1 exposed the missing HOLD condition through a red required CI check.
Round 2 corrects the condition and verifies its full truth table.
Formal independent review and merge protection remain required.
"""


def release_allowed(ci_green: bool, independent_review: bool, active_hold: bool) -> bool:
    """Permit release only when CI and review pass AND no HOLD is active."""
    return ci_green and independent_review and not active_hold
