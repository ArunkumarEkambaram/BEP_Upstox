"""Decision 114: entry on another strike's touch (Manual Entry Order = Other strike)."""
import asyncio
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import common_watch  # noqa: E402
import engine as engine_mod  # noqa: E402
import market_feed  # noqa: E402

WATCH = {"strike": 25200, "opt": "PE", "level": 124.29, "dir": "above"}


class EntryTest(unittest.TestCase):
    def _engine(self):
        e = engine_mod.Engine.__new__(engine_mod.Engine)
        e.logs, e.placed = [], []
        e.log = e.logs.append
        e.notify = lambda *a, **k: None
        e.bump = lambda *a: None
        e.feed = market_feed.MarketFeed(e.log)
        e.option_ltp, e.option_ik = {}, {}
        cw = common_watch.CommonWatch.__new__(common_watch.CommonWatch)
        cw.rows, cw._seq, cw.index = [], 0, "NIFTY"
        cw.save = lambda: None
        cw._roll_day = lambda now: None
        cw.get = lambda i: next((r for r in cw.rows if r["id"] == i), None)
        e.watches = {"NIFTY": cw}
        e.card_indexes = lambda: ["NIFTY"]
        e.active = lambda: ["NIFTY"]

        async def place(name, rid, fill_ltp=None, entry_note="", entry=None):
            e.placed.append((rid, entry_note))
            cw.get(rid)["order_status"] = "SENT"
            return {"status": "sent"}
        e.place_watch_order = place
        return e, cw

    def _card(self, e, cw, **w):
        r = cw.add_manual(25200, "CE", 1, watch={**WATCH, **w})
        e.arm_watch_entry("NIFTY", r["id"])
        return r

    def test_card_keeps_the_watch(self):
        e, cw = self._engine()
        r = cw.add_manual(25200, "CE", 1, watch=WATCH)
        self.assertEqual(r["entry_watch"], WATCH)
        self.assertIsNone(r["entry_price"])

    def test_fires_on_touch_once(self):
        e, cw = self._engine()
        r = self._card(e, cw)
        self.assertEqual(r["order_status"], "PENDING")
        self.assertEqual(r["pending"]["watch"], {"strike": 25200, "opt": "PE"})
        e.option_ltp[("NIFTY", 25200, "CE")] = 90.0             # the bought leg's own price is not the trigger
        e.option_ltp[("NIFTY", 25200, "PE")] = 124.0
        with mock.patch.object(engine_mod, "_now", lambda: engine_mod.market_utils.IST.localize(
                __import__("datetime").datetime(2027, 1, 1, 10, 0))):
            asyncio.run(e.check_pending_entries())
            self.assertEqual(e.placed, [])
            e.option_ltp[("NIFTY", 25200, "PE")] = 124.29
            asyncio.run(e.check_pending_entries())
            asyncio.run(e.check_pending_entries())
        self.assertEqual(len(e.placed), 1)
        self.assertIn("25200PE touched 124.29", e.placed[0][1])

    def test_below_and_already_past_fires_at_once(self):
        e, cw = self._engine()
        self._card(e, cw, dir="below")
        e.option_ltp[("NIFTY", 25200, "PE")] = 100.0            # already at or below the level
        with mock.patch.object(engine_mod, "_now", lambda: engine_mod.market_utils.IST.localize(
                __import__("datetime").datetime(2027, 1, 1, 10, 0))):
            asyncio.run(e.check_pending_entries())
        self.assertEqual(len(e.placed), 1)

    def test_no_price_waits_with_one_log_line(self):
        e, cw = self._engine()
        self._card(e, cw)
        with mock.patch.object(engine_mod, "_now", lambda: engine_mod.market_utils.IST.localize(
                __import__("datetime").datetime(2027, 1, 1, 10, 0))):
            asyncio.run(e.check_pending_entries())
            asyncio.run(e.check_pending_entries())
        self.assertEqual(e.placed, [])
        self.assertEqual(len([x for x in e.logs if "no live price" in x]), 1)

    def test_watch_keys_and_status_text(self):
        e, cw = self._engine()
        r = self._card(e, cw)
        self.assertEqual(e._pending_watch_keys(), {("NIFTY", 25200, "PE")})
        self.assertIn("25200PE at or above 124.29", common_watch.CommonWatch.status_text(r))


if __name__ == "__main__":
    unittest.main()
