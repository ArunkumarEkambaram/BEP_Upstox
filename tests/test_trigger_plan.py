"""Strike calculator 'Trigger → Target plan' (decision 82): bs_calc.hit_chance, median_hit_years, trigger_plan."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import bs_calc as bs  # noqa: E402

YEAR_MIN = bs.TRADING_DAYS * bs.SESSION_MINUTES
T0 = 705 / YEAR_MIN                     # Monday 10:00 -> Tuesday 15:30 expiry, trading time
SIG = {bs.CE: 0.13, bs.PE: 0.13}


class HitChanceTest(unittest.TestCase):
    def test_edges(self):
        self.assertEqual(bs.hit_chance(25690, 0, 0.01, 0.13), 1.0)
        self.assertEqual(bs.hit_chance(25690, 140, 0.0, 0.13), 0.0)
        self.assertEqual(bs.hit_chance(25690, 140, 0.01, 0.0), 0.0)

    def test_median_is_fifty_percent_both_ways(self):
        t = bs.median_hit_years(25690, 140, 0.13)
        self.assertAlmostEqual(bs.hit_chance(25690, 140, t, 0.13), 0.5, 9)
        self.assertAlmostEqual(bs.hit_chance(25690, -140, t, 0.13), 0.5, 9)

    def test_140_points_at_13_percent(self):
        # the 11 Dec chat example: 25,690 -> 25,830 at IV 13 %, trading time
        self.assertAlmostEqual(bs.hit_chance(25690, 140, 60 / YEAR_MIN, 0.13), 0.10, 2)
        self.assertAlmostEqual(bs.hit_chance(25690, 140, 120 / YEAR_MIN, 0.13), 0.24, 2)
        self.assertAlmostEqual(bs.median_hit_years(25690, 140, 0.13) * YEAR_MIN, 365, 0)

    def test_more_time_more_chance(self):
        a = [bs.hit_chance(25690, 140, m / YEAR_MIN, 0.13) for m in (15, 60, 240, 705)]
        self.assertEqual(a, sorted(a))


class TriggerPlanTest(unittest.TestCase):
    def plan(self, trig=25690, tgt=25830, dts=(0.0, 60 / YEAR_MIN, 330 / YEAR_MIN)):
        return bs.trigger_plan(25672, trig, tgt, 25700, T0, 0.0, SIG, list(dts), 0.0, 0.13)

    def test_chat_example(self):
        p = self.plan()
        self.assertEqual((p["up"], p["win"], p["lose"]), (True, bs.CE, bs.PE))
        self.assertAlmostEqual(p["now"][bs.CE], 101.6, 1)
        self.assertAlmostEqual(p["now"][bs.PE], 129.6, 1)
        self.assertAlmostEqual(p["trigger"][bs.CE], 110.2, 1)
        self.assertAlmostEqual(p["trigger"][bs.PE], 120.2, 1)
        fast, hour, late = p["rows"]
        self.assertAlmostEqual(fast[bs.CE]["price"], 191.9, 1)
        self.assertAlmostEqual(fast[bs.PE]["price"], 61.9, 1)
        self.assertAlmostEqual(hour[bs.CE]["price"], 187.4, 1)
        self.assertAlmostEqual(late[bs.PE]["price"], 34.7, 1)
        self.assertEqual(fast["chance"], 0.0)
        self.assertAlmostEqual(hour["chance"], 0.10, 2)

    def test_parity_and_equal_decay_at_rate_0(self):
        for row in self.plan()["rows"]:
            self.assertAlmostEqual(row[bs.CE]["price"] - row[bs.PE]["price"], 25830 - 25700, 6)
            self.assertAlmostEqual(row[bs.CE]["decay"], row[bs.PE]["decay"], 6)
            self.assertLessEqual(row[bs.CE]["decay"], 0.0)

    def test_later_is_cheaper(self):
        rows = self.plan(dts=(0.0, 30 / YEAR_MIN, 120 / YEAR_MIN, 600 / YEAR_MIN))["rows"]
        for o in (bs.CE, bs.PE):
            prices = [r[o]["price"] for r in rows]
            self.assertEqual(prices, sorted(prices, reverse=True))

    def test_down_move_buys_the_pe(self):
        p = self.plan(trig=25650, tgt=25500)
        self.assertEqual((p["up"], p["win"], p["lose"]), (False, bs.PE, bs.CE))
        self.assertGreater(p["rows"][0][bs.PE]["price"], p["trigger"][bs.PE])
        self.assertLess(p["rows"][0][bs.CE]["price"], p["trigger"][bs.CE])

    def test_hit_sigma_defaults_to_the_gaining_leg(self):
        p = bs.trigger_plan(25672, 25690, 25830, 25700, T0, 0.0, {bs.CE: 0.20, bs.PE: 0.13}, [60 / YEAR_MIN])
        self.assertAlmostEqual(p["rows"][0]["chance"], bs.hit_chance(25690, 140, 60 / YEAR_MIN, 0.20), 12)

    def test_chance_on_market_time(self):
        # prices on the page's time (dt), the chance on market minutes (hit_ts): a weekend adds no chance
        p = bs.trigger_plan(25672, 25690, 25830, 25700, T0, 0.0, SIG, [2.5 / 365], 0.0, 0.13, [0.0])
        self.assertEqual(p["rows"][0]["chance"], 0.0)
        self.assertLess(p["rows"][0][bs.CE]["decay"], 0.0)


class PageStrikeTest(unittest.TestCase):
    """Decision 83: one strike for the whole Strike calculator."""

    def test_order_box_trigger_atm(self):
        import bs_pages
        S = 25922
        self.assertEqual(bs_pages.page_strike({"strike": 25800, "trigger": 26007}, S), (25800, "box"))
        self.assertEqual(bs_pages.page_strike({"strike": None, "trigger": 26007}, S), (26000, "trigger"))
        self.assertEqual(bs_pages.page_strike({"strike": None, "trigger": 26030}, S), (26050, "trigger"))
        self.assertEqual(bs_pages.page_strike({"strike": None, "trigger": None}, S), (25900, "atm"))

    def test_half_typed_trigger_falls_back_to_atm(self):
        import bs_pages
        self.assertEqual(bs_pages.page_strike({"strike": None, "trigger": 26}, 25922), (25900, "atm"))


if __name__ == "__main__":
    unittest.main()
