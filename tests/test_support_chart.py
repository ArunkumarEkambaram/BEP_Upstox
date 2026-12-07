"""BEP Support strike chart popup (support_chart.py, Engine.chart_data). Values from the user's 7 Dec 25750CE
chart (BEP 138.05)."""
import asyncio
import os
import sys
import unittest
from datetime import datetime
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import engine as engine_mod  # noqa: E402
import market_feed  # noqa: E402
import market_utils  # noqa: E402
import support_chart as sc  # noqa: E402

IST = market_utils.IST


def c(t, o, h, l, cl, v=1000):
    return [f"2026-12-07T{t}:00+05:30", o, h, l, cl, v]


CANDLES = [c("09:15", 124, 146, 98, 141), c("09:20", 141.5, 151, 125, 126), c("09:25", 125, 134, 113, 113.5),
           c("09:30", 114, 142, 111, 141.5), c("09:35", 141, 150, 136.6, 148.9), c("09:40", 148.5, 150, 129, 144.5),
           c("09:45", 143.5, 152.5, 129, 133), c("09:50", 134, 141, 125, 128.5)]
ROW_HELD = {"time": "09:35", "state": "green", "rule": 2, "active_flush_low": 136.6, "fail_time": None}
ROW_FAILED = {"time": "09:35", "state": "red", "rule": 2, "active_flush_low": 136.6, "fail_time": "09:45"}


def marklines(opt):
    return opt["series"][0]["markLine"]["data"]


class HelpersTest(unittest.TestCase):
    def test_bucket(self):
        cats = ["09:15", "09:18", "09:21", "09:33", "09:36"]
        self.assertEqual(sc.bucket("09:35", cats), "09:33")          # a 5-min row on 3-min candles
        self.assertEqual(sc.bucket("09:36", cats), "09:36")
        self.assertIsNone(sc.bucket("09:10", cats))

    def test_with_ltp_moves_only_the_forming_candle(self):
        now = IST.localize(datetime(2026, 12, 7, 9, 52, 10))
        out = sc.with_ltp(CANDLES, 121.75, 5, now)
        self.assertEqual(out[-1][1:5], [134, 141, 121.75, 121.75])  # close = LTP, low stretched
        self.assertEqual(out[:-1], CANDLES[:-1])
        later = IST.localize(datetime(2026, 12, 7, 9, 55, 0))       # 09:50 candle closed: unchanged
        self.assertEqual(sc.with_ltp(CANDLES, 121.75, 5, later), CANDLES)
        self.assertEqual(sc.with_ltp(CANDLES, None, 5, now), CANDLES)

    def test_summary(self):
        self.assertEqual(sc.summary(CANDLES, 138.05, "CE", 25750),
                         "25750 CE · 09:50 O 134.00 H 141.00 L 125.00 C 128.50 · BEP 138.05 (-9.55)")
        self.assertEqual(sc.summary([], None, "PE", 25750), "25750 PE · no candles yet")


class OptionsTest(unittest.TestCase):
    def test_candles_volume_and_bep_line(self):
        o = sc.chart_options(CANDLES, 138.05, [])
        self.assertEqual(o["xAxis"][0]["data"][:2], ["09:15", "09:20"])
        self.assertEqual(o["series"][0]["data"][0], [124, 141, 98, 146])     # open, close, low, high
        self.assertEqual(len(o["series"][1]["data"]), len(CANDLES))
        bep = marklines(o)[0]
        self.assertEqual((bep["yAxis"], bep["label"]["formatter"]), (138.05, "BEP 138.05"))
        self.assertLessEqual(o["yAxis"][0]["min"], 98)
        self.assertGreaterEqual(o["yAxis"][0]["max"], 152.5)

    def test_bep_outside_the_candles_stays_in_view(self):
        o = sc.chart_options(CANDLES[-2:], 180.0, [])
        self.assertGreaterEqual(o["yAxis"][0]["max"], 180.0)

    def test_support_marker_and_fail_window(self):
        o = sc.chart_options(CANDLES, 138.05, [ROW_HELD])
        pt = o["series"][0]["markPoint"]["data"][0]
        self.assertEqual((pt["coord"], pt["itemStyle"]["color"]), (["09:35", 136.6], sc.UP))
        self.assertIn("Touch and go 09:35 · held", pt["name"])
        seg = marklines(o)[1]
        self.assertEqual((seg[0]["coord"], seg[1]["coord"]), (["09:35", 136.6], ["09:50", 136.6]))  # 3 candles

    def test_failed_row_ends_at_the_fail_candle(self):
        o = sc.chart_options(CANDLES, 138.05, [ROW_FAILED])
        pt = o["series"][0]["markPoint"]["data"][0]
        self.assertEqual(pt["itemStyle"]["color"], sc.FAIL_COLOUR)
        self.assertEqual(marklines(o)[1][1]["coord"], ["09:45", 136.6])

    def test_clicked_row_is_amber(self):
        o = sc.chart_options(CANDLES, 138.05, [ROW_HELD], focus="09:35")
        self.assertEqual(o["series"][0]["markPoint"]["data"][0]["itemStyle"]["color"], sc.FOCUS_COLOUR)

    def test_row_on_other_timeframe_maps_to_its_candle(self):
        one_min = [c("09:33", 140, 141, 139, 140.5), c("09:36", 140.5, 141, 137, 139)]
        o = sc.chart_options(one_min, 138.05, [ROW_HELD])
        self.assertEqual(o["series"][0]["markPoint"]["data"][0]["coord"][0], "09:33")

    def test_last_price_line(self):
        last = marklines(sc.chart_options(CANDLES, None, []))[-1]
        self.assertEqual((last["yAxis"], last["lineStyle"]["color"]), (128.5, sc.DOWN))


