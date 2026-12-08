"""Max trades/day for Sandbox / Live (user, 8 Dec): a warning at ⚡ instead of the hard block; trades counted."""
import asyncio
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config  # noqa: E402
import engine as engine_mod  # noqa: E402


def order(oid, mode="live", status="SENT", **st):
    base = {"mode": mode, "entry_id": f"E{oid}", "etype": "MARKET"}
    base.update(st)
    return {"id": oid, "status": status, "bk": json.dumps(base)}


def _engine(rows):
    e = engine_mod.Engine.__new__(engine_mod.Engine)
    e.order_log = rows
    e.option_ltp = {}
    e.open_pnl = lambda r: None
    logs, notes = [], []
    e.log = logs.append
    e.notify = lambda msg, t="info", title=None: notes.append(msg)
    e.logs, e.notes = logs, notes
    return e


class MaxTradesTest(unittest.TestCase):
    def setUp(self):
        self.saved = (config.BROKER_MODE, config.AUTO_ORDER_DAILY_LIMIT, config.AUTO_ORDER_PAUSED,
                      config.AUTO_ORDER_DRY_RUN)
        config.BROKER_MODE, config.AUTO_ORDER_DAILY_LIMIT, config.AUTO_ORDER_PAUSED = "live", 2, False
        config.AUTO_ORDER_DRY_RUN = False

    def tearDown(self):
        (config.BROKER_MODE, config.AUTO_ORDER_DAILY_LIMIT, config.AUTO_ORDER_PAUSED,
         config.AUTO_ORDER_DRY_RUN) = self.saved

    def test_what_counts(self):
        e = _engine([order(1, fill=100.0, fill_qty=65),                            # filled (and maybe exited)
                     order(2, etype="LIMIT", entry_st="OPEN"),                      # limit still waiting
                     order(3, etype="LIMIT", entry_st="CANCELLED", closed="Cancelled"),  # cancelled unfilled
                     order(4, status="FAILED"),                                     # failed
                     order(5, entry_st="REJECTED"),                                 # rejected
                     order(6, mode="dry", status="DRY RUN", fill=100.0),            # another mode
                     order(7, etype="LIMIT", entry_st="CANCELLED", fill=99.0, fill_qty=65)])  # partly filled
        self.assertEqual([o["id"] for o in e.order_log if e.is_trade(o)], [1, 2, 6, 7])
        t = e.trades_state()
        self.assertEqual((t["count"], t["hit"]), (3, True))                         # the Live ones: 1, 2, 7

    def test_dry_run_not_counted(self):
        config.BROKER_MODE = "dry"
        e = _engine([order(i, mode="dry", status="DRY RUN", fill=100.0) for i in range(5)])
        self.assertFalse(e.trades_state()["hit"])

    def test_place_entry_blocked_unless_ok(self):
        e = _engine([order(1, fill=100.0), order(2, fill=101.0)])
        sig = {"index": next(iter(config.AUTO_ORDER)), "opt": "CE", "strike": 26000, "ltp": 150.0, "kind": "manual",
               "params": {}, "kind_label": "Manual"}
        e._order_plan = lambda s: {}
        e._payload = lambda *a: {}
        e._tag_seq = 0
        e.broker = type("B", (), {"name": "Upstox"})()
        res = asyncio.run(e.place_entry(dict(sig)))
        self.assertEqual(res["status"], "blocked")
        self.assertIn("Max trades/day reached (2 of 2", res["detail"])

        async def no_key(*a):
            return None, "stop here"
        e.option_key = no_key
        res = asyncio.run(e.place_entry(dict(sig, count_ok=True)))       # 'Place anyway' at the click
        self.assertEqual(res["status"], "failed")

    def test_alert_once(self):
        e = _engine([order(1, fill=100.0)])
        e.check_day_limits()
        self.assertEqual(e.notes, [])
        e.order_log.append(order(2, fill=101.0))
        e.check_day_limits()
        e.check_day_limits()
        self.assertEqual(len(e.notes), 1)
        self.assertIn("2 of 2 Live trades today", e.notes[0])
        self.assertIn("2 Live trade(s) today (limit 2)", e.trades_text())

    def test_max_loss_alert_once(self):
        name = next(iter(config.AUTO_ORDER))
        saved = config.AUTO_ORDER[name].get("max_loss_day")
        config.AUTO_ORDER[name]["max_loss_day"] = 1000
        try:
            config.AUTO_ORDER_DAILY_LIMIT = 50
            e = _engine([dict(order(1, fill=100.0), pnl=-1200.0)])
            e.check_day_limits()
            e.check_day_limits()
            self.assertEqual(len(e.notes), 1)
            self.assertIn("MAX LOSS reached: Live day loss ₹1,200 / 1,000", e.notes[0])
        finally:
            config.AUTO_ORDER[name]["max_loss_day"] = saved


if __name__ == "__main__":
    unittest.main()
