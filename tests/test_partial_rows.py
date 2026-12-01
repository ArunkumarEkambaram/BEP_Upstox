"""Order Details: partial exits as their own rows, totals, and no SL modify when the trigger does not change
(user, 1 Dec: 26000PE 5 lots @ 104.55, 1 lot sold @ 109.10)."""
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config  # noqa: E402
import engine as engine_mod  # noqa: E402
import positions  # noqa: E402
from brokers import base as bk  # noqa: E402
from brokers.paper import PaperBroker  # noqa: E402


def _engine(rows, ltp=109.25):
    e = engine_mod.Engine.__new__(engine_mod.Engine)
    e.order_log = rows
    e.option_ltp = {("NIFTY", 26000, "PE"): ltp}
    return e


def _order(closed=False):
    st = positions.new_state("dry", "BEP-102543-1", "NSE_FO|1", 325, {"sl": {"type": "POINT", "value": 12}}, 104.55)
    st.update(entry_id="E", entry_st=bk.COMPLETE, fill=104.55, fill_qty=325, high=110.0, sl_id="S", sl_trg=87.55,
              parts=[{"qty": 65, "price": 109.1, "time": "10:33:12"}], out_qty=65)
    o = {"id": 5, "time": "10:25:43", "index": "NIFTY", "opt": "PE", "strike": 26000, "kind": "Manual entry",
         "status": "DRY RUN", "entry": 104.55, "filled_qty": 325, "qty": 5, "points": "--", "pnl": "--"}
    if closed:
        st.update(exit=112.0, exit_time="10:50:00", closed="Target")
        o.update(points=round(positions.avg_exit(st) - 104.55, 2),
                 pnl=round(positions.parts_pnl(st) + (112.0 - 104.55) * 260, 2), exit=positions.avg_exit(st))
    o["bk"] = json.dumps(st)
    return o


class PartialRowsTest(unittest.TestCase):
    def setUp(self):
        self.saved = config.BROKER_MODE
        config.BROKER_MODE = "dry"

    def tearDown(self):
        config.BROKER_MODE = self.saved

    def test_open_order_with_a_partial_exit(self):
        other = {"id": 4, "time": "10:15:27", "index": "NIFTY", "opt": "CE", "strike": 25900, "kind": "Manual entry",
                 "status": "DRY RUN", "entry": 112.5, "exit": 93.6, "points": -18.9, "pnl": -1228.5}
        e = _engine([other, _order()])
        rows = e.display_rows()
        self.assertEqual([r["id"] for r in rows], [5, "5-p1", 4])           # the part right under its order
        main, part = rows[0], rows[1]
        self.assertEqual(main["open_pnl"], round((109.25 - 104.55) * 260, 2))  # 4 lots held: 1,222.00
        self.assertIn("4 of 5 lots", main["kind"])
        self.assertEqual((part["entry"], part["exit"], part["points"], part["pnl"]), (104.55, 109.1, 4.55, 295.75))
        self.assertTrue(part["partial"])
        s = e.pnl_summary(rows)
        self.assertEqual((s["closed"], s["partials"], s["wins"]), (2, 1, 1))
        self.assertEqual(s["pnl"], round(295.75 - 1228.5, 2))
        self.assertEqual((s["open"], s["open_pnl"]), (1, 1222.0))
        self.assertEqual(s["total"], round(295.75 - 1228.5 + 1222.0, 2))
        # the orders file / max loss keep the whole order (booked part included)
        self.assertEqual(e.open_pnl(e.order_log[1])[1], round(1222.0 + 295.75, 2))
        self.assertEqual(e.booked_pnl(e.order_log[1]), (295.75, 1))

    def test_closed_order_rows_add_up_to_its_total(self):
        e = _engine([_order(closed=True)])
        rows = e.display_rows()
        main, part = rows
        self.assertEqual((main["exit"], main["points"], main["pnl"]), (112.0, 7.45, round(7.45 * 260, 2)))
        self.assertEqual(round(main["pnl"] + part["pnl"], 2), e.order_log[0]["pnl"])   # nothing counted twice
        s = e.pnl_summary(rows)
        self.assertEqual((s["closed"], s["open"], s["pnl"]), (2, 0, e.order_log[0]["pnl"]))

    def test_order_without_parts_unchanged(self):
        o = {"id": 1, "time": "10:00:00", "index": "NIFTY", "opt": "CE", "strike": 25900, "kind": "Pair",
             "status": "DRY RUN", "entry": 100.0, "exit": 110.0, "points": 10.0, "pnl": 650.0}
        e = _engine([o])
        rows = e.display_rows()
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0]["kind"], rows[0]["pnl"]), ("Pair", 650.0))
        self.assertIsNone(e.booked_pnl(o))
        self.assertIsNot(rows[0], o)                                        # a copy: the orders file stays as is


class NoOpSlModifyTest(unittest.TestCase):
    """10:28 on 1 Dec: a CANDLE SL change logged 'exchange SL moved 87.55 -> 87.55' (a useless modify)."""

    def test_same_trigger_sends_nothing(self):
        broker = PaperBroker()
        pm = positions.PositionManager(broker)
        st = positions.new_state("dry", "BEP-1", "NSE_FO|1", 65, {"max_sl": 17}, 104.55)
        broker.on_ltp("NSE_FO|1", 104.55)
        pm.place_entry(st, bk.OrderRequest("NSE_FO|1", bk.BUY, 65, bk.MARKET, tag="BEP-1", ref_price=104.55), "10:25:43")
        pm.tick([("k", st, "NSE_FO|1", 104.55)], "10:25:44")                # fill + SL-M 87.55
        self.assertEqual(st["sl_trg"], 87.55)
        calls = []
        orig = broker.modify
        broker.modify = lambda *a, **k: (calls.append(k), orig(*a, **k))[1]
        positions.PositionManager.reset_sl(st)                              # the candle SL changed: same max SL
        ev = pm.tick([("k", st, "NSE_FO|1", 105.0)], "10:28:06")
        self.assertEqual(calls, [])
        self.assertFalse(st["sl_reset"])
        self.assertFalse(any("moved" in x.get("text", "") for x in ev))
        st["plan"] = {"sl": {"type": "LTP", "value": 95.0}}                 # a real change still moves it
        positions.PositionManager.reset_sl(st)
        ev = pm.tick([("k", st, "NSE_FO|1", 105.0)], "10:29:00")
        self.assertEqual(st["sl_trg"], 95.0)
        self.assertTrue(any("87.55 -> 95.00" in x.get("text", "") for x in ev))


if __name__ == "__main__":
    unittest.main()
