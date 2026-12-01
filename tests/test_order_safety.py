"""Order safety (decision 40): no-reply orders, rejected SL / exit counting, an exit that cancelled the SL,
partly filled SELLs, an SL limit gapped through, no slicing, and positions of another mode after a restart."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import positions as P                         # noqa: E402
from brokers import base as bk                # noqa: E402
from brokers.paper import PaperBroker         # noqa: E402

IK = "NSE_FO|1"
PLAN = {"sl": {"type": "POINT", "value": 17}, "tgt": None, "trail": None}


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


class LiveLike(PaperBroker):
    """A paper broker that looks like Live (order book, no on_ltp from the manager) and can misbehave:
    no_reply = "placed" (the order is at the exchange, the reply is lost) / "lost" (nothing placed, no reply);
    refuse = {"modify", "place_sell", "place_sl"} for refusals; book_down = order book unreadable."""
    mode = "live"

    def __init__(self):
        super().__init__()
        self.no_reply, self.refuse, self.book_down, self.places = None, set(), False, []

    def place(self, req):
        self.places.append((req.side, req.order_type, req.quantity))
        if req.side == bk.SELL and req.order_type == bk.MARKET and "place_sell" in self.refuse:
            return bk.OrderResult(False, message="refused: RMS")
        if req.order_type in (bk.SL, bk.SLM) and req.side == bk.SELL and "place_sl" in self.refuse:
            return bk.OrderResult(False, message="refused: SL")
        how, self.no_reply = self.no_reply, None
        if how == "lost":
            return bk.OrderResult(False, message="no reply from Upstox (ReadTimeout)", uncertain=True)
        res = super().place(req)
        if how == "placed":
            return bk.OrderResult(False, message="no reply from Upstox (ReadTimeout)", uncertain=True)
        return res

    def modify(self, order_id, **kw):
        if "modify" in self.refuse:
            return bk.OrderResult(False, [order_id], "modify refused")
        return super().modify(order_id, **kw)

    def order_book(self):
        return None if self.book_down else super().order_book()

    def set_status(self, oid, status, filled=0, avg=0.0):
        o = self.orders[oid]
        o.update(status=status, filled_qty=filled, avg_price=avg)


def start(b=None, ltp=152.0, clock=None, plan=None):
    b = b or LiveLike()
    pm = P.PositionManager(b, sl_limit_gap=5, clock=clock or Clock())
    st = P.new_state(b.mode, "BEP-1", IK, 130, dict(plan or PLAN), ltp)
    b.last_ltp[IK] = ltp
    res = pm.place_entry(st, bk.OrderRequest(IK, bk.BUY, 130, tag="BEP-1", ref_price=ltp), "09:16:00")
    return b, pm, st, res


def tick(b, pm, st, ltp, t="09:16:02", eod=False):
    b.on_ltp(IK, ltp)
    return pm.tick([(1, st, IK, ltp)], t, eod)


def kinds(ev):
    return [e["kind"] for e in ev]


def buys(b):
    return [p for p in b.places if p[0] == bk.BUY]


class NoReply(unittest.TestCase):
    def test_entry_no_reply_but_placed_is_adopted(self):
        b = LiveLike()
        b.no_reply = "placed"
        b, pm, st, res = start(b)
        self.assertFalse(res.ok)
        self.assertTrue(st["unsure"] and not st["closed"])
        ev = tick(b, pm, st, 152)
        self.assertIsNone(st["unsure"])
        self.assertTrue(st["entry_id"])
        ev += tick(b, pm, st, 152, "09:16:04")
        self.assertIn("fill", kinds(ev))
        self.assertTrue(st["sl_id"])                     # the position is protected
        self.assertEqual(len(buys(b)), 1)                # and nothing was bought twice

    def test_entry_no_reply_not_placed_fails_after_two_books(self):
        b = LiveLike()
        b.no_reply = "lost"
        b, pm, st, _ = start(b)
        ev = tick(b, pm, st, 152)
        self.assertTrue(st["unsure"])                    # one book without it: still checking
        ev += tick(b, pm, st, 152, "09:16:04")
        self.assertIn("failed", kinds(ev))
        self.assertEqual(st["closed"], "entry not placed")
        self.assertEqual(len(buys(b)), 1)

    def test_exit_no_reply_not_sent_twice(self):
        b, pm, st, _ = start()
        tick(b, pm, st, 152)
        b.refuse.add("modify")                           # SL -> MARKET refused: cancel + SELL path
        b.no_reply = "placed"                            # the SELL reaches the exchange, the reply is lost
        P.PositionManager.request_exit(st, "Target", "09:20:00")
        tick(b, pm, st, 200, "09:20:00")
        self.assertEqual(st["unsure"]["what"], "exit")
        ev = tick(b, pm, st, 200, "09:20:02")            # found in the book -> carried on with, then filled
        ev += tick(b, pm, st, 200, "09:20:04")
        sells = [p for p in b.places if p[0] == bk.SELL and p[1] == bk.MARKET]
        self.assertEqual(len(sells), 1)                  # never a second SELL (no short)
        self.assertIn("exit", kinds(ev))
        self.assertEqual(st["exit"], 200.0)

    def test_sl_no_reply_adopted_not_doubled(self):
        b, pm, st, _ = start()
        b.no_reply = None
        tick(b, pm, st, 152)                             # fill
        # make the first SL placement lose its reply
        first_sl = st["sl_id"]
        b.orders[first_sl]["status"] = bk.CANCELLED      # (cancelled outside the app)
        b.no_reply = "placed"
        tick(b, pm, st, 152, "09:16:04")                 # SL re-placed, reply lost
        self.assertEqual(st["unsure"]["what"], "sl")
        tick(b, pm, st, 152, "09:16:06")
        self.assertIsNone(st["unsure"])
        sls = [o for o in b.orders.values() if o["order_type"] == bk.SLM and o["status"] != bk.CANCELLED]
        self.assertEqual(len(sls), 1)
        self.assertEqual(st["sl_id"], sls[0]["order_id"])

    def test_book_unreadable_alerts_once_and_sends_nothing(self):
        clock = Clock()
        b = LiveLike()
        b.no_reply = "lost"
        b, pm, st, _ = start(b, clock=clock)
        b.book_down = True
        tick(b, pm, st, 152)
        clock.t += P.UNSURE_ALERT_SEC + 1
        ev = tick(b, pm, st, 152, "09:16:20")
        ev += tick(b, pm, st, 152, "09:16:22")
        self.assertEqual(kinds(ev).count("alert"), 1)
        self.assertEqual(len(b.places), 1)


class Refusals(unittest.TestCase):
    def test_rejected_sl_counts_and_alerts(self):
        b, pm, st, _ = start()
        tick(b, pm, st, 152)
        ev = []
        for i in range(5):
            if st.get("sl_id"):
                b.set_status(st["sl_id"], bk.REJECTED)
            ev += tick(b, pm, st, 152, f"09:17:0{i}")
        self.assertEqual(st["alert"], "NO SL")
        self.assertEqual(kinds(ev).count("alert"), 1)

    def test_refused_sell_after_cancelled_sl_puts_the_sl_back(self):
        clock = Clock()
        b, pm, st, _ = start(clock=clock)
        tick(b, pm, st, 152)
        self.assertEqual(st["sl_trg"], 135.0)
        b.refuse.update({"modify", "place_sell"})
        P.PositionManager.request_exit(st, "Target", "09:20:00")
        tick(b, pm, st, 160, "09:20:00")
        self.assertTrue(st["sl_id"])                     # SL back at the exchange
        self.assertEqual(st["sl_trg"], 135.0)
        live_sl = [o for o in b.orders.values() if o["order_type"] in (bk.SL, bk.SLM) and o["status"] not in bk.FINAL]
        self.assertEqual(len(live_sl), 1)
        for i in range(6):                               # keeps trying (slower after EXIT_TRIES), alert once
            clock.t += P.EXIT_RETRY_EVERY + 1
            tick(b, pm, st, 160, f"09:20:{10 + i}")
        self.assertEqual(st["alert"], "EXIT FAILED")
        b.refuse.clear()
        clock.t += P.EXIT_RETRY_EVERY + 1
        ev = tick(b, pm, st, 160, "09:21:00")
        ev += tick(b, pm, st, 160, "09:21:02")
        self.assertIn("exit", kinds(ev))

    def test_rejected_exit_counts_a_try(self):
        b, pm, st, _ = start()
        tick(b, pm, st, 152)
        P.PositionManager.request_exit(st, "Target", "09:20:00")

        def modify_open(oid, **kw):                      # accepted, still open at the exchange
            b.orders[oid].update(order_type=bk.MARKET, status=bk.OPEN)
            return bk.OrderResult(True, [oid])
        b.modify = modify_open
        pm.tick([(1, st, IK, None)], "09:20:00")
        self.assertTrue(st["exit_id"])
        b.set_status(st["exit_id"], bk.REJECTED)
        pm.tick([(1, st, IK, None)], "09:20:02")
        self.assertEqual(st["exit_tries"], 1)


class PartFills(unittest.TestCase):
    def test_sl_partly_filled_then_cancelled(self):
        b, pm, st, _ = start()
        tick(b, pm, st, 152)
        b.set_status(st["sl_id"], bk.CANCELLED, filled=65, avg=134.0)
        ev = tick(b, pm, st, 140, "09:17:00")
        self.assertEqual(P.held(st), 65)
        self.assertIn("partial", kinds(ev))
        self.assertEqual(b.orders[st["sl_id"]]["quantity"], 65)   # the new SL is for what is left

    def test_exit_partly_filled_then_cancelled_sells_only_the_rest(self):
        b, pm, st, _ = start()
        tick(b, pm, st, 152)
        b.refuse.add("modify")
        P.PositionManager.request_exit(st, "Target", "09:20:00")
        b.last_ltp.pop(IK)
        b.places.clear()
        orig = PaperBroker.place

        def place_open(req):                              # the SELL stays open (no LTP to fill)
            b.places.append((req.side, req.order_type, req.quantity))
            oid = b._new_id()
            b.orders[oid] = {"order_id": oid, "instrument_key": IK, "side": req.side, "quantity": req.quantity,
                             "order_type": req.order_type, "price": 0.0, "trigger_price": 0.0, "tag": req.tag,
                             "status": bk.OPEN, "filled_qty": 0, "pending_qty": req.quantity, "avg_price": 0.0,
                             "triggered": False, "seen_before": False}
            return bk.OrderResult(True, [oid])
        b.place = place_open
        pm.tick([(1, st, IK, None)], "09:20:00")
        b.set_status(st["exit_id"], bk.CANCELLED, filled=65, avg=199.0)
        pm.tick([(1, st, IK, None)], "09:20:02")
        self.assertEqual(P.held(st), 65)
        self.assertEqual(b.places[-1], (bk.SELL, bk.MARKET, 65))  # only the 65 still held
        b.place = orig.__get__(b)


class SlLimitGap(unittest.TestCase):
    def test_price_below_sl_limit_exits(self):
        b, pm, st, _ = start()
        tick(b, pm, st, 152)
        # the SL is an SL LIMIT 135 -> 130 (after an SL-M refusal) and the price gaps to 128 without a fill
        b.orders[st["sl_id"]].update(order_type=bk.SL, price=130.0)
        st.update(sl_kind=bk.SL, sl_limit=130.0)
        b.orders[st["sl_id"]]["status"] = bk.OPEN
        b.orders[st["sl_id"]]["triggered"] = True
        b.last_ltp[IK] = 128.0
        self.assertTrue(P.exit_due(st, 128.0))
        ev = pm.tick([(1, st, IK, 128.0)], "09:30:00")
        self.assertEqual(st["exit_req"], "SL")
        ev += pm.tick([(1, st, IK, 128.0)], "09:30:02")
        self.assertIn("exit", kinds(ev))


class Upstox(unittest.TestCase):
    def test_no_slicing_and_empty_ids_uncertain(self):
        from brokers.upstox import UpstoxBroker

        class Resp:
            status_code = 200
            text = ""

            def __init__(self, data):
                self._d = data

            def json(self):
                return self._d

        class Sess:
            def __init__(self):
                self.bodies = []

            def request(self, method, url, **kw):
                self.bodies.append(kw.get("json"))
                return Resp({"status": "success", "data": {"order_ids": []}})

        sess = Sess()
        u = UpstoxBroker(lambda: "token", session=sess)
        res = u.place(bk.OrderRequest(IK, bk.BUY, 65, tag="BEP-1"))
        self.assertFalse(res.ok)
        self.assertTrue(res.uncertain)                   # accepted without an ID: look it up, don't re-send
        self.assertIs(sess.bodies[0]["slice"], False)



class EngineSide(unittest.TestCase):
    def setUp(self):
        import config
        self.config = config
        self.saved = (config.BROKER_MODE, config.AUTO_ORDER_PAUSED)
        config.AUTO_ORDER_PAUSED = False

    def tearDown(self):
        self.config.BROKER_MODE, self.config.AUTO_ORDER_PAUSED = self.saved

    def _engine(self, rows=None):
        import engine as engine_mod
        e = engine_mod.Engine.__new__(engine_mod.Engine)
        e.order_log = rows or []
        e.option_ltp = {}
        e.logs, e.notes = [], []
        e.log = e.logs.append
        e.notify = lambda *a, **k: e.notes.append(a[0])
        return e

    def test_no_reply_entry_is_kept_as_a_position(self):
        import asyncio
        import engine as engine_mod
        self.config.BROKER_MODE = "live"
        b = LiveLike()
        b.no_reply = "placed"
        e = self._engine()
        e._order_plan = lambda s: dict(PLAN)
        e._tag_seq = 0
        e.broker = b
        e._manager = lambda: P.PositionManager(b, sl_limit_gap=5, clock=Clock())

        async def key(*a):
            return IK, ""
        e.option_key = key
        e._live_count_today = lambda: 0
        name = next(iter(self.config.AUTO_ORDER))
        sig = {"index": name, "opt": "CE", "strike": 26000, "ltp": 150.0, "kind": "manual", "params": {"qty": 1},
               "kind_label": "Manual entry", "loss_ok": True}
        orig = engine_mod.run.io_bound

        async def direct(fn, *a):
            return fn(*a)
        engine_mod.run.io_bound = direct
        try:
            res = asyncio.run(e.place_entry(sig))
        finally:
            engine_mod.run.io_bound = orig
        self.assertEqual(res["status"], "sent")               # tracked, not FAILED (⚡ again would buy twice)
        self.assertTrue(res["bk"]["unsure"])
        self.assertIn("NO REPLY", res["detail"])
        self.assertTrue(any("no reply" in n for n in e.notes))

    def test_other_mode_positions_are_reported_once(self):
        self.config.BROKER_MODE = "dry"
        live = P.new_state("live", "BEP-1", IK, 65, dict(PLAN), 150.0)
        live.update(fill=150.0, fill_qty=65)
        closed = dict(live, closed="SL")
        dry = P.new_state("dry", "BEP-2", IK, 65, dict(PLAN), 150.0)
        dry.update(fill=150.0, fill_qty=65)
        e = self._engine([{"id": 0, "_bk": live}, {"id": 1, "_bk": closed}, {"id": 2, "_bk": dry}])
        self.assertEqual(e.other_mode_open(), {"live": 1})
        e.warn_other_modes()
        e.warn_other_modes()
        self.assertEqual(len(e.notes), 1)                     # one notification, not every 2 s
        self.config.BROKER_MODE = "live"
        self.assertEqual(e.other_mode_open(), {"dry": 1})    # a Dry-run position is not warned about
        e.warn_other_modes()
        self.assertEqual(len(e.notes), 1)


if __name__ == "__main__":
    unittest.main()
