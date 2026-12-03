"""The Entry box shows the typed limit / stop-limit price before the fill (user, 3 Dec)."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import positions as P  # noqa: E402
from brokers import base as bk  # noqa: E402


def state(etype, eprice=0.0, etrig=0.0, **kw):
    st = P.new_state("dry", "BEP-1", "NSE_FO|1", 130, {}, 183.0, etype=etype, eprice=eprice, etrig=etrig)
    st.update({"entry_id": "PAPER-1", "entry_st": bk.SENT, **kw})
    return st


class EntryViewTest(unittest.TestCase):
    def test_limit_waiting(self):
        v = P.entry_view(state(bk.LIMIT, 184.2))
        self.assertEqual((v["main"], v["waiting"], v["filled"]), ("184.20", True, False))
        self.assertEqual(v["sub"], "Limit · waiting for the fill")

    def test_stop_limit_waiting_and_triggered(self):
        v = P.entry_view(state(bk.SL, 141.0, 140.0))
        self.assertEqual(v["main"], "140.00 → 141.00")
        self.assertIn("waiting for LTP ≥ 140.00", v["sub"])
        v = P.entry_view(state(bk.SL, 141.0, 140.0, triggered=True))
        self.assertEqual(v["sub"], "Stop-limit · waiting for the fill")

    def test_partial_and_filled(self):
        v = P.entry_view(state(bk.LIMIT, 184.2, fill=184.1, fill_qty=65))
        self.assertEqual((v["main"], v["filled"]), ("184.10", True))
        self.assertEqual(v["sub"], "65 of 130 filled · limit 184.20")
        v = P.entry_view(state(bk.LIMIT, 185.0, fill=184.2, fill_qty=130, entry_st=bk.COMPLETE))
        self.assertEqual((v["main"], v["sub"]), ("184.20", "limit 185.00"))

    def test_market_and_cancelled(self):
        v = P.entry_view(state(bk.MARKET, fill=150.0, fill_qty=130, entry_st=bk.COMPLETE))
        self.assertEqual(v["sub"], "market")
        v = P.entry_view(state(bk.LIMIT, 184.2, entry_st=bk.CANCELLED))
        self.assertEqual((v["main"], v["waiting"], v["sub"]), ("184.20", False, "Limit · not filled"))
        self.assertIsNone(P.entry_view(None))


if __name__ == "__main__":
    unittest.main()
