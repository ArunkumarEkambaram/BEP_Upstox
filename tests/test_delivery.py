"""Decision 77: Manual Entry Product (Intraday / Delivery) and the exit time.

Delivery: every order of the position goes as product "D"; the exit time does not close it except on its expiry
day; it is carried into the next day's orders file once, with its exchange SL placed again at the last level."""
import csv
import json
import os
import sys
import tempfile
import unittest
from datetime import datetime
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config                                 # noqa: E402
import engine as engine_mod                   # noqa: E402
import market_utils                           # noqa: E402
import positions as P                         # noqa: E402
import settings_store                         # noqa: E402
from brokers import base as bk                # noqa: E402
from brokers.paper import PaperBroker         # noqa: E402

IK = "NSE_FO|1"
PLAN = {"sl": {"type": "POINT", "value": 17}, "tgt": None, "trail": None}


class Rec(PaperBroker):
    """Paper broker that keeps every request it was sent."""
    def __init__(self):
        super().__init__()
        self.reqs = []

    def place(self, req):
        self.reqs.append(req)
        return super().place(req)


def start(product):
    b = Rec()
    pm = P.PositionManager(b, sl_limit_gap=5, clock=lambda: 1000.0)
    st = P.new_state(b.mode, "BEP-1", IK, 65, dict(PLAN), 152.0, product=product)
    req = bk.OrderRequest(IK, bk.BUY, 65, tag="BEP-1", ref_price=152.0, product=P.product(st))
    pm.place_entry(st, req, "10:00:00")
    pm.tick([(1, st, IK, 152.0)], "10:00:02")             # filled -> exchange SL placed
    return b, pm, st


class PositionsTest(unittest.TestCase):
    def test_default_intraday(self):
        st = P.new_state("dry", "BEP-1", IK, 65, PLAN, 152.0)
        self.assertEqual(P.product(st), bk.INTRADAY)
        self.assertEqual(P.product({}), bk.INTRADAY)           # older saved states

    def test_delivery_orders_all_product_d(self):
        b, pm, st = start(bk.DELIVERY)
        self.assertTrue(st["sl_id"])
        P.PositionManager.request_partial(st, 0, "10:01:00")
        P.PositionManager.request_exit(st, "Square off", "10:01:00")
        pm.tick([(1, st, IK, 150.0)], "10:01:02")
        self.assertTrue(all(r.product == bk.DELIVERY for r in b.reqs))
        self.assertEqual([r.side for r in b.reqs[:2]], [bk.BUY, bk.SELL])

    def test_intraday_exits_at_exit_time(self):
        b, pm, st = start(bk.INTRADAY)
        pm.tick([(1, st, IK, 155.0)], "15:20:00", "15:20")
        pm.tick([(1, st, IK, 155.0)], "15:20:02", "15:20")
        self.assertEqual(st["exit_reason"], "15:20")
        self.assertTrue(all(r.product == bk.INTRADAY for r in b.reqs))

    def test_delivery_held_at_exit_time(self):
        b, pm, st = start(bk.DELIVERY)
        pm.tick([(1, st, IK, 155.0)], "15:20:00", "15:20")
        pm.tick([(1, st, IK, 155.0)], "15:20:02", "15:20")
        self.assertFalse(st.get("closed"))
        self.assertFalse(st.get("exit_req"))

    def test_delivery_exits_on_expiry_day(self):
        b, pm, st = start(bk.DELIVERY)
        st["exp_today"] = True
        pm.tick([(1, st, IK, 155.0)], "15:20:00", "15:20")
        pm.tick([(1, st, IK, 155.0)], "15:20:02", "15:20")
        self.assertEqual(st["exit_reason"], "15:20")

    def test_carry_reset_places_sl_again_at_last_level(self):
        b, pm, st = start(bk.DELIVERY)
        st["sl_trg"] = 145.0                                     # trailed up yesterday
        old_sl = st["sl_id"]
        P.carry_reset(st)
        self.assertEqual((st["sl_id"], st["sl_tries"], st["sl_kind"]), ("", 0, bk.SLM))
        pm.tick([(1, st, IK, 150.0)], "09:15:02")
        self.assertTrue(st["sl_id"] and st["sl_id"] != old_sl)
        self.assertEqual(b.reqs[-1].trigger_price, 145.0)        # not back down to the rule's 135
        self.assertEqual(b.reqs[-1].product, bk.DELIVERY)


def at(day, h=9, m=0):
    return market_utils.IST.localize(datetime(2026, 12, day, h, m))