class FakeMon:
    expiry = "2026-12-08"

    def __init__(self):
        self.support = {"CE": [dict(ROW_HELD, strike=25750, id=1), dict(ROW_HELD, strike=25800, id=2)], "PE": []}

    def get_bep(self, client, k):
        return 138.05, "csv"


class FakeClient:
    def __init__(self):
        self.calls = []

    def fetch_intraday_candles(self, ik, minutes):
        self.calls.append(("today", ik, minutes))
        return CANDLES, None

    def fetch_candles(self, ik, day, minutes):
        self.calls.append((day, ik, minutes))
        return CANDLES[:3], None


class EngineChartTest(unittest.TestCase):
    def setUp(self):
        e = engine_mod.Engine.__new__(engine_mod.Engine)
        e.connected, e.client = True, FakeClient()
        e.monitors, e.replays, e.replay_date = {"NIFTY": FakeMon()}, {}, ""
        e._chart_candles, e.option_ltp = {}, {}
        e.feed = market_feed.MarketFeed(lambda *_: None)
        e.log = lambda *_: None
        self.e = e

        async def io_bound(fn, *a):
            return fn(*a)
        mapping = {25750: {"CE": "NSE_FO|CE", "PE": "NSE_FO|PE"}}
        for p in (mock.patch.object(engine_mod.run, "io_bound", io_bound),
                  mock.patch.object(engine_mod.market_utils, "option_instrument_keys", lambda *a: (mapping, None))):
            p.start()
            self.addCleanup(p.stop)

    def test_today_cached_rows_of_that_option_only(self):
        d = asyncio.run(self.e.chart_data("NIFTY", 25750, "CE", 5))
        self.assertEqual((d["bep"], d["ik"], d["replay"], len(d["candles"])), (138.05, "NSE_FO|CE", False, 8))
        self.assertEqual([r["strike"] for r in d["rows"]], [25750])
        asyncio.run(self.e.chart_data("NIFTY", 25750, "CE", 5))                 # cached for 30 s
        asyncio.run(self.e.chart_data("NIFTY", 25750, "CE", 3))                 # another timeframe: a new call
        asyncio.run(self.e.chart_data("NIFTY", 25750, "CE", 5, force=True))     # ↻ reads again
        self.assertEqual(self.e.client.calls, [("today", "NSE_FO|CE", 5), ("today", "NSE_FO|CE", 3),
                                               ("today", "NSE_FO|CE", 5)])

    def test_replay_day_uses_the_historical_candles(self):
        self.e.replays, self.e.replay_date = {"NIFTY": FakeMon()}, "2026-12-04"
        d = asyncio.run(self.e.chart_data("NIFTY", 25750, "PE", 5))
        self.assertTrue(d["replay"])
        self.assertEqual((d["day"], len(d["candles"]), d["rows"]), ("2026-12-04", 3, []))
        self.assertEqual(self.e.client.calls, [("2026-12-04", "NSE_FO|PE", 5)])

    def test_not_connected(self):
        self.e.connected = False
        d = asyncio.run(self.e.chart_data("NIFTY", 25750, "CE", 5))
        self.assertIn("connect Upstox", d["err"])
        self.assertEqual(self.e.client.calls, [])

    def test_live_ltp_from_batch_then_feed(self):
        self.e.option_ltp[("NIFTY", 25750, "CE")] = 124.3
        self.assertEqual(self.e.chart_ltp("NIFTY", 25750, "CE", "NSE_FO|CE"), 124.3)
        self.assertIsNone(self.e.chart_ltp("NIFTY", 25750, "PE", "NSE_FO|PE"))     # feed down: none


if __name__ == "__main__":
    unittest.main()
