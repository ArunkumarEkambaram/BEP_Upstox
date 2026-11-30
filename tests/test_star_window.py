"""⭐ card window: candle ATM +- Setup "star_window" strikes (default 4), wider than the board's +-2."""
import os
import sys
import unittest
import unittest.mock
from datetime import datetime, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config  # noqa: E402
import market_utils  # noqa: E402
from bep_monitor import BepMonitor  # noqa: E402

IST = market_utils.IST


class StarWindowTest(unittest.TestCase):
    def setUp(self):
        self.saved = config.AUTO_ORDER["NIFTY"].get("star_window")

    def tearDown(self):
        config.AUTO_ORDER["NIFTY"]["star_window"] = self.saved

    def _alert(self, strike, n=None):
        if n is not None:
            config.AUTO_ORDER["NIFTY"]["star_window"] = n
        m = BepMonitor("NIFTY")
        start = IST.localize(datetime(2026, 11, 30, 9, 35))
        m.candle_atm[start] = 25850                          # NIFTY about 25,850 at that candle
        m.candle_windows[start] = {25750, 25800, 25850, 25900, 25950}
        row = {"strike": strike, "opt": "PE", "bep": 258.95, "ltp": 270.7, "time": "09:40", "rule": "x"}
        with unittest.mock.patch.object(market_utils, "is_market_open", lambda now=None: True):
            m._queue_support_alert(row, start, start + timedelta(minutes=5, seconds=5))
        return m.new_support[-1]["in_window"]

    def test_default_four_strikes(self):
        self.assertEqual(config.AUTO_ORDER["NIFTY"].get("star_window"), 4)
        self.assertTrue(self._alert(26050))                  # 30 Nov 09:50 26050 PE: now gets a card
        self.assertFalse(self._alert(26100))                 # 5 strikes away: still not
        self.assertTrue(self._alert(25650))

    def test_setting_two_is_the_old_rule(self):
        self.assertFalse(self._alert(26000, n=2))
        self.assertTrue(self._alert(25950, n=2))


if __name__ == "__main__":
    import unittest.mock  # noqa: F401
    unittest.main()