class FakeWatch:
    def __init__(self):
        self.carried = []

    def carry_card(self, card, order_id, now=None):
        self.carried.append((card["id"], order_id))


class CarryTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        st_d = P.new_state("dry", "BEP-1", IK, 65, dict(PLAN), 152.0, product=bk.DELIVERY)
        st_d.update(fill=152.0, fill_qty=65, entry_st=bk.COMPLETE, sl_id="P-2", sl_trg=140.0)
        st_i = P.new_state("dry", "BEP-2", IK, 65, dict(PLAN), 152.0)
        st_i.update(fill=152.0, fill_qty=65, entry_st=bk.COMPLETE, closed="15:20")
        st_x = dict(st_d, closed="SL")
        with open(os.path.join(self.dir, "orders_2026-12-10.csv"), "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=engine_mod.ORDER_FILE_COLUMNS)
            w.writeheader()
            for i, st in enumerate((st_i, st_d, st_x)):
                w.writerow({"id": i, "time": "10:00:00", "index": "NIFTY", "opt": "CE", "strike": 26000,
                            "kind": "Manual entry — DELIVERY", "status": "DRY RUN", "detail": "x",
                            "expiry": "2026-12-16", "bk": json.dumps(st)})
        with open(os.path.join(self.dir, "cards_2026-12-10.json"), "w", encoding="utf-8") as f:
            json.dump({"rows": [{"id": 7, "index": "NIFTY", "order_id": 1, "product": "D"}]}, f)
        self.p = [mock.patch.object(engine_mod, "HERE", self.dir),
                  mock.patch.object(engine_mod, "common_watch_file",
                                    lambda d: os.path.join(self.dir, f"cards_{d}.json"))]
        for p in self.p:
            p.start()

    def tearDown(self):
        for p in self.p:
            p.stop()

    def engine(self, now):
        e = engine_mod.Engine.__new__(engine_mod.Engine)
        e.order_log, e.logs = [], []
        e.log = e.logs.append
        e.bump = lambda *a: None
        e.watches = {"NIFTY": FakeWatch()}
        with mock.patch.object(engine_mod, "_now", lambda: now):
            e.order_log = e._load_orders_today()
        return e

    def test_carried_once(self):
        now = at(11)
        e = self.engine(now)
        with mock.patch.object(engine_mod, "_now", lambda: now):
            self.assertEqual(e.carry_delivery(now), 1)
            self.assertEqual(e.carry_delivery(now), 0)              # not twice
            e2 = self.engine(now)                                    # a restart: today's file has it already
            self.assertEqual(e2.carry_delivery(now), 0)
        self.assertEqual(len(e.order_log), 1)
        o = e.order_log[0]
        st = o["_bk"]
        self.assertEqual((st["carried"], st["sl_id"], st["sl_trg"]), ("2026-12-10#1", "", 140.0))
        self.assertEqual(o["entry"], 152.0)
        self.assertIn("Carried from 2026-12-10", o["detail"])
        self.assertEqual(e.watches["NIFTY"].carried, [(7, 0)])
        self.assertTrue(os.path.exists(os.path.join(self.dir, "orders_2026-12-11.csv")))

    def test_no_older_file(self):
        e = self.engine(at(10))
        self.assertEqual(e.carry_delivery(at(10)), 0)


class ExitTimeTest(unittest.TestCase):
    def setUp(self):
        self.saved = config.EOD_EXIT_TIME

    def tearDown(self):
        config.EOD_EXIT_TIME = self.saved

    def test_defaults(self):
        src = open(config.__file__, encoding="utf-8").read()
        self.assertIn('\nEOD_EXIT_TIME = "15:20"', src)
        self.assertIn('\nMARKET_CLOSE = "15:45"', src)

    def test_set_and_saved(self):
        e = engine_mod.Engine.__new__(engine_mod.Engine)
        e.logs = []
        e.log = e.logs.append
        e.bump = lambda *a: None
        with tempfile.TemporaryDirectory() as d, mock.patch.object(settings_store, "PATH", os.path.join(d, "s.json")):
            self.assertIn("between", e.set_exit_time("15:25"))     # Upstox squares off at 3:25 PM
            self.assertIn("HH:MM", e.set_exit_time("3pm"))
            self.assertTrue(e.set_exit_time("15:10").startswith("Exit time 15:10"))
            with open(settings_store.PATH, encoding="utf-8") as f:
                self.assertEqual(json.load(f)["eod_exit"], "15:10")
            config.EOD_EXIT_TIME = "15:20"
            settings_store.load()
            self.assertEqual(config.EOD_EXIT_TIME, "15:10")


if __name__ == "__main__":
    unittest.main()
