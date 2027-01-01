"""Decision 104: Target on another strike (exit when that strike's live price touches the level)."""
import asyncio
import json
import os
import sys
import unittest
from datetime import datetime
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import engine as engine_mod  # noqa: E402
import exit_rules  # noqa: E402
import market_feed  # noqa: E402
import market_utils  # noqa: E402

IST = market_utils.IST
REF = {"strike": 25500, "opt": "PE"}


class RuleTest(unittest.TestCase):
    def test_form_rule_and_describe(self):
        r = exit_rules.form_rule("tgt", "OTHERTOUCH", 60, REF, "above")
        self.assertEqual((r["kind"], r["type"], r["value"], r["dir"], exit_rules.ref_of(r)),
                         ("tgt", "TOUCH", 60.0, "above", (25500, "PE")))
        self.assertIn("25500PE touches 60", exit_rules.describe(r))
        self.assertEqual(exit_rules.form_rule("tgt", "OTHERTOUCH", 60, REF, "below")["dir"], "below")
        self.assertEqual(exit_rules.parse(json.dumps(r))["type"], "TOUCH")     # survives the orders file

    def test_bad_input(self):
        for bad in (None, {"strike": 0, "opt": "PE"}, {"strike": 25500, "opt": "XX"}):
            with self.assertRaises(ValueError):
                exit_rules.form_rule("tgt", "OTHERTOUCH", 60, bad)
        with self.assertRaises(ValueError):
            exit_rules.form_rule("tgt", "OTHERTOUCH", 0, REF)
        with self.assertRaises(ValueError):
            exit_rules.form_rule("sl", "OTHERTOUCH", 60, REF)
        self.assertIn("OTHERTOUCH", exit_rules.FORM_TGT)
        self.assertNotIn("OTHERTOUCH", exit_rules.FORM_SL)

    def test_touch_hit(self):
        up = exit_rules.form_rule("tgt", "OTHERTOUCH", 60, REF, "above")
        dn = exit_rules.form_rule("tgt", "OTHERTOUCH", 60, REF, "below")
        self.assertFalse(exit_rules.touch_hit(up, 59.95))
        self.assertTrue(exit_rules.touch_hit(up, 60))
        self.assertTrue(exit_rules.touch_hit(up, 61))
        self.assertFalse(exit_rules.touch_hit(dn, 60.05))
        self.assertTrue(exit_rules.touch_hit(dn, 60))
        self.assertFalse(exit_rules.touch_hit(up, None))
        self.assertFalse(exit_rules.touch_hit(exit_rules.make_rule("tgt", "CANDLE", 60, 5), 99))

    def test_candle_evaluate_ignores_touch(self):
        rule = exit_rules.form_rule("tgt", "OTHERTOUCH", 60, REF)
        now = IST.localize(datetime(2026, 12, 31, 10, 0))
        c = [["2026-12-31T09:20:00+05:30", 100, 200, 90, 150, 0]]
        self.assertIsNone(exit_rules.evaluate(80, "09:15:30", c, [rule], now, eod=False))


