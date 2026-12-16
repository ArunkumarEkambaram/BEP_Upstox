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


class FakeClient:
    """Stands in for UpstoxClient: Upstox's Trade P&L report, F&O (decision 85)."""
    def __init__(self, rows, charges):
        self.rows, self.charges = rows, charges

    def fetch_trade_pnl(self, a, b, segment):
        assert segment == "FO"
        return self.rows, None

    def fetch_trade_charges(self, a, b, segment):
        return self.charges.get(a, 0.0), None


class TestUpstoxReport(unittest.TestCase):
    ROWS = [
        {"scrip_name": "NIFTY 25800 PE", "trade_type": "OPT", "quantity": 65, "buy_date": "09-12-2026",
         "sell_date": "09-12-2026", "buy_average": 100.0, "sell_average": 120.0, "buy_amount": 6500.0,
         "sell_amount": 7800.0},
        {"scrip_name": "NIFTY 25900 CE", "trade_type": "OPT", "quantity": 65, "buy_date": "10-12-2026",
         "sell_date": "10-12-2026", "buy_average": 200.0, "sell_average": 180.0, "buy_amount": 13000.0,
         "sell_amount": 11700.0},
        {"scrip_name": "OLD", "trade_type": "OPT", "quantity": 65, "buy_date": "01-11-2026",
         "sell_date": "01-11-2026", "buy_average": 1.0, "sell_average": 2.0, "buy_amount": 65.0,
         "sell_amount": 130.0}]

    def test_build_upstox(self):
        c = FakeClient(self.ROWS, {"2026-12-09": 80.0, "2026-12-10": 70.0})
        r = pnl_report.build_upstox(c, "2026-12-09", "2026-12-10")
        s = r["summary"]
        self.assertEqual((s["trades"], s["wins"], s["source"]), (2, 1, "upstox"))
        self.assertAlmostEqual(s["gross"], 0.0)
        self.assertAlmostEqual(s["charges"], 150.0)
        self.assertAlmostEqual(s["net"], -150.0)
        self.assertEqual([d["net"] for d in r["days"]], [1220.0, -1370.0])
        self.assertEqual(s["best_day"]["date"], "2026-12-09")

    def test_error_raises(self):
        class Bad(FakeClient):
            def fetch_trade_pnl(self, a, b, segment):
                return None, "UDAPI100050: Invalid token"
        with self.assertRaises(RuntimeError):
            pnl_report.build_upstox(Bad([], {}), "2026-12-09", "2026-12-10")

    def test_financial_year_split(self):
        import upstox_client
        self.assertEqual(upstox_client._financial_years("2026-03-30", "2026-04-02"),
                         [("2526", "2026-03-30", "2026-03-31"), ("2627", "2026-04-01", "2026-04-02")])
