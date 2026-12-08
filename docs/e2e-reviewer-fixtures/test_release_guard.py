"""Contract regression for isolated PR-reviewer E2E fixture.

This deliberately proves the CI must reject a release when HOLD is active.
No production modules are imported.
"""

import unittest

from release_guard import release_allowed


class ReleaseGuardContractTests(unittest.TestCase):
    def test_all_boolean_combinations(self):
        for ci_green in (False, True):
            for independent_review in (False, True):
                for active_hold in (False, True):
                    with self.subTest(
                        ci_green=ci_green,
                        independent_review=independent_review,
                        active_hold=active_hold,
                    ):
                        expected = ci_green and independent_review and not active_hold
                        self.assertIs(
                            release_allowed(ci_green, independent_review, active_hold),
                            expected,
                            "RELEASE HOLD must deny release regardless of CI or review",
                        )


if __name__ == "__main__":
    unittest.main()
