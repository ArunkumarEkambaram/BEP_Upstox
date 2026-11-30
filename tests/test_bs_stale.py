"""'Check before you trust these numbers' box (bs_pages.stale_reasons)."""
import os
import sys
import unittest
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import bs_pages  # noqa: E402
import config  # noqa: E402
import market_utils  # noqa: E402

IST = market_utils.IST
OPEN = IST.localize(datetime(2026, 11, 30, 11, 0))         # a Monday, market open
CLOSED = IST.localize(datetime(2026, 11, 30, 19, 0))


def _st(spot=26150.55, ce=318.0, pe=2.0, age=0):
    st = bs_pages.Inputs()
    st.expiry = "2026-12-01"
    st.snap = {"spot": spot, "vix": 0.16, "time": OPEN.timestamp() - age,
               "rows": {25750: {"CE": {"ltp": ce}, "PE": {"ltp": pe}}}}
    return st


class StaleTest(unittest.TestCase):
    def setUp(self):
        self.saved = config.BS_MODEL
        config.BS_MODEL = "bs"

    def tearDown(self):
        config.BS_MODEL = self.saved

    def test_fine_in_market_hours(self):
        self.assertEqual(bs_pages.stale_reasons(_st(ce=405.0), [25750], now=OPEN), [])

    def test_market_closed(self):
        r = bs_pages.stale_reasons(_st(ce=405.0), [25750], now=CLOSED)
        self.assertTrue(r and r[0].startswith("Market closed"))

    def test_ltp_below_intrinsic(self):
        r = bs_pages.stale_reasons(_st(ce=318.0), [25750], now=OPEN)
        self.assertEqual(len(r), 1)
        self.assertIn("25750 CE LTP ₹318.00 is below its intrinsic value ₹400.55", r[0])
        # skipped when the LTP was typed on the page, or with a spot override
        self.assertEqual(bs_pages.stale_reasons(_st(ce=318.0), [25750], {"CE": 318.0}, now=OPEN), [])
        st = _st(ce=318.0)
        st.spot_override = 26150
        self.assertEqual(bs_pages.stale_reasons(st, [25750], now=OPEN), [])

    def test_old_data(self):
        r = bs_pages.stale_reasons(_st(ce=405.0, age=120), [25750], now=OPEN)
        self.assertTrue(r and "120 s old" in r[0])

    def test_black76_forward_far_from_spot(self):
        config.BS_MODEL = "b76"
        st = _st(ce=405.0, pe=2.0)
        st.snap["rows"][25800] = {"CE": {"ltp": 250.0}, "PE": {"ltp": 50.0}}     # parity forward ~26,000
        st.snap["rows"][25850] = {"CE": {"ltp": 200.0}, "PE": {"ltp": 50.0}}
        r = bs_pages.stale_reasons(st, [], now=OPEN)
        self.assertTrue(any("Black-76 forward" in x and "below NIFTY" in x for x in r))


if __name__ == "__main__":
    unittest.main()
