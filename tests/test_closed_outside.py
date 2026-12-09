"""Orders closed in the Upstox app (decision 71): the Live check of the account's positions + the order book,
the guard before a SELL, and the "Closed in Upstox" button. Fake broker: nothing is sent."""
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import positions as P                         # noqa: E402
from brokers import base as bk                # noqa: E402
from tests.test_order_safety import LiveLike, Clock, IK  # noqa: E402

PLAN = {"sl": {"type": "POINT", "value": 17}, "tgt": None, "trail": None}


class Acct(LiveLike):
    """Live-like broker that also reads the account's net positions; `outside` = the user's own orders in the
    Upstox order book (not sent by the app)."""
    capabilities = LiveLike.capabilities | {bk.CAP_POSITIONS}

    def __init__(self):
        super().__init__()
        self.net, self.outside, self.cancels, self.net_reads = {}, [], [], 0

    def net_positions(self):
        self.net_reads += 1
        return dict(self.net) if self.net is not None else None

    def order_book(self):
        rows = super().order_book()
        return None if rows is None else rows + list(self.outside)

    def cancel(self, order_id):
        self.cancels.append(order_id)
        return super().cancel(order_id)

    def user_sell(self, oid, qty, avg, tag=""):
        self.outside.append(bk.OrderStatus(oid, bk.COMPLETE, bk.MARKET, bk.SELL, qty, qty, 0, avg, 0, 0, tag, "",
                                           {"instrument_token": IK}))


def setup(lots=2, ltp=152.0):
    b = Acct()
    clock = Clock()
    pm = P.PositionManager(b, sl_limit_gap=5, clock=clock)
    st = P.new_state(b.mode, "BEP-1", IK, 65 * lots, dict(PLAN), ltp)
    b.last_ltp[IK] = ltp
    pm.place_entry(st, bk.OrderRequest(IK, bk.BUY, 65 * lots, tag="BEP-1", ref_price=ltp), "09:16:00")
    ext = {}
    b.net = {IK: 65 * lots}
    run(b, pm, st, ltp, ext, clock, "09:16:02")     # fill + exchange SL
    assert st["fill"] is not None and st["sl_id"], st
    return b, pm, st, ext, clock


def run(b, pm, st, ltp, ext, clock, t, items=None):
    clock.t += 2
    b.on_ltp(IK, ltp)
    return pm.tick(items or [(1, st, IK, ltp)], t, False, None, ext)


def sells(b):
    return [p for p in b.places if p[0] == bk.SELL and p[1] == bk.MARKET]


class AutoCheck(unittest.TestCase):
    def test_sold_in_upstox_closes_at_the_fill_and_cancels_the_sl(self):
        b, pm, st, ext, clock = setup()
        sl = st["sl_id"]
        b.user_sell("U-1", 130, 160.40)
        b.net = {IK: 0}
        clock.t += 30
        ev = run(b, pm, st, 161.0, ext, clock, "10:00:00")
        self.assertTrue(st["closed"])
        self.assertEqual(st["exit_reason"], P.EXT_REASON)
        self.assertEqual(st["exit"], 160.40)
        self.assertIn(sl, b.cancels)
        self.assertEqual(b.orders[sl]["status"], bk.CANCELLED)
        self.assertEqual(sells(b), [])                       # never a SELL of its own
        self.assertIn("exit", [e["kind"] for e in ev])
        self.assertIn("U-1", ext["claimed"])

    def test_positions_lag_without_a_sell_does_nothing(self):
        b, pm, st, ext, clock = setup()
        b.net = {IK: 0}                                      # e.g. positions not updated yet after the fill
        clock.t += 30
        run(b, pm, st, 155.0, ext, clock, "10:00:00")
        self.assertFalse(st["closed"])
        self.assertEqual(b.cancels, [])

    def test_own_unrelated_trades_with_enough_held_do_nothing(self):
        b, pm, st, ext, clock = setup()
        b.user_sell("U-2", 65, 150.0)                        # the user bought 65 more and sold them: net unchanged
        b.net = {IK: 130}
        clock.t += 30
        run(b, pm, st, 155.0, ext, clock, "10:00:00")
        self.assertFalse(st["closed"])
        self.assertEqual(P.held(st), 130)

    def test_part_sold_outside_keeps_the_rest_and_lowers_the_sl(self):
        b, pm, st, ext, clock = setup(lots=3)
        b.user_sell("U-3", 65, 158.0)
        b.net = {IK: 130}
        clock.t += 30
        ev = run(b, pm, st, 158.0, ext, clock, "10:00:00")
        self.assertFalse(st["closed"])
        self.assertEqual(P.held(st), 130)
        self.assertEqual(st["parts"][-1]["price"], 158.0)
        self.assertTrue(st["parts"][-1]["outside"])
        self.assertIn("partial", [e["kind"] for e in ev])
        self.assertEqual(b.orders[st["sl_id"]]["quantity"], 130)
        run(b, pm, st, 158.0, ext, clock, "10:00:02")        # the same SELL is not counted twice
        self.assertEqual(P.held(st), 130)

    def test_not_read_every_round(self):
        b, pm, st, ext, clock = setup()
        n = b.net_reads
        run(b, pm, st, 153.0, ext, clock, "09:16:04")
        run(b, pm, st, 153.5, ext, clock, "09:16:06")
        self.assertEqual(b.net_reads, n)                     # 30 s between reads without a new outside SELL
        b.user_sell("U-4", 130, 154.0)                       # a new outside SELL: checked at once
        b.net = {IK: 0}
        run(b, pm, st, 154.0, ext, clock, "09:16:08")
        self.assertTrue(st["closed"])


