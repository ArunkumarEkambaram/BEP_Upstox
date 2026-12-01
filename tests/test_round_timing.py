"""Slow 2 s rounds and the exit timing text (user, 1 Dec: SL exits looked slow in Dry run)."""
import os
import sys
import unittest
from datetime import datetime, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import market_utils  # noqa: E402
from engine import Engine  # noqa: E402

IST = market_utils.IST


class _Fake:
    ROUND_SLOW_SEC, ROUND_GAP_SEC, ROUND_REPORT_SEC = Engine.ROUND_SLOW_SEC, Engine.ROUND_GAP_SEC, Engine.ROUND_REPORT_SEC
    _note_round = Engine._note_round

    def __init__(self):
        self._round_stats, self.option_ltp_at, self._scan_busy, self.lines = None, None, False, []

    def log(self, text):
        self.lines.append(text)


class RoundTimingTest(unittest.TestCase):
    def test_slow_round_and_gap_logged_once_a_minute(self):
        e, t = _Fake(), IST.localize(datetime(2026, 12, 1, 10, 47, 0))
        e.option_ltp_at = t
        e._note_round(0.4, [("LTP", 0.3)], None, t)
        prev, e.option_ltp_at = e.option_ltp_at, t + timedelta(seconds=6.5)
        e._scan_busy = True
        e._note_round(5.2, [("LTP", 3.9), ("candle SL", 1.1), ("positions", 0.2)], prev, t + timedelta(seconds=7))
        self.assertEqual(e.lines, [])                          # not before a minute has passed
        e._scan_busy = False
        e._note_round(0.5, [("LTP", 0.4)], e.option_ltp_at, t + timedelta(seconds=61))
        self.assertEqual(len(e.lines), 1)
        line = e.lines[0]
        self.assertIn("1 of 3 rounds over 3 s, longest 5.2 s at 10:47:07 (LTP 3.9 s, candle SL 1.1 s, positions 0.2 s)", line)
        self.assertIn("1 while the 10 s scan was running", line)
        self.assertIn("longest gap between two LTP reads 6.5 s (at 10:47:06)", line)
        self.assertIsNone(e._round_stats)

    def test_quiet_minute_logs_nothing(self):
        e, t = _Fake(), IST.localize(datetime(2026, 12, 1, 11, 0, 0))
        for i in range(31):
            prev = e.option_ltp_at
            e.option_ltp_at = t + timedelta(seconds=2 * i)
            e._note_round(0.6, [("LTP", 0.5)], prev, t + timedelta(seconds=2 * i))
        self.assertEqual(e.lines, [])

    def test_exit_timing_text(self):
        at = IST.localize(datetime(2026, 12, 1, 10, 47, 32))
        self.assertEqual(Engine._exit_timing({"reason": "SL", "price": 128.4, "sl": 135.0}, at),
                         " (LTP read 10:47:32, SL 135.00, 6.60 below)")
        self.assertEqual(Engine._exit_timing({"reason": "Target", "price": 202.0, "sl": 135.0}, at),
                         " (LTP read 10:47:32)")
        self.assertEqual(Engine._exit_timing({"reason": "Trailing SL", "price": 165.0, "sl": 165.0}, None),
                         " (SL 165.00)")


if __name__ == "__main__":
    unittest.main()
