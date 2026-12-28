# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""Findings of the review before D3, each as a test which fails until it is fixed.

`unittest discover` does not pick this file up. Run it with: py -3 -m unittest tests.review_peers
A fixed finding's test belongs in tests/test_peers.py.
"""
import unittest

from tests.test_peers import judged, series


class FalseFail(unittest.TestCase):
    def test_17_a_value_only_the_owner_gets_that_is_equal_again_at_the_end(self):
        # Accepted limit (accepted after the review): this test is meant to stay failing.
        # The server went 30, 20, 30. The last values are equal, so the Bridge explains nothing, and @c2 is
        # blamed for not showing a change it was never meant to receive.
        path = "pawn(@c1):Ammo"
        check = dict(id="a", path="@c2/" + path, changes=True, within_ms=2000)
        self.assertNotEqual(judged(check, series("@s/" + path, (0, 30), (400, 20), (1500, 30), reference=True),
                                   series("@c2/" + path, (0, 30), id="a"))[0], "FAIL")


if __name__ == "__main__":
    unittest.main()
