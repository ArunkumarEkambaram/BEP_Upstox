"""Decision 68: Common price before the open (India VIX for every strike, refresh from 09:08)."""
import unittest
from datetime import datetime

import common_pages
import common_price as cp
import market_utils
from market_utils import IST


def at(h, m, day="2026-12-10"):
    y, mo, d = map(int, day.split("-"))
    return datetime(y, mo, d, h, m, tzinfo=IST)


class PreOpenTimeTest(unittest.TestCase):
    def test_pre_open(self):
        self.assertTrue(market_utils.is_pre_open(at(9, 10)))
        self.assertTrue(market_utils.is_pre_open(at(9, 14)))
        self.assertFalse(market_utils.is_pre_open(at(9, 15)))
        self.assertFalse(market_utils.is_pre_open(at(9, 10, "2026-12-12")))      # Saturday
        self.assertFalse(market_utils.is_pre_open(at(9, 10, "2026-12-25")))      # holiday

    def test_refresh_window_from_0908(self):
        self.assertFalse(market_utils.in_window("09:08", at(9, 7)))
        self.assertTrue(market_utils.in_window("09:08", at(9, 8)))
        self.assertTrue(market_utils.in_window("09:08", at(9, 14)))
        self.assertTrue(market_utils.in_window("09:08", at(15, 44)))      # F&O until 15:45 (decision 77)
        self.assertFalse(market_utils.in_window("09:08", at(15, 45)))
        self.assertFalse(market_utils.in_window("09:08", at(9, 10, "2026-12-13")))


class VixTableTest(unittest.TestCase):
    T, r = 6.25 / 365, 0.0588

    def chain(self):
        # last session's LTPs that don't fit today's gap-up spot: own IVs would be wrong / missing
        return {K: {"CE": {"ltp": 5.0}, "PE": {"ltp": 400.0}} for K in range(25750, 26300, 50)}

    def test_vix_for_every_strike(self):
        rows = cp.table(self.chain(), 26000, 26000, self.T, self.r, 26000, 50, 5, sigma=0.1416)
        self.assertEqual(len(rows), 11)
        self.assertTrue(all(x["iv"] == 0.1416 and x["iv_leg"] == cp.VIX for x in rows))
        r26 = next(x for x in rows if x["strike"] == 26000)
        self.assertAlmostEqual(r26["common"], cp.meeting_price(26000, self.T, self.r, 0.1416), places=6)
        self.assertAlmostEqual(r26["common"], 192.0, delta=0.6)
        self.assertEqual(r26["ce"], 5.0)                                        # LTPs still shown

    def test_without_sigma_own_iv(self):
        rows = cp.table(self.chain(), 26000, 26000, self.T, self.r, 26000, 50, 5)
        self.assertTrue(all(x["iv_leg"] != cp.VIX for x in rows))

    def test_view_text(self):
        rows = cp.table(self.chain(), 26000, 26000, self.T, self.r, 26000, 50, 5, sigma=0.1416)
        v = common_pages.view_rows(rows)
        self.assertEqual(v[5]["iv"], "VIX 14.16%")

    def test_note(self):
        self.assertIn("India VIX 14.16%", common_pages.pre_open_note(0.1416, "09:15"))
        self.assertIn("not available", common_pages.pre_open_note(None, "09:15"))


if __name__ == "__main__":
    unittest.main()
