"""Pair cards: no opponent exit once the order is placed (user, 1 Dec, decision 45); before ⚡ the opponent closing
back above its line still marks the card FAILED."""
import os
import sys
import unittest
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import market_utils  # noqa: E402
from common_watch import CommonWatch  # noqa: E402

IST = market_utils.IST


class _Client:
    """5-min candles: PE fired at 14:05 (close 41.30 > 38), then CE (opponent, line 37) closes 37.95 at 14:10."""
    def fetch_intraday_candles(self, ik, tf):
        if ik == "CE":
            return [["2026-12-01T14:05:00+05:30", 36.0, 38.5, 35.5, 37.95, 0]], None
        return [["2026-12-01T14:05:00+05:30", 41.3, 41.5, 38.9, 39.05, 0]], None


def _row(order_status, order_id=None):
    return {"id": 1, "kind": "pair", "source": "pair", "ce_strike": 25900, "pe_strike": 25900, "ce_price": 38.0,
            "pe_price": 38.0, "buffer": 1.0, "tf": 5, "status": "triggered", "opt": "PE", "strike": 25900,
            "price": 38.0, "trig_time": "14:05", "trig_close": 41.3, "added_at": "2026-12-01T13:59:56+05:30",
            "baseline": "2026-12-01T13:55:00+05:30", "order_status": order_status, "order_id": order_id,
            "legs": {o: {"prev_close": None, "last_close": None, "last_done": "2026-12-01T14:00:00+05:30"}
                     for o in ("CE", "PE")}}


def _step(r):
    cw = CommonWatch("NIFTY")
    cw.rows = [r]
    now = IST.localize(datetime(2026, 12, 1, 14, 10, 30))
    cw._step_pair(_Client(), {25900: {"CE": "CE", "PE": "PE"}}, r, now)
    return cw


class PairNoOpponentExit(unittest.TestCase):
    def test_placed_order_has_no_opponent_exit(self):
        for status, oid in (("DRY RUN", 5), ("SENT", 6), ("PENDING", None)):
            r = _row(status, oid)
            cw = _step(r)
            self.assertEqual(r["status"], "triggered", status)    # still running on its own SL / Target
            self.assertEqual(cw.pop_exits(), [], status)

    def test_before_order_the_opponent_still_fails_the_card(self):
        r = _row("")
        cw = _step(r)
        self.assertEqual(r["status"], "failed")
        self.assertEqual(r["opp_close"], 37.95)
        self.assertEqual(cw.pop_exits(), [])


if __name__ == "__main__":
    unittest.main()