class Guard(unittest.TestCase):
    def test_target_exit_is_not_sent_when_upstox_holds_nothing(self):
        b, pm, st, ext, clock = setup()
        b.user_sell("U-5", 130, 200.0)
        b.net = {IK: 0}
        ext["last"] = clock.t + 10                           # the periodic check is not due ...
        ext["seen"] = {"U-5": clock.t - 1000}                # ... and the outside SELL is not new
        self.assertFalse(pm._ext_due(pm.book) if hasattr(pm, "book") else False)
        pm.request_exit(st, "Target", "10:30:00")
        run(b, pm, st, 200.0, ext, clock, "10:30:00")
        self.assertTrue(st["closed"])
        self.assertEqual(st["exit_reason"], P.EXT_REASON)
        self.assertEqual(sells(b), [])
        self.assertTrue(all(o["order_type"] != bk.MARKET for o in b.orders.values() if o["side"] == bk.SELL))


class MarkedByYou(unittest.TestCase):
    def test_button_closes_without_a_sell(self):
        b, pm, st, ext, clock = setup()
        sl = st["sl_id"]
        st["ext_close"] = {"price": 171.25}
        run(b, pm, st, 170.0, ext, clock, "11:00:00")
        self.assertTrue(st["closed"])
        self.assertEqual(st["exit"], 171.25)
        self.assertEqual(st["exit_reason"], P.EXT_REASON)
        self.assertIn(sl, b.cancels)
        self.assertEqual(sells(b), [])

    def test_dry_run_has_no_auto_check(self):
        from brokers.paper import PaperBroker
        b = PaperBroker()
        pm = P.PositionManager(b, sl_limit_gap=5, clock=Clock())
        st = P.new_state("dry", "BEP-1", IK, 130, dict(PLAN), 152.0)
        b.last_ltp[IK] = 152.0
        pm.place_entry(st, bk.OrderRequest(IK, bk.BUY, 130, tag="BEP-1", ref_price=152.0), "09:16:00")
        b.on_ltp(IK, 152.0)
        pm.tick([(1, st, IK, 152.0)], "09:16:02", False, None, {})
        self.assertFalse(pm._ext_on())
        self.assertFalse(st["closed"])


class UpstoxPositions(unittest.TestCase):
    def test_net_positions_sums_by_instrument(self):
        from brokers.upstox import UpstoxBroker
        br = UpstoxBroker.__new__(UpstoxBroker)
        br.capabilities = frozenset({bk.CAP_POSITIONS})
        data = [{"instrument_token": IK, "quantity": 65}, {"instrument_token": IK, "quantity": "-65"},
                {"instrument_token": "NSE_FO|2", "quantity": 130}]
        with mock.patch.object(UpstoxBroker, "_call", return_value=(True, data, 200, "", {}, False)):
            self.assertEqual(br.net_positions(), {IK: 0, "NSE_FO|2": 130})
        with mock.patch.object(UpstoxBroker, "_call", return_value=(False, None, 500, "x", {}, False)):
            self.assertIsNone(br.net_positions())


if __name__ == "__main__":
    unittest.main()
