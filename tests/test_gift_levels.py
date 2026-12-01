"""GIFT NIFTY level <-> NIFTY level (gift_levels.py) and the saved market-hours gap (engine.record_gift_gap)."""
import os
import sys
import unittest
from datetime import datetime
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config  # noqa: E402
import engine as engine_mod  # noqa: E402
import gift_levels as gl  # noqa: E402
import gift_nifty  # noqa: E402
import market_utils  # noqa: E402


class GiftLevelsTest(unittest.TestCase):
    def test_user_example(self):
        gap = 26000 - 25930                                  # GIFT 26,000, NIFTY 25,930 -> +70
        self.assertEqual(gl.nifty_at(25935, gap), 25865.0)
        self.assertEqual(gl.gift_at(25865, gap), 25935.0)

    def test_parse_levels(self):
        self.assertEqual(gl.parse_levels("25935, 26080 25,900;25935 12 abc"), [25935.0, 26080.0, 25900.0])
        self.assertEqual(gl.parse_levels("25935.5"), [25935.5])
        self.assertEqual(gl.parse_levels(""), [])

    def test_expiry_and_fair_gap(self):
        saved = config.GIFT_EXPIRY_WEEKDAY
        config.GIFT_EXPIRY_WEEKDAY = 1                       # Tuesday
        try:
            self.assertEqual(gl.gift_expiry(datetime(2026, 12, 1, 9, 0)), datetime(2026, 12, 29, 15, 30))
            self.assertEqual(gl.gift_expiry(datetime(2026, 12, 29, 16, 0)), datetime(2027, 1, 26, 15, 30))
            gap, e, days = gl.fair_gap(26000, datetime(2026, 12, 1, 15, 30), 5.88)
            self.assertAlmostEqual(days, 28.0)
            self.assertAlmostEqual(gap, 117.53, places=1)    # 26000 x (e^(0.0588 x 28/365) - 1)
        finally:
            config.GIFT_EXPIRY_WEEKDAY = saved

    def test_choose_gap(self):
        last = {"gap": 82.5, "date": "2026-11-30", "time": "15:29:40"}
        self.assertEqual(gl.choose_gap("auto", 70, True, last, 110), (70, "live"))
        self.assertEqual(gl.choose_gap("auto", 150, False, last, 110), (82.5, "last"))   # before the open
        self.assertEqual(gl.choose_gap("auto", 150, False, None, 110), (110, "fair"))
        self.assertEqual(gl.choose_gap("live", 150, False, last, 110), (150, "live"))
        self.assertEqual(gl.choose_gap("manual", 150, False, last, 110, 60), (60, "manual"))
        self.assertEqual(gl.choose_gap("last", 150, True, None, 110), (None, "last"))


class RecordGapTest(unittest.TestCase):
    def setUp(self):
        self.saved = config.GIFT_LAST_GAP
        config.GIFT_LAST_GAP = None
        e = engine_mod.Engine.__new__(engine_mod.Engine)
        e.ltp = {"NIFTY": 25930.0}
        t = {"now": 0.0}
        e.gift = gift_nifty.GiftNifty(clock=lambda: t["now"])
        e.gift.ltp, e.gift.changed_at = 26000.0, 0.0
        self.e = e

    def tearDown(self):
        config.GIFT_LAST_GAP = self.saved

    def test_records_in_market_hours_only(self):
        with mock.patch.object(engine_mod.settings_store, "save") as save:
            now = market_utils.IST.localize(datetime(2026, 12, 1, 10, 0, 0))
            self.assertTrue(self.e.record_gift_gap(now))
            self.assertEqual(config.GIFT_LAST_GAP["gap"], 70.0)
            self.assertEqual((config.GIFT_LAST_GAP["date"], config.GIFT_LAST_GAP["time"]), ("2026-12-01", "10:00:00"))
            save.assert_called_once()
            self.e.ltp["NIFTY"] = 25940.0                   # 1 min later: kept in memory, not saved again
            self.assertTrue(self.e.record_gift_gap(market_utils.IST.localize(datetime(2026, 12, 1, 10, 1))))
            self.assertEqual(config.GIFT_LAST_GAP["gap"], 60.0)
            self.assertEqual(save.call_count, 1)
            self.e.ltp["NIFTY"] = 25800.0                   # after the close: not a real gap, not recorded
            self.assertFalse(self.e.record_gift_gap(market_utils.IST.localize(datetime(2026, 12, 1, 16, 0))))
            self.assertEqual(config.GIFT_LAST_GAP["gap"], 60.0)


if __name__ == "__main__":
    unittest.main()
