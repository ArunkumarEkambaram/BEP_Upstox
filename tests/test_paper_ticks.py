"""Bug 2 (user, 1-2 Dec): Dry run Limit BUY 144 on 25800CE never filled although the price may have dipped to 144
between two 2 s reads. Now every live-feed trade since the last round is played into the paper broker first."""
import os
import sys
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import market_feed  # noqa: E402
from brokers import base as bk  # noqa: E402
from brokers.paper import PaperBroker  # noqa: E402

IK = "NSE_FO|1"


def limit_buy(b, price, ltp):
    res = b.place(bk.OrderRequest(IK, bk.BUY, 65, bk.LIMIT, price=price, tag="BEP-1", ref_price=ltp))
    return res.order_ids[0]


class PaperTicksTest(unittest.TestCase):
    def test_dip_between_reads_fills(self):
        b = PaperBroker()
        oid = limit_buy(b, 144.0, 145.40)
        self.assertEqual(b.status(oid).status, bk.OPEN)
        now = time.time() * 1000
        for i, p in enumerate((145.0, 143.9, 145.2)):           # dipped to 143.90 and bounced back
            b.on_ltp(IK, p, at_ms=now + 100 + i)
        b.on_ltp(IK, 145.30)                                    # the 2 s read alone would not fill
        st = b.status(oid)
        self.assertEqual((st.status, st.avg_price), (bk.COMPLETE, 143.9))
        self.assertEqual(b.last_ltp[IK], 145.30)

    def test_trades_before_the_order_are_skipped(self):
        b = PaperBroker()
        oid = limit_buy(b, 144.0, 145.40)
        b.on_ltp(IK, 140.0, at_ms=time.time() * 1000 - 5000)  # 5 s before the order
        self.assertEqual(b.status(oid).status, bk.OPEN)

    def test_stop_limit_through_ticks(self):
        b = PaperBroker()
        res = b.place(bk.OrderRequest(IK, bk.BUY, 65, bk.SL, price=141.0, trigger_price=140.0, tag="BEP-2",
                                      ref_price=138.0))
        oid = res.order_ids[0]
        now = time.time() * 1000
        for i, p in enumerate((139.5, 140.2, 140.8, 142.5)):    # rose through 140 -> 141, then above
            b.on_ltp(IK, p, at_ms=now + 100 + i)
        b.on_ltp(IK, 143.0)
        st = b.status(oid)
        self.assertEqual((st.status, st.avg_price), (bk.COMPLETE, 140.2))

    def test_engine_plays_each_trade_once(self):
        import engine as engine_mod

        class Feed:
            def __init__(self):
                self.ticks = [(1000, 145.0), (2000, 143.9)]

            def last_ltt(self, ik):
                return self.ticks[-1][0]

            def ticks_since(self, ik, after):
                return [t for t in self.ticks if t[0] > after]
        e = engine_mod.Engine.__new__(engine_mod.Engine)
        e.feed = Feed()
        items = [("a", {}, IK, 145.3), ("b", {}, IK, 145.3)]
        self.assertEqual(e._paper_ticks(items), {IK: [(1000, 145.0), (2000, 143.9)]})
        e.feed.ticks.append((3000, 144.5))
        self.assertEqual(e._paper_ticks(items), {IK: [(3000, 144.5)]})

    def test_store_since(self):
        s = market_feed.TickStore(clock=lambda: 1000.0)
        for i, p in enumerate((100.0, 99.0, 101.0)):
            s.add(IK, p, 1_000_000 + i * 10)
        self.assertEqual(s.since(IK, 1_000_005), [(1_000_010, 99.0), (1_000_020, 101.0)])
        self.assertEqual(s.last_ltt(IK), 1_000_020)
        self.assertEqual(s.since("x", 0), [])


if __name__ == "__main__":
    unittest.main()
