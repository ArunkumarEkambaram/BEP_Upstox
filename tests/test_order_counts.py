"""Dashboard "Orders today": the line under the count, by status (user, 9 Dec)."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import engine as engine_mod  # noqa: E402


class OrderCountsTest(unittest.TestCase):
    def make(self, statuses):
        e = engine_mod.Engine.__new__(engine_mod.Engine)
        e.order_log = [{"status": s} for s in statuses]
        return e

    def test_9_dec(self):                                   # the user's 7 Live orders on 9 Dec
        e = self.make(["SENT", "CANCELLED", "SENT", "FAILED", "SENT", "CANCELLED", "SENT"])
        self.assertEqual(e.order_counts_text(), "4 sent · 2 cancelled · 1 failed")

    def test_other_and_empty(self):
        self.assertEqual(self.make([]).order_counts_text(), "")
        self.assertEqual(self.make(["DRY RUN", "BLOCKED", "ODD"]).order_counts_text(),
                         "1 dry run · 1 blocked · 1 odd")


if __name__ == "__main__":
    unittest.main()
