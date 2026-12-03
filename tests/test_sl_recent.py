"""The most recent SL setting wins on a placed order (user, 1 Dec): manual SL -> trail ON (takes over from the
current exchange SL) -> trail OFF (back to the manual SL, even if lower) -> candle SL; a new SL ends the trail."""
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config  # noqa: E402
import engine as engine_mod  # noqa: E402
import exit_rules  # noqa: E402
import positions as P  # noqa: E402
from brokers import base as bk  # noqa: E402
from brokers.paper import PaperBroker  # noqa: E402

IK = "NSE_FO|1"


class Clock:
    t = 1000.0

    def __call__(self):
        return self.t


def setup():
    saved = config.BROKER_MODE
    config.BROKER_MODE = "dry"
    b = PaperBroker()
    clock = Clock()
    pm = P.PositionManager(b, sl_limit_gap=5, clock=clock)
    st = P.new_state("dry", "BEP-1", IK, 65, {"sl": {"type": "LTP", "value": 150.0}}, 163.55)
    pm.place_entry(st, bk.OrderRequest(IK, bk.BUY, 65, tag="BEP-1", ref_price=163.55), "14:24:21")
    pm.tick([(1, st, IK, 163.55)], "14:24:25")
    e = engine_mod.Engine.__new__(engine_mod.Engine)
    import collections
    e.versions = collections.defaultdict(int)
    e.log_lines = []
    e._rewrite_orders_file = lambda: None
    o = {"id": 11, "index": "NIFTY", "strike": 25750, "opt": "CE", "status": "DRY RUN", "_bk": st,
         "bk": json.dumps(st), "c_sl": ""}
    e.order_log = [o]
    return saved, b, pm, st, clock, e, o


def tick(pm, st, clock, ltp, t):
    clock.t += 5
    return pm.tick([(1, st, IK, ltp)], t)


class RecentSlTest(unittest.TestCase):
    def setUp(self):
        self.saved, self.b, self.pm, self.st, self.clock, self.e, self.o = setup()

    def tearDown(self):
        config.BROKER_MODE = self.saved

    def test_user_sequence(self):
        st, e, o = self.st, self.e, self.o
        self.assertEqual(st["sl_trg"], 150.0)                                   # 1. manual SL 150
        trail = {"on": True, "trigger": 20, "gap": 19, "point": 1}
        self.assertTrue(e.set_order_trail(11, trail))                          # 2. trail ON takes over
        self.assertIsNone(st["plan"]["sl"])
        self.assertIn("150", e.sl_source(o)["replaced"])
        tick(self.pm, st, self.clock, 175.0, "14:26:00")                        # below trigger: SL stays 150
        self.assertEqual(st["sl_trg"], 150.0)
        tick(self.pm, st, self.clock, 187.0, "14:27:00")                        # high 187 -> 168 (step 1 from fill)
        self.assertAlmostEqual(st["sl_trg"], 167.55)
        self.assertTrue(e.set_order_trail(11, {"on": False}))                  # 3. trail OFF: back to 150 (down)
        self.assertEqual(st["plan"]["sl"], {"type": "LTP", "value": 150.0})
        tick(self.pm, st, self.clock, 186.0, "14:28:00")
        self.assertEqual(st["sl_trg"], 150.0)
        self.assertIsNone(e.sl_source(o))
        rule = exit_rules.make_rule("sl", "CANDLE", 148, tf=5)               # 4. candle SL: app rule + SL-M
        self.assertTrue(e.set_order_custom(11, "sl", rule))
        tick(self.pm, st, self.clock, 186.0, "14:29:00")
        self.assertEqual(st["sl_trg"], 131.0)                                  # safety SL-M 148 - 17 (3 Dec)
        self.assertTrue(exit_rules.parse(o["c_sl"]))

    def test_new_sl_ends_the_trail(self):
        st, e = self.st, self.e
        e.set_order_trail(11, {"on": True, "trigger": 20, "gap": 19, "point": 1})
        tick(self.pm, st, self.clock, 187.0, "14:27:00")
        self.assertAlmostEqual(st["sl_trg"], 167.55)
        e.set_order_custom(11, "sl", exit_rules.make_rule("sl", "LTP", 160))
        self.assertIsNone(st["plan"]["trail"])
        tick(self.pm, st, self.clock, 190.0, "14:28:00")
        self.assertEqual(st["sl_trg"], 160.0)                                   # applies at once, even lower
        tick(self.pm, st, self.clock, 200.0, "14:29:00")
        self.assertEqual(st["sl_trg"], 160.0)                                   # no trail any more

    def test_trail_with_candle_sl_back(self):
        st, e, o = self.st, self.e, self.o
        e.set_order_custom(11, "sl", exit_rules.make_rule("sl", "CANDLE", 148, tf=5))
        tick(self.pm, st, self.clock, 165.0, "14:25:00")
        e.set_order_trail(11, {"on": True, "trigger": 20, "gap": 19, "point": 1})
        self.assertEqual(o["c_sl"], "")                                          # the candle rule stops
        e.set_order_trail(11, {"on": False})
        self.assertTrue(exit_rules.parse(o["c_sl"]))                             # and comes back
        self.assertTrue(st["plan"]["max_sl"])


