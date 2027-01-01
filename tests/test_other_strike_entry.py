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
        self.assertIn("25200PE \u2265 124.29", common_watch.CommonWatch.status_text(r))


class CloseTest(EntryTest):
    """Decision 115: Close above / Close below (a candle of the watched strike closes past the level)."""

    def _at(self, e, hh, mm, sec=0):
        import datetime as dt
        t = engine_mod.market_utils.IST.localize(dt.datetime(2027, 1, 1, hh, mm, sec))
        return mock.patch.object(engine_mod, "_now", lambda: t)

    def _feed(self, e, price_before_boundary, boundary_hm):
        import datetime as dt
        b = engine_mod.market_utils.IST.localize(dt.datetime(2027, 1, 1, *boundary_hm)).timestamp()
        e.feed = market_feed.MarketFeed(e.log, clock=lambda: b + 5)
        e.feed.connected, e.feed.last_msg = True, b + 5
        e.feed.store.add("NSE_FO|2", 100.0, int((b - 400) * 1000), b - 400)        # seen since before
        e.feed.store.add("NSE_FO|2", price_before_boundary, int((b - 3) * 1000), b - 3)
        e.feed.store.add("NSE_FO|2", 1.0, int((b + 2) * 1000), b + 2)              # a later trade decides the close
        e.option_ik = {("NIFTY", 25200, "PE"): "NSE_FO|2"}

    def _arm(self, e, cw, direction, at):
        r = cw.add_manual(25200, "CE", 1, watch={**WATCH, "dir": direction, "tf": 5})
        with self._at(e, *at):
            e.arm_watch_entry("NIFTY", r["id"])
        return r

    def test_close_above_needs_a_candle_close(self):
        e, cw = self._engine()
        r = self._arm(e, cw, "close_above", (10, 2))            # armed inside the 10:00 candle
        self.assertEqual(r["pending"]["tf"], 5)
        e.option_ltp[("NIFTY", 25200, "PE")] = 130.0            # the price above the level does NOT fire it
        with self._at(e, 10, 3):
            asyncio.run(e.check_pending_entries())
        self.assertEqual(e.placed, [])
        self._feed(e, 124.0, (10, 5))                           # 10:05 candle closes below the level: no entry
        with self._at(e, 10, 5, 6):
            asyncio.run(e.check_pending_entries())
        self.assertEqual(e.placed, [])
        self._feed(e, 125.0, (10, 10))                          # 10:10 candle closes above: entry
        with self._at(e, 10, 10, 6):
            asyncio.run(e.check_pending_entries())
            asyncio.run(e.check_pending_entries())
        self.assertEqual(len(e.placed), 1)
        self.assertIn("5m candle closed above 124.29", e.placed[0][1])

    def test_close_below_and_the_candle_before_arming_is_ignored(self):
        e, cw = self._engine()
        self._arm(e, cw, "close_below", (10, 7))
        self._feed(e, 100.0, (10, 5))                           # the 10:05 candle closed before arming: ignored
        with self._at(e, 10, 7, 30):
            asyncio.run(e.check_pending_entries())
        self.assertEqual(e.placed, [])
        self._feed(e, 100.0, (10, 10))
        with self._at(e, 10, 10, 6):
            asyncio.run(e.check_pending_entries())
        self.assertEqual(len(e.placed), 1)

    def test_rule_and_texts(self):
        import exit_rules
        r = exit_rules.form_rule("tgt", "OTHERTOUCH", 60, {"strike": 25500, "opt": "PE"}, "close_below", 3)
        self.assertEqual((r["dir"], r["tf"]), ("close_below", 3))
        self.assertFalse(exit_rules.touch_hit(r, 10))           # the live price never decides a close rule
        self.assertTrue(exit_rules.candle_hit("close_below", 60, 59.9))
        self.assertFalse(exit_rules.candle_hit("close_below", 60, 60))
        self.assertIn("3m candle close below 60", exit_rules.describe(r))
        self.assertEqual(exit_rules.touch_text("above"), "\u2265 ")
        self.assertIsNone(exit_rules.form_rule("tgt", "OTHERTOUCH", 60, {"strike": 1, "opt": "PE"}, "below")["tf"])


if __name__ == "__main__":
    unittest.main()
