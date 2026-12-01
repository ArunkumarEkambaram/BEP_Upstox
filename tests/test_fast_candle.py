"""CANDLE SL checked right after the candle close (Engine.check_candle_rules_fast), not after the board scan."""
import asyncio
import json
import os
import sys
import unittest
from datetime import datetime, timedelta
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config  # noqa: E402
import engine as engine_mod  # noqa: E402
import market_feed  # noqa: E402
import market_utils  # noqa: E402

IST = market_utils.IST


def _candles(upto, close_last):
    """1-min candles 10:41 .. `upto` (start times), the last one closing at close_last."""
    out, t = [], IST.localize(datetime(2026, 11, 30, 10, 41))
    while t <= upto:
        last = t == upto
        out.append([t.isoformat(), 160, 164, 150 if last else 158, close_last if last else 160, 0, 0])
        t += timedelta(minutes=1)
    return out


class FakeClient:
    def __init__(self, upto, close):
        self.upto, self.close, self.calls = upto, close, 0

    def fetch_intraday_candles(self, ik, minutes):
        self.calls += 1
        return _candles(self.upto, self.close), None


class FastCandleTest(unittest.TestCase):
    def setUp(self):
        self.saved_mode = config.BROKER_MODE
        config.BROKER_MODE = "dry"

    def tearDown(self):
        config.BROKER_MODE = self.saved_mode

    def _engine(self, client, now):
        e = engine_mod.Engine.__new__(engine_mod.Engine)
        bk = {"mode": "dry", "fill": 163.35, "fill_time": "10:41:06", "fill_qty": 65, "closed": "", "exit_req": ""}
        e.order_log = [{"id": 0, "index": "NIFTY", "strike": 25750, "opt": "CE", "status": "DRY RUN", "ik": "NSE_FO|1",
                        "time": "10:41:06", "bk": json.dumps(bk),
                        "c_sl": json.dumps({"type": "CANDLE", "kind": "sl", "value": 153, "tf": 5})}]
        e.client, e.connected, e._fast_busy, e.monitors = client, True, False, {}
        e.logs = []
        e.log = e.logs.append
        e.feed = market_feed.MarketFeed(e.log)                  # not connected: the REST path
        e.notify = lambda *a, **k: None
        e.bump = lambda *a: None
        e._rewrite_orders_file = lambda: None
        e.exits = []
        e._request_exit = lambda r, reason: e.exits.append(reason) or True
        self.now = now
        return e

    def _run(self, e, now):
        with mock.patch.object(engine_mod, "_now", lambda: now):
            asyncio.run(e.check_candle_rules_fast())

    def test_exit_seconds_after_the_close(self):
        b = IST.localize(datetime(2026, 11, 30, 10, 50))
        cl = FakeClient(b - timedelta(minutes=1), 151.45)       # the 10:49 minute is published
        e = self._engine(cl, b)
        self._run(e, b + timedelta(seconds=5))
        self.assertEqual(len(e.exits), 1)
        self.assertIn("EXIT REQUESTED", e.order_log[0]["c_done"])
        self.assertTrue(any("s after the close" in x for x in e.logs))

    def test_waits_until_the_minute_is_published(self):
        b = IST.localize(datetime(2026, 11, 30, 10, 50))
        cl = FakeClient(b - timedelta(minutes=2), 151.45)       # 10:49 not there yet
        e = self._engine(cl, b)
        self._run(e, b + timedelta(seconds=5))
        self.assertEqual(e.exits, [])
        cl.upto = b - timedelta(minutes=1)                       # published now
        self._run(e, b + timedelta(seconds=7))
        self.assertEqual(len(e.exits), 1)

    def test_close_above_no_exit_and_one_look_per_candle(self):
        b = IST.localize(datetime(2026, 11, 30, 10, 50))
        cl = FakeClient(b - timedelta(minutes=1), 155.0)
        e = self._engine(cl, b)
        self._run(e, b + timedelta(seconds=5))
        self._run(e, b + timedelta(seconds=7))
        self.assertEqual(e.exits, [])
        self.assertEqual(cl.calls, 1)

    def test_not_before_3_s_nor_mid_candle(self):
        b = IST.localize(datetime(2026, 11, 30, 10, 50))
        cl = FakeClient(b - timedelta(minutes=1), 151.45)
        e = self._engine(cl, b)
        self._run(e, b + timedelta(seconds=1))
        self._run(e, b + timedelta(minutes=2))
        self.assertEqual(cl.calls, 0)


if __name__ == "__main__":
    unittest.main()