class EngineTest(unittest.TestCase):
    def _engine(self, rule):
        e = engine_mod.Engine.__new__(engine_mod.Engine)
        bk = {"mode": "dry", "fill": 80.0, "fill_time": "10:00:00", "fill_qty": 65, "closed": "", "exit_req": "",
              "ik": "NSE_FO|1", "plan": {}}
        e.order_log = [{"id": 0, "index": "NIFTY", "strike": 25500, "opt": "CE", "status": "DRY RUN", "ik": "NSE_FO|1",
                        "time": "10:00:00", "bk": json.dumps(bk), "c_tgt": json.dumps(rule)}]
        e.connected, e.monitors = True, {}
        e.logs, e.exits = [], []
        e.log = e.logs.append
        e.feed = market_feed.MarketFeed(e.log)
        e.notify = lambda *a, **k: None
        e.bump = lambda *a: None
        e._rewrite_orders_file = lambda: None
        e._request_exit = lambda r, reason: e.exits.append(reason) or True
        e.option_ltp = {("NIFTY", 25500, "CE"): 75.0}
        e.option_ik = {("NIFTY", 25500, "PE"): "NSE_FO|2"}
        return e

    def _run(self, e):
        with mock.patch.object(engine_mod.positions, "is_open", lambda st: True), \
                mock.patch.object(engine_mod, "_now", lambda: IST.localize(datetime(2026, 12, 31, 10, 30))):
            asyncio.run(e.check_ref_touch())

    def test_exits_when_the_other_strike_touches(self):
        e = self._engine(exit_rules.form_rule("tgt", "OTHERTOUCH", 60, REF, "above"))
        e.option_ltp[("NIFTY", 25500, "PE")] = 59.9
        self._run(e)
        self.assertEqual(e.exits, [])
        e.option_ltp[("NIFTY", 25500, "PE")] = 60.0
        self._run(e)
        self.assertEqual(len(e.exits), 1)
        self.assertIn("Target on 25500PE", e.exits[0])
        self.assertIn("EXIT REQUESTED", e.order_log[0]["c_done"])
        self._run(e)                                            # once only
        self.assertEqual(len(e.exits), 1)

    def test_below_direction_and_no_price(self):
        e = self._engine(exit_rules.form_rule("tgt", "OTHERTOUCH", 60, REF, "below"))
        self._run(e)                                            # no price for the other strike: no exit, one Log line
        self._run(e)
        self.assertEqual(e.exits, [])
        self.assertEqual(len([x for x in e.logs if "no live price" in x]), 1)
        e.option_ltp[("NIFTY", 25500, "PE")] = 61
        self._run(e)
        self.assertEqual(e.exits, [])
        e.option_ltp[("NIFTY", 25500, "PE")] = 59
        self._run(e)
        self.assertEqual(len(e.exits), 1)

    def test_feed_price_wins_and_touch_key(self):
        e = self._engine(exit_rules.form_rule("tgt", "OTHERTOUCH", 60, REF, "above"))
        self.assertEqual(e._touch_key(e.order_log[0]), ("NIFTY", 25500, "PE"))
        t = [1000.0]
        e.feed = market_feed.MarketFeed(e.log, clock=lambda: t[0])
        e.feed.connected, e.feed.last_msg = True, t[0]
        e.option_ltp[("NIFTY", 25500, "PE")] = 50.0             # old 2 s price
        e.feed.store.add("NSE_FO|2", 61.0, int(t[0] * 1000), t[0])
        with mock.patch.object(engine_mod.positions, "is_open", lambda st: True):
            self.assertTrue(e._touch_due(e.order_log[0]))

    def test_close_above_target_waits_for_a_candle_close(self):       # decision 115
        import market_feed as mf
        e = self._engine(exit_rules.form_rule("tgt", "OTHERTOUCH", 60, REF, "close_above", 5))
        e.option_ltp[("NIFTY", 25500, "PE")] = 75.0                   # the price above the level alone: no exit
        t = IST.localize(datetime(2026, 12, 31, 10, 2))
        def run(when):
            with mock.patch.object(engine_mod.positions, "is_open", lambda st: True), \
                    mock.patch.object(engine_mod, "_now", lambda: when):
                asyncio.run(e.check_ref_touch())
        run(t)                                                        # first look: remembers the open candle
        self.assertEqual(e.exits, [])
        b = IST.localize(datetime(2026, 12, 31, 10, 5)).timestamp()
        e.feed = mf.MarketFeed(e.log, clock=lambda: b + 5)
        e.feed.connected, e.feed.last_msg = True, b + 5
        e.feed.store.add("NSE_FO|2", 70.0, int((b - 400) * 1000), b - 400)
        e.feed.store.add("NSE_FO|2", 61.0, int((b - 3) * 1000), b - 3)
        e.feed.store.add("NSE_FO|2", 1.0, int((b + 2) * 1000), b + 2)
        run(IST.localize(datetime(2026, 12, 31, 10, 5, 6)))
        self.assertEqual(len(e.exits), 1)
        self.assertIn("close 61", e.exits[0])

    def test_other_orders_untouched(self):
        e = self._engine(exit_rules.make_rule("tgt", "CANDLE", 90, 5))
        self.assertIsNone(e._touch_key(e.order_log[0]))
        self._run(e)
        self.assertEqual(e.exits, [])

    def test_placing_keeps_it_app_watched(self):
        rule = exit_rules.form_rule("tgt", "OTHERTOUCH", 60, REF)
        e = engine_mod.Engine.__new__(engine_mod.Engine)
        sig = {"index": "NIFTY", "kind": "manual", "app_rules": {"c_tgt": json.dumps(rule)},
               "params": {"trail": False, "tgt": 50, "tgt_type": "POINT", "is_tgt": False}}
        self.assertIsNone(e._order_plan(sig)["tgt"])            # no app / exchange price target of its own


if __name__ == "__main__":
    unittest.main()
