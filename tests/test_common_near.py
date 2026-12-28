"""Decision 73: Near common price (common_near.py, Engine.common_near_tick, common_float.py)."""
import asyncio
import os
import sys
import unittest
from datetime import datetime
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import bs_calc as bs  # noqa: E402
import common_float  # noqa: E402
import common_near as cn  # noqa: E402
import config  # noqa: E402
import engine as engine_mod  # noqa: E402
import market_utils  # noqa: E402
import page_memory  # noqa: E402
import settings_store  # noqa: E402

EXPIRY = "2026-12-15"
SPOT = 25936.0


def at(h, m, s=0, day=(2026, 12, 10)):
    return market_utils.IST.localize(datetime(*day, h, m, s))


def chain(now, sigma=0.14):
    """A fake bs_market.snapshot: CE / PE LTPs priced with one volatility."""
    T = bs.years_to_expiry(now, EXPIRY)
    r = config.BS_RISK_FREE_PCT / 100.0
    rows = {}
    for k in range(25600, 26301, 50):
        rows[k] = {o: {"ltp": round(bs.price(SPOT, k, T, r, sigma, o), 2)} for o in ("CE", "PE")}
    return {"spot": SPOT, "vix": 0.145, "rows": rows, "time": 0, "errors": []}


class SlotTest(unittest.TestCase):
    def test_slots(self):
        self.assertEqual(cn.slot_of(at(9, 20, 3)), at(9, 20))
        self.assertEqual(cn.slot_of(at(12, 47, 30)), None)            # 12:45 + 150 s: too late, skipped
        self.assertEqual(cn.slot_of(at(12, 46, 30)), at(12, 45))
        self.assertEqual(cn.slot_of(at(15, 30, 5)), at(15, 30))

    def test_outside(self):
        self.assertIsNone(cn.slot_of(at(9, 15, 5)))                    # first close is 09:20
        self.assertIsNone(cn.slot_of(at(15, 35, 5)))
        self.assertIsNone(cn.slot_of(at(9, 25, 5, (2026, 12, 12))))    # Saturday


class LegsTest(unittest.TestCase):
    def setUp(self):
        self.rows = cn.build_rows(chain(at(10, 0)), EXPIRY, at(10, 0))

    def test_rows_atm_pm5(self):
        self.assertEqual(len(self.rows), 11)
        self.assertEqual(self.rows[5]["strike"], 25950)
        self.assertTrue(all(r["common"] for r in self.rows))

    def test_near_with_closes_and_threshold(self):
        k = {r["strike"]: r for r in self.rows}
        c = k[26000]["common"]
        closes = {(26000, "CE"): c - 2.5, (26050, "PE"): k[26050]["common"] + 12}
        legs = cn.near_legs(self.rows, None, closes, pts=10)
        first = legs[0]
        self.assertEqual((first["strike"], first["opt"], first["src"]), (26000, "CE", "close"))
        self.assertAlmostEqual(first["diff"], -2.5)
        self.assertNotIn((26050, "PE"), [(x["strike"], x["opt"]) for x in legs])     # 12 > 10
        self.assertEqual(legs, sorted(legs, key=lambda x: abs(x["diff"])))
        self.assertIn((26050, "PE"), [(x["strike"], x["opt"]) for x in cn.near_legs(self.rows, None, closes, 15)])

    def test_frozen_common_used(self):
        frozen = {"rows": {26000: {"common": 150.0}}}
        legs = cn.near_legs(self.rows, frozen, {(26000, "CE"): 147.0}, pts=5)
        x = [leg for leg in legs if leg["strike"] == 26000 and leg["opt"] == "CE"][0]
        self.assertEqual((x["common"], x["diff"], x["frozen"]), (150.0, -3.0, True))

    def test_short(self):
        self.assertEqual(cn.short({"strike": 26000, "opt": "CE", "close": 189.5, "common": 192.0, "diff": -2.5}),
                         "26000CE 189.50 vs 192.00 (-2.50)")


class FakeClient:
    def __init__(self, snap):
        self.snap = snap
        self.calls = 0

    def fetch_option_expiries(self, _key):
        return [EXPIRY, "2026-12-22"], None

    def fetch_option_chain(self, _key, _expiry):
        self.calls += 1
        rows = [{"strike_price": k, "underlying_spot_price": SPOT,
                 "call_options": {"market_data": {"ltp": v["CE"]["ltp"]}},
                 "put_options": {"market_data": {"ltp": v["PE"]["ltp"]}}} for k, v in self.snap["rows"].items()]
        return rows, None

    def fetch_ltp(self, _keys):
        return {config.NIFTY_INDEX_KEY: SPOT, "NSE_INDEX|India VIX": 14.5}, None


