"""Decision 90: an exit / candle-close due is acted on at the feed trade, not at the next 0.5 / 2 s look."""
import os
import sys
import unittest
from datetime import datetime, timedelta
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import engine as engine_mod  # noqa: E402
import market_feed  # noqa: E402
import market_utils  # noqa: E402
from tests.test_fast_candle import FakeClient, FastCandleTest  # noqa: E402

IST = market_utils.IST


class FeedExitTest(unittest.TestCase):
    def _setup(self):
        helper = FastCandleTest()
        helper.setUp()
        self.addCleanup(helper.tearDown)
        b = IST.localize(datetime(2026, 11, 30, 10, 50))
        e = helper._engine(FakeClient(b - timedelta(minutes=1), 151.45), b)
        e.order_log[0]["_bk"] = None
        e._fast_exit_busy = False
        e.option_ltp = {}
        t = [b.timestamp() - 5]
        e.feed = market_feed.MarketFeed(e.log, clock=lambda: t[0])
        e.feed.connected, e.feed.last_msg = True, t[0]
        e.feed.store.add("NSE_FO|1", 152.0, int((b.timestamp() - 2) * 1000), t[0])   # a trade before the close
        return e, b, t

    def test_on_ticks_callback_runs(self):
        feed = market_feed.MarketFeed(print)
        seen = []
        feed.on_ticks = seen.append
        feed.on_ticks(["a"])
        self.assertEqual(seen, [["a"]])

    def test_first_trade_after_the_close_starts_the_fast_exit(self):
        e, b, t = self._setup()
        started = []
        with mock.patch.object(engine_mod, "_now", lambda: b + timedelta(seconds=0.2)), \
                mock.patch.object(market_utils, "is_market_open", lambda *a: True), \
                mock.patch.object(engine_mod.background_tasks, "create",
                                  lambda c: (started.append(1), c.close())):
            t[0] = b.timestamp() + 0.2
            e.feed.last_msg = t[0]
            e._feed_ticked(["NSE_FO|1"])                       # no trade after the boundary yet: it waits
            self.assertEqual(started, [])
            e.feed.store.add("NSE_FO|1", 150.5, int((b.timestamp() + 0.2) * 1000), t[0])
            e._feed_ticked(["NSE_FO|9"])                       # another option's trade: nothing
            self.assertEqual(started, [])
            e._feed_ticked(["NSE_FO|1"])
            self.assertEqual(started, [1])
            e._feed_ticked(["NSE_FO|1"])                       # one fast exit at a time
            self.assertEqual(started, [1])


if __name__ == "__main__":
    unittest.main()
