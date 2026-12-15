"""pnl_report.py (decision 84): the P&L report between two dates, on sample orders files."""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pnl_report  # noqa: E402
from tests.test_edge_check import LOT, row, state, write_day  # noqa: E402


class TestPnlReport(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        d = self.tmp.name
        write_day(d, "2026-12-09", [row(0, state("live", 100.0, LOT, 120.0)),          # +1300 gross
                                    row(1, state("dry", 100.0, LOT, 90.0)),            # Dry run, -650
                                    row(2, state("live", 50.0, LOT, None))])           # still open
        write_day(d, "2026-12-10", [row(0, state("live", 200.0, LOT, 180.0))])         # -1300 gross
        write_day(d, "2026-12-11", [row(0, state("live", 100.0, LOT, 110.0))])         # +650 gross

    def tearDown(self):
        self.tmp.cleanup()

    def test_range_is_inclusive_and_live_only(self):
        r = pnl_report.build(self.tmp.name, "2026-12-09", "2026-12-10", "live")
        s = r["summary"]
        self.assertEqual(s["trades"], 2)
        self.assertEqual(s["open"], 1)
        self.assertAlmostEqual(s["gross"], 0.0)
        self.assertAlmostEqual(s["net"], s["gross"] - s["charges"], places=2)
        self.assertGreater(s["charges"], 0)
        self.assertEqual([d["date"] for d in r["days"]], ["2026-12-09", "2026-12-10"])
        self.assertEqual(s["best_day"]["date"], "2026-12-09")
        self.assertEqual(s["worst_day"]["date"], "2026-12-10")

    def test_single_day(self):
        s = pnl_report.build(self.tmp.name, "2026-12-11", "2026-12-11")["summary"]
        self.assertEqual((s["trades"], s["wins"]), (1, 1))
        self.assertAlmostEqual(s["gross"], 650.0)

    def test_all_modes_adds_dry_run(self):
        self.assertEqual(pnl_report.build(self.tmp.name, "2026-12-09", "2026-12-09", "all")["summary"]["trades"], 2)

    def test_dates_swapped_and_empty_range(self):
        r = pnl_report.build(self.tmp.name, "2026-12-11", "2026-12-09")
        self.assertEqual(r["summary"]["from"], "2026-12-09")
        self.assertEqual(r["summary"]["trades"], 3)
        e = pnl_report.build(self.tmp.name, "2026-11-01", "2026-11-05")
        self.assertEqual((e["summary"]["trades"], e["summary"]["best_day"]), (0, None))

    def test_csv(self):
        r = pnl_report.build(self.tmp.name, "2026-12-09", "2026-12-11")
        text = pnl_report.to_csv(r["days"], pnl_report.DAY_COLUMNS).decode().splitlines()
        self.assertEqual(text[0], "Date,Trades,Gross ₹,Charges ₹ (est.),Net ₹ (est.)")
        self.assertEqual(len(text), 4)


if __name__ == "__main__":
    unittest.main()
