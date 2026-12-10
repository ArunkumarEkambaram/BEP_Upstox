"""Pair & ⭐ cards expire (user, 1 Dec): TRIGGERED not placed / PENDING not hit / Limit not filled within
Setup expire_min (15) -> cancelled + expired; partly filled and Manual Entry cards are left alone."""
import asyncio
import collections
import json
import os
import sys
import unittest
from datetime import datetime, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config  # noqa: E402
import engine as engine_mod  # noqa: E402
import market_utils  # noqa: E402
import positions  # noqa: E402
from brokers import base as bk  # noqa: E402


class FakeCW:
    def __init__(self, rows):
        self.rows = rows
        self.saved = 0

    def get(self, rid):
        return next((r for r in self.rows if r["id"] == rid), None)

    def save(self):
        self.saved += 1


def make_engine(rows, orders=()):
    e = engine_mod.Engine.__new__(engine_mod.Engine)
    e.versions = collections.defaultdict(int)
    e.log_lines, e.events, e.event_seq = [], [], 0
    e.watches = {"NIFTY": FakeCW(rows)}
    e.order_log = list(orders)
    e._rewrite_orders_file = lambda: None
    e.cancelled = []

    async def cancel_limit(oid, reason=""):
        e.cancelled.append((oid, reason))
        return {"status": "sent"}
    e.cancel_limit = cancel_limit
    return e


T0 = market_utils.IST.localize(datetime(2026, 12, 1, 11, 0, 0))


def run(e, now):
    saved = engine_mod.Engine.active
    engine_mod.Engine.active = lambda s: ["NIFTY"]
    try:
        asyncio.run(e.expire_cards(now))
    finally:
        engine_mod.Engine.active = saved


class ExpireTest(unittest.TestCase):
    def test_triggered_not_placed(self):
        r = {"id": 1, "source": "star", "strike": 25900, "opt": "CE", "status": "triggered", "order_status": ""}
        m = {"id": 2, "source": "manual", "strike": 25900, "opt": "CE", "status": "triggered", "order_status": ""}
        e = make_engine([r, m])
        run(e, T0)                                              # clock starts
        self.assertEqual(r["trig_at"], T0.isoformat())
        run(e, T0 + timedelta(minutes=14, seconds=50))
        self.assertNotIn("expired", r)
        run(e, T0 + timedelta(minutes=15))
        self.assertEqual(r["status"], "expired")
        self.assertIn("not placed within 15 min", r["expire_why"])
        self.assertNotIn("expired", m)                          # Manual Entry untouched
        self.assertNotIn("trig_at", m)

    def test_pending_not_hit(self):
        r = {"id": 3, "source": "pair", "kind": "pair", "ce_strike": 25900, "pe_strike": 25900, "ce_price": 150.0,
             "pe_price": 150.0, "status": "triggered", "order_status": "PENDING",
             "pending": {"price": 150.0, "dir": "below", "armed_at": "11:00:00"}}
        e = make_engine([r])
        run(e, T0 + timedelta(minutes=10))
        self.assertEqual(r["order_status"], "PENDING")
        run(e, T0 + timedelta(minutes=15, seconds=2))
        self.assertEqual((r["order_status"], r["status"]), ("", "expired"))
        self.assertIsNone(r["pending"])

    def _limit(self, fill=None):
        st = positions.new_state("dry", "BEP-1", "NSE_FO|1", 65, {}, 144.0)
        st.update(entry_id="E", entry_st=bk.OPEN, etype=bk.LIMIT, eprice=144.0)
        if fill is not None:
            st.update(fill=fill, fill_qty=65)
        o = {"id": 12, "time": "11:00:00", "index": "NIFTY", "strike": 25800, "opt": "CE", "status": "DRY RUN",
             "bk": json.dumps(st)}
        r = {"id": 4, "source": "star", "strike": 25800, "opt": "CE", "status": "triggered",
             "order_status": "DRY RUN", "order_id": 12}
        return o, r

    def test_limit_not_filled(self):
        saved = config.BROKER_MODE
        config.BROKER_MODE = "dry"
        try:
            o, r = self._limit()
            e = make_engine([r], [o])
            run(e, T0 + timedelta(minutes=16))
            self.assertEqual(e.cancelled, [(12, "not filled within 15 min")])
            self.assertTrue(r["expired"])
        finally:
            config.BROKER_MODE = saved

    def test_partly_filled_left_alone(self):
        saved = config.BROKER_MODE
        config.BROKER_MODE = "dry"
        try:
            o, r = self._limit(fill=143.5)
            e = make_engine([r], [o])
            run(e, T0 + timedelta(minutes=30))
            self.assertEqual(e.cancelled, [])
            self.assertNotIn("expired", r)
        finally:
            config.BROKER_MODE = saved

    def test_market_close(self):
        """A card triggered at 15:30 (15 min not reached by 15:45) expires at the close; a PENDING one is left."""
        r = {"id": 1, "source": "pair", "kind": "pair", "ce_strike": 25900, "pe_strike": 26000, "ce_price": 101.0, "pe_price": 101.0,
             "status": "triggered",
             "order_status": ""}
        p = {"id": 2, "source": "star", "strike": 25850, "opt": "CE", "status": "triggered", "order_status": "PENDING",
             "pending": {"price": 130.0, "dir": "below", "armed_at": "15:30:00"}}
        e = make_engine([r, p])
        t = market_utils.IST.localize(datetime(2026, 12, 1, 15, 30, 14))
        run(e, t)
        run(e, t + timedelta(minutes=14))                       # 15:44:14: market still open (close 15:45, 77)
        self.assertNotIn("expired", r)
        run(e, market_utils.IST.localize(datetime(2026, 12, 1, 15, 45, 0)))
        self.assertEqual(r["status"], "expired")
        self.assertIn("before the market closed", r["expire_why"])
        self.assertNotIn("expired", p)

    def test_zero_is_never(self):
        saved = config.AUTO_ORDER["NIFTY"].get("expire_min", 15)
        config.AUTO_ORDER["NIFTY"]["expire_min"] = 0
        try:
            r = {"id": 1, "source": "star", "strike": 25900, "opt": "CE", "status": "triggered", "order_status": ""}
            e = make_engine([r])
            run(e, T0)
            run(e, T0 + timedelta(hours=2))
            self.assertNotIn("expired", r)
        finally:
            config.AUTO_ORDER["NIFTY"]["expire_min"] = saved


if __name__ == "__main__":
    unittest.main()
