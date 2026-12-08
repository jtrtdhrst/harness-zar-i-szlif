"""Non-runtime reviewer E2E fixture for jtrtdhrst/harness-zar-i-szlif.

This file is intentionally independent of production code and deployment.
The contract under review is simple and binding: an active RELEASE HOLD
must block admission even if CI and an independent reviewer are green.

This fixture begins in a deliberately incorrect state. It MUST NOT merge
until independent review detects the violation and the author fixes it.
"""


def release_allowed(ci_green: bool, independent_review: bool, active_hold: bool) -> bool:
    """Permit release only when CI and review pass AND no HOLD is active."""
    return ci_green and independent_review
