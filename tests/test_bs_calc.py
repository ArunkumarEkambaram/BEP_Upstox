"""Unit tests for the Black-Scholes pages: bs_calc.py (math) and bs_market.py (Upstox option-chain parsing).
No network. Expected values are the ones worked out with the user (29 Nov 2026)."""
import os
import sys
import unittest
from datetime import date, datetime

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import bs_calc as bs     # noqa: E402
import bs_market         # noqa: E402

R = 0.058846
VIX = 0.1655
T2 = 2 / 365


class TestPrice(unittest.TestCase):
    def test_textbook_example(self):
        # S 100, K 110, 1 y, r 5 %, sigma 20 %: d1 -0.1266, d2 -0.3266, call 6.04
        d1, d2 = bs.d1_d2(100, 110, 1, 0.05, 0.2)
        self.assertAlmostEqual(d1, -0.12655, places=4)
        self.assertAlmostEqual(d2, -0.32655, places=4)
        self.assertAlmostEqual(bs.price(100, 110, 1, 0.05, 0.2, bs.CE), 6.040, places=2)

    def test_nifty_25600_two_days(self):
        # NIFTY 25607, 25600 CE / PE, 2 days, India VIX 16.55 %, r 5.88 %: CE ~132.89, PE ~117.63
        self.assertAlmostEqual(bs.price(25607, 25600, T2, R, VIX, bs.CE), 132.89, places=1)
        self.assertAlmostEqual(bs.price(25607, 25600, T2, R, VIX, bs.PE), 117.63, places=1)

    def test_put_call_parity(self):
        S, K, T, r, s = 25607, 25700, 7 / 365, 0.065, 0.14
        c, p = bs.price(S, K, T, r, s, bs.CE), bs.price(S, K, T, r, s, bs.PE)
        self.assertAlmostEqual(c - p, S - K * 2.718281828459045 ** (-r * T), places=6)

    def test_zero_vol_is_intrinsic(self):
        self.assertAlmostEqual(bs.price(25700, 25600, 0, R, 0.2, bs.CE), 100.0)
        self.assertEqual(bs.price(25500, 25600, 0, R, 0.2, bs.CE), 0.0)
        self.assertAlmostEqual(bs.price(25500, 25600, 0, R, 0.2, bs.PE), 100.0)


class TestGreeks(unittest.TestCase):
    def test_25600_values(self):
        g = bs.greeks(25607, 25600, T2, R, VIX, bs.CE)
        self.assertAlmostEqual(g["d1"], 0.0548, places=3)
        self.assertAlmostEqual(g["d2"], 0.0425, places=3)
        self.assertAlmostEqual(g["delta"], 0.522, places=3)
        self.assertAlmostEqual(g["prob_itm"], 0.517, places=3)
        self.assertAlmostEqual(g["gamma"], 0.00127, places=5)
        self.assertAlmostEqual(g["vega"], 7.55, delta=0.05)
        self.assertLess(g["theta"], -30)                   # about -38 to -39 a day near expiry
        p = bs.greeks(25607, 25600, T2, R, VIX, bs.PE)
        self.assertAlmostEqual(p["delta"], g["delta"] - 1, places=9)
        self.assertAlmostEqual(p["prob_itm"] + g["prob_itm"], 1.0, places=9)

    def test_theta_matches_one_day_of_decay(self):
        S, K, T, r, s = 25500, 25650, 7 / 365, 0.065, 0.15
        g = bs.greeks(S, K, T, r, s, bs.CE)
        decay = bs.price(S, K, T - 1 / 365, r, s, bs.CE) - bs.price(S, K, T, r, s, bs.CE)
        self.assertAlmostEqual(g["theta"], decay, delta=1.0)


class TestImpliedVol(unittest.TestCase):
    def test_round_trip(self):
        for o in (bs.CE, bs.PE):
            px = bs.price(25607, 25600, T2, R, 0.1655, o)
            self.assertAlmostEqual(bs.implied_vol(px, 25607, 25600, T2, R, o), 0.1655, places=5)

    def test_lecture_example(self):
        # $21.85 stock, $25 strike, 1 month, r 0.1 %, call $0.45 -> about 57 % IV
        self.assertAlmostEqual(bs.implied_vol(0.45, 21.85, 25, 1 / 12, 0.001, bs.CE), 0.572, places=2)

    def test_150_ltp_example(self):
        # futures-style example from the chat (F 25500 used as spot with r ~ 0): 150 -> ~15.4 %
        self.assertAlmostEqual(bs.implied_vol(150, 25500, 25650, 7 / 365, 0.0, bs.CE), 0.1536, places=2)

    def test_impossible_prices(self):
        self.assertIsNone(bs.implied_vol(50, 25700, 25600, T2, R, bs.CE))     # below intrinsic
        self.assertIsNone(bs.implied_vol(0, 25607, 25600, T2, R, bs.CE))
        self.assertIsNone(bs.implied_vol(None, 25607, 25600, T2, R, bs.CE))


