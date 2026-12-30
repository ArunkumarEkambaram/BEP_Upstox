"""Sniper Levels (decision 98): the level formula, the strikes used, the panel rows."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import near_bep  # noqa: E402
import sniper  # noqa: E402
import sniper_float  # noqa: E402


class SniperTest(unittest.TestCase):
    def test_level_and_strikes(self):
        self.assertEqual(sniper.legs_for(25300, 50), (25400, 25200))
        self.assertEqual(sniper.level(100.0, 50.5), 75.25)
        self.assertIsNone(sniper.level(None, 5))

    def test_get_level_uses_offset_strikes(self):
        calls = []

        class C:
            def fetch_previous_day_close(self, ik):
                calls.append(ik)
                return {"c400": 120.0, "p200": 80.0}.get(ik), None
        import market_utils
        old = market_utils.option_instrument_keys
        market_utils.option_instrument_keys = lambda c, e, u=None: (
            {25400: {"CE": "c400"}, 25200: {"PE": "p200"}}, None)
        try:
            self.assertEqual(sniper.get_level(C(), "2026-12-30", 25300, 50, "NIFTY"), 100.0)
            self.assertEqual(calls, ["c400", "p200"])
            sniper.get_level(C(), "2026-12-30", 25300, 50, "NIFTY")
            self.assertEqual(len(calls), 2)                       # cached for the day
        finally:
            market_utils.option_instrument_keys = old

    def test_rows_like_near_bep(self):
        legs = [{"strike": 25300, "opt": "CE", "ltp": 105.0, "bep": 100.0},
                {"strike": 25350, "opt": "CE", "ltp": 70.0, "bep": 90.0},
                {"strike": 25300, "opt": "PE", "ltp": 60.0, "bep": 80.0}]
        picked = near_bep.pick(legs)
        rows = [{**picked[s], "side": s[1]} if picked[s] else {"opt": s[0], "side": s[1]} for s in near_bep.SLOTS]
        m = sniper_float.mini_rows({"rows": rows})
        self.assertEqual((m[0]["opt"], m[0]["diff"], m[0]["near"], m[0]["level"]), ("25300CE", "+5.00", True, "100.00"))
        self.assertEqual((m[1]["opt"], m[1]["up"], m[1]["near"]), ("25350CE", False, False))
        self.assertTrue(m[2]["empty"])
        html = sniper_float.table_html(m)
        self.assertNotIn("onclick", html)
        self.assertIn("25300CE", html)
        self.assertIn("Waiting", sniper_float.table_html([]))


if __name__ == "__main__":
    unittest.main()