class EndsMatchTest(unittest.TestCase):
    def rows(self, lo, hi):
        return [{"strike": 25300, "common": 150.0}, {"strike": 25050, "common": lo}, {"strike": 25550, "common": hi}]

    def test_match_and_no_match(self):
        e = cn.ends_match(self.rows(112.71, 114.96))
        self.assertEqual((e["lo"], e["hi"], e["match"]), (25050, 25550, False))
        self.assertTrue(cn.ends_match(self.rows(112.71, 112.95))["match"])

    def test_frozen_wins_and_missing(self):
        fr = {"rows": {25050: {"common": 113.2}}}
        self.assertTrue(cn.ends_match(self.rows(112.71, 113.5), fr)["match"])
        self.assertIsNone(cn.ends_match(self.rows(None, 113.5)))

    def test_panel_shows_it(self):
        atm = {"strike": 25300, "ce": 100.0, "pe": 90.0, "common": 150.0}
        st = {"slot": at(10, 5), "legs": [], "ends": cn.ends_match(self.rows(112.71, 114.96)), "atm": atm}
        html = common_float.table_html(st)
        self.assertIn("No match", html)
        self.assertIn("112 vs 114", html)
        self.assertIn("MATCH", common_float.table_html(
            {"slot": at(10, 5), "ends": cn.ends_match(self.rows(112.71, 112.95)), "atm": atm}))


class EngineTickTest(unittest.TestCase):
    def make(self):
        e = engine_mod.Engine.__new__(engine_mod.Engine)
        e.connected = True
        e.client = FakeClient(chain(at(10, 5)))
        e.cnear, e._cnear_busy = {"slot": None, "legs": []}, False
        e.versions = {"cnear": 0}
        e.logs, e.toasts = [], []
        e.log = e.logs.append
        e.notify = lambda msg, *a: e.toasts.append(msg)
        return e

    def run_at(self, e, now, closes=None):
        async def io_bound(fn, *a):
            return fn(*a)
        engine_mod.bs_market._expiry_cache.update(t=0, list=None)
        with mock.patch.object(engine_mod.run, "io_bound", io_bound), \
                mock.patch.object(engine_mod, "_now", lambda: now), \
                mock.patch.object(engine_mod.Engine, "active", lambda s: ["NIFTY"]), \
                mock.patch.object(engine_mod.Engine, "_feed_close",
                                  lambda s, n, k, o, end: (closes or {}).get((k, o))):
            asyncio.run(e.common_near_tick())

    def test_tick_once_per_slot(self):
        page_memory.clear(engine_mod.COMMON_FREEZE_MEM)
        e = self.make()
        rows = cn.build_rows(chain(at(10, 5)), EXPIRY, at(10, 5, 4))
        c = {r["strike"]: r["common"] for r in rows}[26000]
        self.run_at(e, at(10, 5, 1))                                  # within the 3 s delay: nothing yet
        self.assertEqual(e.client.calls, 0)
        with mock.patch.object(config, "ALERTS_PAUSED", False), mock.patch.object(config, "COMMON_NEAR_ALERTS", True):
            self.run_at(e, at(10, 5, 4), {(26000, "CE"): c + 1.0})
            self.run_at(e, at(10, 5, 9), {(26000, "CE"): c + 1.0})    # same slot: not again
        self.assertEqual(e.client.calls, 1)
        self.assertEqual(e.cnear["slot"], at(10, 5))
        leg = e.cnear["legs"][0]
        self.assertEqual((leg["strike"], leg["opt"], leg["src"]), (26000, "CE", "close"))
        self.assertAlmostEqual(leg["diff"], 1.0, places=1)
        self.assertTrue(any(line.startswith("Near common price 10:05") for line in e.logs))
        self.assertEqual(len(e.toasts), 1)
        self.assertEqual(e.versions["cnear"], 1)

    def test_paused_alerts_and_frozen(self):
        e = self.make()
        page_memory.store(engine_mod.COMMON_FREEZE_MEM)["snap"] = {
            "date": "2026-12-10", "expiry": EXPIRY, "time": "09:40:00", "rows": {26000: {"common": 400.0}}}
        try:
            with mock.patch.object(config, "ALERTS_PAUSED", True):
                self.run_at(e, at(10, 5, 4), {(26000, "PE"): 405.0})
        finally:
            page_memory.clear(engine_mod.COMMON_FREEZE_MEM)
        self.assertEqual(e.cnear["frozen"], "09:40:00")
        self.assertIn((26000, "PE", 400.0), [(x["strike"], x["opt"], x["common"]) for x in e.cnear["legs"]])
        self.assertEqual(e.toasts, [])
        self.assertTrue(any("alerts paused" in line for line in e.logs))

    def test_alerts_off_by_default(self):
        """Decision 76: Near alerts OFF (the default) = the legs and the Log line, no toast."""
        page_memory.clear(engine_mod.COMMON_FREEZE_MEM)
        self.assertIn("\nCOMMON_NEAR_ALERTS = False\n", open(config.__file__, encoding="utf-8").read())
        e = self.make()
        rows = cn.build_rows(chain(at(10, 5)), EXPIRY, at(10, 5, 4))
        c = {r["strike"]: r["common"] for r in rows}[26000]
        with mock.patch.object(config, "ALERTS_PAUSED", False), mock.patch.object(config, "COMMON_NEAR_ALERTS", False):
            self.run_at(e, at(10, 5, 4), {(26000, "CE"): c + 1.0})
        self.assertTrue(e.cnear["legs"])
        self.assertEqual(e.toasts, [])
        self.assertTrue(any(line.startswith("Near common price 10:05") for line in e.logs))
        self.assertTrue(any("Alerts OFF on Common price" in line for line in e.logs))

    def test_not_connected(self):
        e = self.make()
        e.connected = False
        self.run_at(e, at(10, 5, 4))
        self.assertIsNone(e.cnear["slot"])