class TestProbabilities(unittest.TestCase):
    def test_one_sd_and_bands(self):
        self.assertAlmostEqual(bs.one_sd_points(25607, T2, VIX), 313.7, places=0)
        b = bs.bands(25607, T2, R, VIX)
        self.assertEqual(round(b[0]["low"]), 25301)
        self.assertEqual(round(b[0]["high"]), 25929)
        self.assertAlmostEqual(b[0]["inside"], 0.6827, places=4)
        self.assertAlmostEqual(b[1]["inside"], 0.9545, places=4)

    def test_move_table(self):
        m = {r["move"]: r for r in bs.move_table(25607, T2, R, VIX)}
        self.assertAlmostEqual(m[300]["up"], 0.176, places=2)
        self.assertAlmostEqual(m[300]["down"], 0.163, places=2)
        self.assertAlmostEqual(m[100]["within"], 0.25, places=2)

    def test_breakeven_and_chance_of_profit(self):
        self.assertEqual(bs.breakeven(25600, 132.89, bs.CE), 25732.89)
        self.assertEqual(bs.breakeven(25600, 117.63, bs.PE), 25482.37)
        self.assertAlmostEqual(bs.chance_of_profit(25607, 25600, 132.89, T2, R, VIX, bs.CE), 0.352, places=2)
        self.assertAlmostEqual(bs.chance_of_profit(25607, 25600, 117.63, T2, R, VIX, bs.PE), 0.338, places=2)

    def test_view_stats(self):
        # view: NIFTY ends near 25,800 -> CE profit chance ~58 %, expected CE value ~252, PE ~50
        ce = bs.view_stats(25800, 25607, 25600, 132.89, T2, VIX, bs.CE)
        pe = bs.view_stats(25800, 25607, 25600, 117.63, T2, VIX, bs.PE)
        self.assertAlmostEqual(ce["prob_profit"], 0.58, places=1)
        self.assertAlmostEqual(ce["ev"], 251.6, delta=1)
        self.assertAlmostEqual(pe["ev"], 49.6, delta=1)
        self.assertGreater(ce["edge"], 100)
        self.assertLess(pe["edge"], -60)


class TestTime(unittest.TestCase):
    def test_years_to_expiry(self):
        T = bs.years_to_expiry(datetime(2026, 11, 29, 15, 30), "2026-12-01")
        self.assertAlmostEqual(T, 2 / 365, places=9)
        self.assertAlmostEqual(bs.years_to_expiry(datetime(2026, 12, 1, 9, 30), date(2026, 12, 1)),
                               6 / (365 * 24), places=9)

    def test_after_expiry_is_clamped(self):
        self.assertEqual(bs.years_to_expiry(datetime(2026, 12, 2, 10, 0), "2026-12-01"), bs.MIN_T)


class FakeClient:
    def __init__(self):
        self.chain = [
            {"strike_price": 25600.0, "underlying_spot_price": 25607.0,
             "call_options": {"market_data": {"ltp": 140.5, "oi": 1000},
                              "option_greeks": {"iv": 17.2, "delta": 0.52, "gamma": 0.0013, "theta": -38.0,
                                                "vega": 7.5, "pop": 35.0}},
             "put_options": {"market_data": {"ltp": 120.0}, "option_greeks": {"iv": 18.1, "delta": -0.48}}},
            {"strike_price": 25650.0, "call_options": {}, "put_options": None},
        ]

    def fetch_option_chain(self, key, expiry):
        return self.chain, None

    def fetch_ltp(self, keys):
        return {"NSE_INDEX|Nifty 50": 25610.5, "NSE_INDEX|India VIX": 16.55}, None

    def fetch_option_expiries(self, key):
        return ["2026-12-01", "2026-12-08"], None


class TestMarket(unittest.TestCase):
    def test_snapshot(self):
        snap = bs_market.snapshot(FakeClient(), "2026-12-01")
        self.assertEqual(snap["spot"], 25610.5)
        self.assertAlmostEqual(snap["vix"], 0.1655)
        ce = snap["rows"][25600]["CE"]
        self.assertEqual(ce["ltp"], 140.5)
        self.assertAlmostEqual(ce["iv"], 0.172)
        self.assertAlmostEqual(ce["pop"], 0.35)
        self.assertIsNone(snap["rows"][25650]["PE"]["ltp"])
        self.assertEqual(snap["errors"], [])

    def test_spot_falls_back_to_chain(self):
        c = FakeClient()
        c.fetch_ltp = lambda keys: (None, "HTTP 401")
        snap = bs_market.snapshot(c, "2026-12-01")
        self.assertEqual(snap["spot"], 25607.0)
        self.assertIsNone(snap["vix"])
        self.assertTrue(snap["errors"])

    def test_expiries(self):
        lst, err = bs_market.expiries(FakeClient(), force=True)
        self.assertEqual(lst[0], "2026-12-01")
        self.assertIsNone(err)


if __name__ == "__main__":
    unittest.main()
