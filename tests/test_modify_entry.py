"""Modify a waiting Limit / Stop-limit entry in place (Engine.modify_entry) - Dry run paper broker."""
import asyncio
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import brokers  # noqa: E402
import config  # noqa: E402
import engine as engine_mod  # noqa: E402
import positions  # noqa: E402
from brokers import base as bk  # noqa: E402

KEY = "NSE_FO|1"


class ModifyEntryTest(unittest.TestCase):
    def setUp(self):
        self.saved = config.BROKER_MODE
        config.BROKER_MODE = "dry"

    def tearDown(self):
        config.BROKER_MODE = self.saved

    def _engine(self, etype=bk.SL, trig=277.0, price=278.0, ltp=265.15):
        p = brokers.PaperBroker()
        res = p.place(bk.OrderRequest(KEY, bk.BUY, 65, etype, price=price,
                                      trigger_price=trig if etype == bk.SL else None, ref_price=ltp))
        st = positions.new_state("dry", "BEP-1", KEY, 65, {"sl": None, "tgt": None, "trail": None}, ltp,
                                 etype=etype, eprice=price, etrig=trig if etype == bk.SL else 0)
        st.update(entry_id=res.order_id, entry_st=p.status(res.order_id).status)
        o = {"id": 0, "index": "NIFTY", "strike": 25750, "opt": "CE", "status": "DRY RUN", "qty": 1,
             "bk": json.dumps(st), "detail": ""}
        e = engine_mod.Engine.__new__(engine_mod.Engine)
        e.order_log, e.broker, e._bk_busy = [o], p, False
        e.option_ltp = {e._opt_key(o): ltp}
        e.logs = []
        e.log = e.logs.append
        e.notify = lambda *a, **k: None
        e.bump = lambda *a: None
        e._rewrite_orders_file = lambda: None
        return e, o, p

    def _mod(self, e, *args):
        return asyncio.run(e.modify_entry(0, *args))

    def test_stop_limit_lots_trigger_limit(self):
        e, o, p = self._engine()
        ok, text = self._mod(e, 2, 275, 276)
        self.assertTrue(ok, text)
        self.assertEqual(text, "Modified: 1 → 2 lots, trigger 277.00 → 275.00, limit 278.00 → 276.00")
        s = p.status(e._bk(o)["entry_id"])
        self.assertEqual((s.quantity, s.trigger_price, s.price, s.status), (130, 275.0, 276.0, bk.TRIGGER_PENDING))
        self.assertEqual((o["qty"], e._bk(o)["units"], e._bk(o)["etrig"]), (2, 130, 275.0))
        self.assertIn("Modified", o["detail"])

    def test_checks(self):
        e, o, p = self._engine()
        self.assertIn("above the LTP", self._mod(e, 1, 260, 261)[1])      # trigger at / below the LTP
        self.assertIn("at or above the trigger", self._mod(e, 1, 280, 279)[1])
        self.assertIn("1 or more", self._mod(e, 0, 280, 281)[1])
        self.assertEqual(p.status(e._bk(o)["entry_id"]).trigger_price, 277.0)   # untouched

    def test_plain_limit_and_filled_not_modifiable(self):
        e, o, p = self._engine(etype=bk.LIMIT, trig=0, price=250.0)
        ok, _ = self._mod(e, 3, None, 255)
        self.assertTrue(ok)
        self.assertEqual(p.status(e._bk(o)["entry_id"]).price, 255.0)
        e._bk(o)["entry_st"] = bk.COMPLETE                                       # filled: no more modify
        self.assertFalse(self._mod(e, 1, None, 250)[0])

    def test_refused_keeps_old_order(self):
        e, o, p = self._engine()
        e.broker = type("Refuse", (), {"modify": lambda self, *a, **k: bk.OrderResult(False, message="RMS: no")})()
        ok, text = self._mod(e, 2, 275, 276)
        self.assertFalse(ok)
        self.assertIn("old order stays", text)
        self.assertEqual((o["qty"], e._bk(o)["etrig"]), (1, 277.0))


if __name__ == "__main__":
    unittest.main()
