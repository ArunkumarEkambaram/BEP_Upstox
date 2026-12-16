"""Decision 87: Replay accepts today after the 15:45 close (intraday candles), refuses it before."""
import os
import sys
import unittest
from datetime import datetime
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import market_utils  # noqa: E402
import replay  # noqa: E402

IST = market_utils.IST


class FakeClient:
    def __init__(self):
        self.calls = []

    def fetch_intraday_candles(self, key, tf=5):
        self.calls.append(("intraday", key))
        return [["t", 1, 2, 0.5, 1.5, 0, 0]], None

    def fetch_candles(self, key, date, tf=5):
        self.calls.append(("hist", key, date))
        return [["t", 1, 2, 0.5, 1.5, 0, 0]], None


class ReplayTodayTest(unittest.TestCase):
    def test_today_uses_intraday(self):
        c = FakeClient()
        today = datetime.now(IST).strftime("%Y-%m-%d")
        replay.ReplayClient(c, today).fetch_intraday_candles("K", 5)
        self.assertEqual(c.calls, [("intraday", "K")])

    def test_past_day_uses_history(self):
        c = FakeClient()
        replay.ReplayClient(c, "2020-01-01").fetch_intraday_candles("K", 5)
        self.assertEqual(c.calls[0][0], "hist")

    def test_today_before_close_refused(self):
        fake_now = IST.localize(datetime(2026, 12, 16, 11, 0))
        with mock.patch.object(replay, "datetime") as dt:
            dt.now.return_value = fake_now
            dt.strptime = datetime.strptime
            _m, _i, err = replay.build(object(), "NIFTY", "2026-12-16", "csv", "2026-12-22")
        self.assertIn("runs live", err)


if __name__ == "__main__":
    unittest.main()
