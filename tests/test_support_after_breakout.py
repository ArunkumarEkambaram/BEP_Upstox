"""Decision 86: switch "Count retest right after a breakout" (config.SUPPORT_AFTER_BREAKOUT, default OFF).
25900 PE 16 Dec: BEP 193.80, 09:15 opened ~172 and closed ~213, 09:20 dipped to ~180 and closed above."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config  # noqa: E402
from test_support_from_above import run  # noqa: E402



class AfterBreakoutTest(unittest.TestCase):
    def setUp(self):
        self.old = config.SUPPORT_AFTER_BREAKOUT

    def tearDown(self):
        config.SUPPORT_AFTER_BREAKOUT = self.old

    # BEP 158: 09:15 opens 150 (below), closes 175; 09:20 dips to 156, closes 170
    CANDLES = [(150, 176, 149, 175), (175, 176, 156, 170)]

    def test_default_off_no_row(self):
        config.SUPPORT_AFTER_BREAKOUT = False
        self.assertEqual(run(self.CANDLES), [])

    def test_on_first_retest_counts(self):
        config.SUPPORT_AFTER_BREAKOUT = True
        rows = run(self.CANDLES)
        self.assertEqual([(r["time"], r["rule"], r["active_flush_low"]) for r in rows], [("09:20", 2, 156)])

    def test_on_second_touch_still_blocked(self):
        config.SUPPORT_AFTER_BREAKOUT = True
        rows = run(self.CANDLES + [(170, 172, 157, 168)])      # prev (09:20) touched BEP and is not a breakout candle
        self.assertEqual([r["time"] for r in rows], ["09:20"])

    def test_on_breakout_candle_itself_no_row(self):
        config.SUPPORT_AFTER_BREAKOUT = True
        self.assertEqual(run([(150, 176, 149, 175)]), [])


if __name__ == "__main__":
    unittest.main()
