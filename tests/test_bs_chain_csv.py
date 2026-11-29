"""Black-Scholes option chain CSV download (bs_pages.chain_data / chain_csv)."""
import csv
import io
import os
import sys
import unittest
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import bs_pages  # noqa: E402
import market_utils  # noqa: E402


class FakeInputs(bs_pages.Inputs):
    def __init__(self):
        super().__init__()
        self.expiry = "2026-12-01"
        self.snap = {"spot": 25610.0, "vix": 0.1655, "rows": {
            k: {"CE": {"ltp": 150.0 - (k - 25600) * 0.5, "iv": 0.125},
                "PE": {"ltp": 140.0 + (k - 25600) * 0.5, "iv": None}}
            for k in range(25300, 25950, 50)}}

    def T(self):
        return 2 / 365


class ChainCsvTest(unittest.TestCase):
    def test_numbers_and_context(self):
        st = FakeInputs()
        when = datetime(2026, 11, 30, 10, 5, tzinfo=market_utils.IST)
        rows = list(csv.DictReader(io.StringIO(bs_pages.chain_csv(st, 2, when).decode("utf-8"))))
        self.assertEqual([r["Strike"] for r in rows], ["25500", "25550", "25600", "25650", "25700"])
        self.assertEqual([r["ATM"] for r in rows], ["", "", "Y", "", ""])
        atm = rows[2]
        self.assertEqual(atm["Saved at"], "2026-11-30 10:05:00")
        self.assertEqual(atm["Expiry"], "2026-12-01")
        self.assertEqual(atm["NIFTY spot"], "25610.0")
        self.assertEqual(atm["India VIX %"], "16.55")
        self.assertEqual(atm["Vol source"], "India VIX")
        self.assertEqual(atm["CE LTP"], "150.0")
        self.assertEqual(atm["CE IV Upstox %"], "12.5")
        self.assertEqual(atm["PE IV Upstox %"], "")          # missing -> empty cell, not "--"
        self.assertEqual(atm["CE vol used %"], "16.55")
        for k in ("CE fair", "CE IV (BS) %", "CE delta", "CE ITM %", "PE fair", "PE delta"):
            float(atm[k])                                     # plain numbers, no "%" / ","
        self.assertNotIn("%", atm["CE ITM %"])

    def test_empty_without_snapshot(self):
        st = FakeInputs()
        st.snap = None
        self.assertEqual(bs_pages.chain_data(st, 2), [])

    def test_file_name(self):
        when = datetime(2026, 11, 30, 10, 5, tzinfo=market_utils.IST)
        self.assertEqual(bs_pages.chain_csv_name("2026-12-01", when),
                         "bs_option_chain_2026-12-01_2026-11-30_1005.csv")


if __name__ == "__main__":
    unittest.main()
