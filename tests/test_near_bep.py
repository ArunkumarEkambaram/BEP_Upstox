"""BEP Support > Near BEP (near_bep.py, Engine.refresh_near_bep)."""
import asyncio
import os
import sys
import unittest
from datetime import datetime
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config  # noqa: E402
import engine as engine_mod  # noqa: E402
import market_feed  # noqa: E402
import market_utils  # noqa: E402
import near_bep as nb  # noqa: E402


class PickTest(unittest.TestCase):
    def test_atm_strikes(self):
        self.assertEqual(nb.atm_strikes(25936.4, 50), (25950, [25850, 25900, 25950, 26000, 26050]))

    def test_one_above_one_below_per_side(self):
        legs = [{"strike": 25850, "opt": "CE", "ltp": 160.0, "bep": 150.0},    # +10
                {"strike": 25900, "opt": "CE", "ltp": 131.0, "bep": 128.0},    # +3   CE above
                {"strike": 25950, "opt": "CE", "ltp": 100.0, "bep": 104.5},    # -4.5 CE below
                {"strike": 26000, "opt": "CE", "ltp": 80.0, "bep": 95.0},      # -15
                {"strike": 25900, "opt": "PE", "ltp": 90.0, "bep": 120.0},     # -30
                {"strike": 25950, "opt": "PE", "ltp": 118.0, "bep": 119.0},    # -1   PE below
                {"strike": 26000, "opt": "PE", "ltp": 150.0, "bep": 141.0},    # +9   PE above
                {"strike": 26050, "opt": "PE", "ltp": None, "bep": 160.0}]     # no LTP: ignored
        p = nb.pick(legs)
        self.assertEqual((p[("CE", "above")]["strike"], p[("CE", "above")]["diff"]), (25900, 3.0))
        self.assertEqual((p[("CE", "below")]["strike"], p[("CE", "below")]["diff"]), (25950, -4.5))
        self.assertEqual((p[("PE", "above")]["strike"], p[("PE", "above")]["diff"]), (26000, 9.0))
        self.assertEqual((p[("PE", "below")]["strike"], p[("PE", "below")]["diff"]), (25950, -1.0))
        self.assertIsNone(nb.pick(legs[:2])[("CE", "below")])               # none below: empty slot

    def test_candle_parts(self):
        now = datetime(2026, 12, 1, 10, 7, 30)
        c = [["2026-12-01T09:55:00+05:30", 1, 2, 0.5, 1.5, 0], ["2026-12-01T10:00:00+05:30", 1.5, 3, 1, 2.5, 0],
             ["2026-12-01T10:05:00+05:30", 2.5, 2.8, 2.2, 2.6, 0]]
        last, forming = nb.candle_parts(c, now)
        self.assertEqual((last["start"].strftime("%H:%M"), last["c"]), ("10:00", 2.5))
        self.assertEqual((forming["start"].strftime("%H:%M"), forming["l"]), ("10:05", 2.2))
        self.assertEqual(nb.boundary(now).strftime("%H:%M"), "10:05")


class FakeMon:
    expiry = "2026-12-08"

    def get_bep(self, client, k):
        return {25850: 150.0, 25900: 128.0, 25950: 104.5, 26000: 95.0, 26050: 80.0}[k], "csv"


class FakeClient:
    def __init__(self):
        self.calls = 0

    def fetch_intraday_candles(self, ik, minutes):
        self.calls += 1
        return [["2026-12-01T10:00:00", 125.0, 133.0, 126.0, 129.5, 0],
                ["2026-12-01T10:05:00", 129.5, 132.0, 127.5, 131.0, 0]], None


class EngineNearTest(unittest.TestCase):
    def test_refresh(self):
        e = engine_mod.Engine.__new__(engine_mod.Engine)
        e.connected = True
        e.client = FakeClient()
        e.monitors = {"NIFTY": FakeMon()}
        e.ltp = {"NIFTY": 25936.4}
        e.near, e._near_candles = {}, {}
        e.feed = market_feed.MarketFeed(lambda *_: None)
        e.option_ltp = {("NIFTY", 25850, "CE"): 160.0, ("NIFTY", 25900, "CE"): 131.0, ("NIFTY", 25950, "CE"): 100.0,
                        ("NIFTY", 25950, "PE"): 118.0, ("NIFTY", 26000, "PE"): 150.0}
        e.option_ik = {("NIFTY", 25900, "CE"): "NSE_FO|1"}
        now = market_utils.IST.localize(datetime(2026, 12, 1, 10, 7, 30))

        async def io_bound(fn, *a):
            return fn(*a)
        with mock.patch.object(engine_mod.run, "io_bound", io_bound), \
                mock.patch.object(engine_mod.Engine, "active", lambda s: ["NIFTY"]):
            asyncio.run(e.refresh_near_bep(now))
            asyncio.run(e.refresh_near_bep(now))                          # candles cached for 30 s
        st = e.near["NIFTY"]
        self.assertEqual((st["atm"], st["strikes"][0], st["strikes"][-1]), (25950, 25850, 26050))
        ce_up = st["rows"][0]
        self.assertEqual((ce_up["strike"], ce_up["opt"], ce_up["diff"]), (25900, "CE", 3.0))
        self.assertEqual((ce_up["last"]["c"], ce_up["forming"]["l"]), (129.5, 127.5))
        self.assertEqual(e.client.calls, 1)
        # BEP is per strike: PE 25950 118 vs 104.5 = +13.5 (above), PE 26000 +55; no PE below its BEP
        self.assertEqual([r.get("strike") for r in st["rows"]], [25900, 25950, 25950, None])


if __name__ == "__main__":
    unittest.main()
