"""Decision 95: SL on another strike (exit when that option's 3 / 5 min candle closes above the level)."""
import os
import sys
import unittest
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import exit_rules  # noqa: E402
import market_utils  # noqa: E402

DAY = "2026-12-28"


def candles(closes, start_min=15 * 60 + 15 + 5):
    """1-minute candles (from 09:20) with the given closes."""
    out = []
    for i, c in enumerate(closes):
        m = start_min - (15 * 60 + 15) + 9 * 60 + 15 + i
        out.append([f"{DAY}T{m // 60:02d}:{m % 60:02d}:00+05:30", c, c, c, c, 0])
    return out


class OtherStrikeRuleTest(unittest.TestCase):
    def rule(self, level=80, tf=5):
        return exit_rules.form_rule("sl", f"OTHER{tf}", level, {"strike": 25500, "opt": "PE"})

    def test_form_rule(self):
        r = self.rule()
        self.assertEqual((r["type"], r["tf"], r["value"], exit_rules.ref_of(r)), ("CANDLE", 5, 80.0, (25500, "PE")))
        self.assertIn("25500PE 5m candle close above 80", exit_rules.describe(r))
        for bad in (None, {"strike": 0, "opt": "PE"}, {"strike": 25500, "opt": "XX"}):
            with self.assertRaises(ValueError):
                exit_rules.form_rule("sl", "OTHER5", 80, bad)
        with self.assertRaises(ValueError):
            exit_rules.form_rule("tgt", "OTHER5", 80, {"strike": 25500, "opt": "PE"})
        self.assertNotIn("OTHER3", exit_rules.FORM_TGT)

    def run_eval(self, own, ref, rule):
        now = market_utils.IST.localize(datetime(2026, 12, 28, 10, 0))
        return exit_rules.evaluate(80, "09:15:30", candles(own), [rule], now, eod=False,
                                   ref_candles={(25500, "PE"): candles(ref)})

    def test_exits_when_other_strike_closes_above(self):
        own = [70] * 15                                # own price far below entry: the own price must not exit
        ref = [70] * 4 + [81] * 11                      # 09:24 close of the 5m bucket 09:20-09:25 is 81 > 80
        hit = self.run_eval(own, ref, self.rule())
        self.assertEqual(hit[1], "09:25")
        self.assertEqual(hit[0], 70)
        self.assertIn("25500PE", hit[2])

    def test_no_exit_at_or_below_level_or_mid_bucket(self):
        self.assertIsNone(self.run_eval([70] * 15, [80] * 15, self.rule()))            # equal is not above
        self.assertIsNone(self.run_eval([70] * 15, [70] * 2 + [90] + [70] * 12, self.rule()))  # high inside the bucket, close 70

    def test_own_price_alone_never_exits(self):
        self.assertIsNone(self.run_eval([10] * 15, [70] * 15, self.rule()))

    def test_no_ref_data_no_exit(self):
        now = market_utils.IST.localize(datetime(2026, 12, 28, 10, 0))
        self.assertIsNone(exit_rules.evaluate(80, "09:15:30", candles([10] * 15), [self.rule()], now, eod=False))

    def test_three_minute_bucket(self):
        hit = self.run_eval([70] * 15, [70] * 3 + [85] + [70] * 11, self.rule(tf=3))   # bucket 09:21-09:24 closes 85
        self.assertEqual(hit[1], "09:24")


class PlanTest(unittest.TestCase):
    def test_safety_sl_is_below_the_own_fill_and_trail_is_off(self):
        import json
        import engine as eng
        import positions
        e = eng.Engine.__new__(eng.Engine)
        rule = exit_rules.form_rule("sl", "OTHER5", 80, {"strike": 25500, "opt": "PE"})
        sig = {"index": "NIFTY", "kind": "manual", "app_rules": {"c_sl": json.dumps(rule)},
               "params": {"trail": False, "tgt": 50, "tgt_type": "POINT", "is_sl": False}}
        plan = e._order_plan(sig)
        self.assertIsNone(plan["c_lvl"])               # the level 80 is on the other strike: not the safety base
        self.assertTrue(plan["c_ref"])
        self.assertIsNone(plan["trail"])
        self.assertEqual(positions.sl_trigger(plan, 100.0), 100.0 - plan["max_sl"])


if __name__ == "__main__":
    unittest.main()