class CandleSafetyTest(unittest.TestCase):
    """3 Dec (Sandbox): 25900PE filled 225, SL changed to a 5 min close below 219; the SL-M AT 219 (2 Dec rule)
    exited at 218.20 inside the candle and read "Trailing SL" with the trail OFF. Now the candle close is the exit
    and the exchange holds a safety SL-M at level - candle_max_sl (Setup switch)."""

    def setUp(self):
        self.cfg = dict(config.AUTO_ORDER["NIFTY"])

    def tearDown(self):
        config.AUTO_ORDER["NIFTY"].clear()
        config.AUTO_ORDER["NIFTY"].update(self.cfg)

    def test_plan_and_trigger(self):
        e = engine_mod.Engine.__new__(engine_mod.Engine)
        e.app_trail = lambda r: None
        config.AUTO_ORDER["NIFTY"].update(candle_safety=True, candle_max_sl=17)
        rule = json.dumps(exit_rules.make_rule("sl", "CANDLE", 237, tf=5))
        sig = {"index": "NIFTY", "kind": "manual", "params": {"is_sl": False}, "app_rules": {"c_sl": rule}}
        plan = e._order_plan(sig)
        self.assertEqual((plan["c_lvl"], plan["max_sl"]), (237.0, 17.0))
        self.assertEqual(P.sl_trigger(plan, 259.75), 220.0)
        self.assertEqual(P.sl_trigger({**plan, "c_lvl": None}, 259.75), round(259.75 - 17, 2))   # no level: old rule
        config.AUTO_ORDER["NIFTY"]["candle_safety"] = False                     # switch OFF: no exchange SL
        plan = e._order_plan(sig)
        self.assertEqual(plan["c_lvl"], 237.0)
        self.assertIsNone(P.sl_trigger(plan, 259.75))

    def test_dip_inside_the_candle_does_not_exit(self):
        saved, b, pm, st, clock, e, o = setup()
        try:
            config.AUTO_ORDER["NIFTY"].update(candle_safety=True, candle_max_sl=17)
            e.set_order_custom(11, "sl", exit_rules.make_rule("sl", "CANDLE", 160, tf=5))
            tick(pm, st, clock, 165.0, "14:30:00")
            self.assertEqual(st["sl_trg"], 143.0)                              # 160 - 17, moved down from 150
            tick(pm, st, clock, 158.0, "14:31:00")                             # below 160 inside the candle
            self.assertFalse(st.get("closed"))
            tick(pm, st, clock, 142.0, "14:32:00")                             # a crash: the safety SL-M fills
            self.assertTrue(st.get("closed"))
            self.assertEqual(st["exit_reason"], "Safety SL")
        finally:
            config.BROKER_MODE = saved

    def test_switch_off_no_exchange_sl_for_a_new_candle_order(self):
        saved, b, pm, _, clock, e, _o = setup()
        try:
            plan = {"sl": None, "max_sl": None, "c_lvl": 160.0, "c_safe": True, "tgt": None, "trail": None}
            st = P.new_state("dry", "BEP-2", IK, 65, plan, 165.0)
            pm.place_entry(st, bk.OrderRequest(IK, bk.BUY, 65, tag="BEP-2", ref_price=165.0), "14:24:21")
            pm.tick([(2, st, IK, 165.0)], "14:24:25")
            pm.tick([(2, st, IK, 150.0)], "14:25:25")
            self.assertEqual(st["sl_id"], "")
            self.assertFalse(st.get("closed"))                                 # only the app's candle close exits
        finally:
            config.BROKER_MODE = saved

    def test_old_plan_at_the_level_moves_down_once(self):
        saved, b, pm, _, clock, e, _o = setup()
        try:
            plan = {"sl": None, "max_sl": 17.0, "c_lvl": 219.0, "c_gap": 0.0, "tgt": None, "trail": None}
            st = P.new_state("dry", "BEP-3", IK, 65, plan, 225.0)
            pm.place_entry(st, bk.OrderRequest(IK, bk.BUY, 65, tag="BEP-3", ref_price=225.0), "09:26:10")
            st["plan"].pop("c_safe", None)
            pm.tick([(3, st, IK, 225.0)], "09:26:17")
            self.assertEqual(st["sl_trg"], 202.0)
            self.assertTrue(st["plan"]["c_safe"])
        finally:
            config.BROKER_MODE = saved

    def test_reasons(self):
        self.assertEqual(P.sl_reason({"sl_by": "trail"}), "Trailing SL")
        self.assertEqual(P.sl_reason({"sl_by": "rule", "sl_first": 213, "sl_trg": 219,
                                      "plan": {"sl": {"type": "LTP", "value": 219}}}), "SL")
        self.assertEqual(P.sl_reason({"sl_by": "rule", "plan": {"c_lvl": 219, "max_sl": 17}}), "Safety SL")
        # older states (no sl_by): "Trailing SL" only with a trail in the plan
        self.assertEqual(P.sl_reason({"sl_first": 213, "sl_trg": 219, "plan": {"sl": {"value": 1}}}), "SL")
        self.assertEqual(P.sl_reason({"sl_first": 213, "sl_trg": 219,
                                      "plan": {"trail": {"trigger": 1}}}), "Trailing SL")

    def test_trail_moves_read_trailing(self):
        saved, b, pm, st, clock, e, o = setup()
        try:
            e.set_order_trail(11, {"on": True, "trigger": 20, "gap": 19, "point": 1})
            tick(pm, st, clock, 187.0, "14:27:00")
            self.assertEqual(st["sl_by"], "trail")
            tick(pm, st, clock, 160.0, "14:28:00")
            self.assertEqual(st["exit_reason"], "Trailing SL")
        finally:
            config.BROKER_MODE = saved

    def test_ltp_sl_after_candle_drops_the_level(self):
        saved, b, pm, st, clock, e, o = setup()
        try:
            e.set_order_custom(11, "sl", exit_rules.make_rule("sl", "CANDLE", 148, tf=5))
            self.assertEqual(st["plan"]["c_lvl"], 148.0)
            e.set_order_custom(11, "sl", exit_rules.make_rule("sl", "LTP", 155))     # the latest wins
            self.assertIsNone(st["plan"]["c_lvl"])
            tick(pm, st, clock, 170.0, "14:30:00")
            self.assertEqual(st["sl_trg"], 155.0)
        finally:
            config.BROKER_MODE = saved


if __name__ == "__main__":
    unittest.main()