class PanelTest(unittest.TestCase):
    def test_html(self):
        self.assertIn("Checks at each 5-min close", common_float.table_html({}))
        self.assertIn("No common price", common_float.table_html({"slot": at(10, 5), "legs": []}))
        ends = {"lo": 24950, "hi": 25450, "lo_price": 98.93, "hi_price": 92.43, "match": False}
        atm = {"strike": 25200, "ce": 103.05, "pe": 79.95, "common": 91.22}
        h = common_float.table_html({"slot": at(10, 5), "pts": 10, "legs": [{"strike": 26000}], "ends": ends,
                                     "atm": atm})
        self.assertIn("25200CE", h)
        self.assertIn("25200PE", h)
        self.assertIn("103.05", h)
        self.assertIn("79.95", h)
        self.assertIn("<td>25200CE</td><td class=\"n\">103.05</td><td class=\"n\">98.93</td>", h)   # CE: ATM-5's common
        self.assertIn("<td>25200PE</td><td class=\"n\">79.95</td><td class=\"n\">92.43</td>", h)    # PE: ATM+5's
        self.assertNotIn("91.22", h)                                    # ... not the ATM strike's own
        self.assertIn("No match", h)
        self.assertIn("(98 vs 92)", h)
        self.assertNotIn("Diff", h)

    def test_atm_row(self):
        rows = [{"strike": 25150, "common": 90.0}, {"strike": 25200, "atm": True, "ce": 103.05, "pe": 79.95,
                                                    "common": 91.22}]
        self.assertEqual(cn.atm_row(rows)["common"], 91.22)
        fr = {"rows": {25200: {"common": 92.0}}}
        self.assertEqual(cn.atm_row(rows, fr)["common"], 92.0)
        self.assertIsNone(cn.atm_row(rows[:1]))


class SettingTest(unittest.TestCase):
    def test_saved(self):
        old = config.COMMON_NEAR_PTS
        e = engine_mod.Engine.__new__(engine_mod.Engine)
        e.log = lambda *_: None
        try:
            with mock.patch.object(settings_store, "save", lambda: "Settings saved."):
                self.assertIn("±7.5", e.set_common_near_pts(7.5))
                self.assertEqual(config.COMMON_NEAR_PTS, 7.5)
                self.assertIn("at most 500", e.set_common_near_pts(0))
                self.assertEqual(config.COMMON_NEAR_PTS, 7.5)
        finally:
            config.COMMON_NEAR_PTS = old


if __name__ == "__main__":
    unittest.main()
