"""A fired Pair card whose ORDER exited by its own SL / Target (not the opponent rule) has no opp_close: its status
text must not crash (it broke the Pair & star page's 2 s refresh on 30 Nov)."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from common_watch import CommonWatch  # noqa: E402


def _row(**kw):
    r = {"kind": "pair", "ce_strike": 25800, "pe_strike": 25800, "ce_price": 165.0, "pe_price": 165.0, "buffer": 1,
         "tf": 1, "status": "exited", "opt": "PE", "strike": 25800, "price": 165.0, "trig_time": "09:15:18",
         "trig_close": 168.0, "fail_time": "", "fail_close": None, "opp_close": None, "squareoff": "",
         "legs": {"CE": {}, "PE": {}}, "trig_how": "ltp"}
    r.update(kw)
    return r


class PairExitText(unittest.TestCase):
    def test_order_exit_without_opponent_close(self):
        txt = CommonWatch.status_text(_row())
        self.assertIn("order exited", txt)

    def test_opponent_sl_still_described(self):
        txt = CommonWatch.status_text(_row(opp_close=180.1, fail_time="09:25"))
        self.assertIn("opponent SL", txt)
        self.assertIn("180.10", txt)


if __name__ == "__main__":
    unittest.main()
