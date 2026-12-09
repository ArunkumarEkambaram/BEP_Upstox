"""A card with a live order can't be deleted; Order Details > Show card brings a deleted one back (user, 9 Dec:
a Manual Entry card was deleted by accident while its order was open)."""
import asyncio
import collections
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import common_watch  # noqa: E402
import engine as engine_mod  # noqa: E402
from brokers import base as bk  # noqa: E402
from common_watch import CommonWatch  # noqa: E402


def order(oid, st, status="SENT", qty=2):
    return {"id": oid, "index": "NIFTY", "strike": 25900, "opt": "CE", "qty": qty, "status": status,
            "time": "11:42:07", "kind": "Manual entry", "bk": json.dumps(st)}


FILLED = {"fill": 150.0, "entry_id": "E1", "entry_st": bk.COMPLETE, "etype": bk.MARKET, "mode": "live"}
WAITING = {"fill": None, "entry_id": "E2", "entry_st": bk.OPEN, "etype": bk.SL, "eprice": 141.0, "etrig": 140.0,
           "mode": "live"}
EXITED = {**FILLED, "closed": "SL", "exit_reason": "SL"}


class CardLockTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.patch = mock.patch.object(common_watch, "_file",
                                       lambda day: os.path.join(self.tmp.name, f"common_watch_{day}.json"))
        self.patch.start()
        self.cw = CommonWatch("NIFTY")
        e = engine_mod.Engine.__new__(engine_mod.Engine)
        e.versions = collections.defaultdict(int)
        e.log_lines, e.events, e.event_seq = [], [], 0
        e.watches = {"NIFTY": self.cw}
        e.order_log = []
        self.e = e

    def tearDown(self):
        self.patch.stop()
        self.tmp.cleanup()

    def card(self, o):
        r = self.cw.add_manual(25900, "CE", 2)
        r.update(order_status=o["status"] if o else "", order_id=o["id"] if o else None)
        if o:
            self.e.order_log.append(o)
        return r

    def delete(self, r):
        return asyncio.run(self.e.delete_watch("NIFTY", r["id"]))

    def test_open_position_not_deleted(self):
        r = self.card(order(0, dict(FILLED)))
        self.assertTrue(self.e.row_order_live(r))
        self.assertFalse(self.delete(r))
        self.assertIsNotNone(self.cw.get(r["id"]))
        self.assertIn("card not deleted", self.e.log_lines[-1])

    def test_waiting_entry_not_deleted(self):
        r = self.card(order(0, dict(WAITING)))
        self.assertFalse(self.delete(r))
        self.assertIsNotNone(self.cw.get(r["id"]))

    def test_exited_and_unplaced_deleted(self):
        r1 = self.card(order(0, dict(EXITED)))
        r2 = self.card(None)
        self.assertFalse(self.e.row_order_live(r1))
        self.assertTrue(self.delete(r1))
        self.assertTrue(self.delete(r2))
        self.assertEqual(self.cw.rows, [])

    def test_show_card_for_orphan(self):
        o = order(0, dict(FILLED))
        self.e.order_log.append(o)
        self.assertTrue(self.e.card_restorable(o))
        msg = self.e.restore_card(0)
        self.assertIn("card shown again", msg)
        r = self.cw.rows[-1]
        self.assertEqual((r["strike"], r["opt"], r["qty"], r["order_id"], r["order_status"], r["source"]),
                         (25900, "CE", 2, 0, "SENT", "manual"))
        self.assertEqual(r["trig_time"], "11:42")
        self.assertIs(self.e.row_order(r), o)
        self.assertFalse(self.e.card_restorable(o))            # has a card now
        self.assertEqual(self.e.restore_card(0), "")           # not twice

    def test_show_card_stop_limit_waiting(self):
        self.e.order_log.append(order(0, dict(WAITING)))
        self.e.restore_card(0)
        r = self.cw.rows[-1]
        self.assertEqual((r["entry_mode"], r["entry_trigger"], r["entry_price"]), ("limit", 140.0, 141.0))

    def test_no_show_card_when_closed_or_carded(self):
        closed = order(0, dict(EXITED))
        self.e.order_log.append(closed)
        self.assertFalse(self.e.card_restorable(closed))
        carded = order(1, dict(FILLED))
        self.card(carded)
        self.assertFalse(self.e.card_restorable(carded))
        failed = order(2, {}, status="FAILED")
        self.e.order_log.append(failed)
        self.assertFalse(self.e.card_restorable(failed))


if __name__ == "__main__":
    unittest.main()
