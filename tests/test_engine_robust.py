"""Engine robustness (decision 41): new day without a restart, IST stamps, the log counter, one failing step in
the 2 s round, position changes during the position step, the cards file save and the feed forgetting keys."""
import asyncio
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from datetime import datetime
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import bep  # noqa: E402
import common_watch  # noqa: E402
import config  # noqa: E402
import engine as engine_mod  # noqa: E402
import market_feed  # noqa: E402
import market_utils  # noqa: E402
import positions as P  # noqa: E402

IST = market_utils.IST
NAME = next(iter(config.INDEXES))


class _Mon:
    def __init__(self):
        self.resets = 0

    def reset_backfill(self):
        self.resets += 1


def _engine():
    e = engine_mod.Engine.__new__(engine_mod.Engine)
    e.order_log, e.option_ltp, e.lines = [], {}, []
    e.log = e.lines.append
    e.notify = lambda *a, **k: None
    e.bump = lambda *a: None
    e.versions = {"orders": 0}
    e.monitors = {NAME: _Mon()}
    e.bep_upload_text = {NAME: "✅ old"}
    e._bk_busy, e._bk_later = False, []
    return e


class NewDay(unittest.TestCase):
    def test_new_day_reloads_orders_and_forgets_the_bep_csv(self):
        e = _engine()
        e.day = "2026-12-01"
        e.order_log = [{"id": 0, "status": "DRY RUN", "pnl": -2500.0}]
        bep._csv_store(NAME).update({26000: 150.0})
        bep._info_store(NAME).update(loaded_at=IST.localize(datetime(2026, 12, 1, 8, 50)), count=1, filename="x.csv")
        e._load_orders_today = lambda: []
        e.restore_bep = lambda: None
        self.assertFalse(e.new_day(IST.localize(datetime(2026, 12, 1, 23, 59))))
        self.assertTrue(e.new_day(IST.localize(datetime(2026, 12, 2, 0, 0, 2))))
        self.assertEqual(e.order_log, [])                     # yesterday's loss no longer counts
        self.assertEqual(bep._csv_store(NAME), {})
        self.assertIsNone(bep._info_store(NAME)["loaded_at"])
        self.assertEqual(e.bep_upload_text[NAME], "")
        self.assertEqual(e.monitors[NAME].resets, 1)
        self.assertEqual(e.day, "2026-12-02")
        self.assertTrue(any("New day 2026-12-02" in x for x in e.lines))


class Clock(unittest.TestCase):
    def test_stamp_is_ist_on_a_utc_machine(self):
        if not hasattr(time, "tzset"):
            self.skipTest("no tzset")
        old = os.environ.get("TZ")
        os.environ["TZ"] = "UTC"
        time.tzset()
        try:
            stamp = engine_mod._stamp()
            ist = datetime.now(IST)
            got = ist.replace(hour=int(stamp[:2]), minute=int(stamp[3:5]), second=int(stamp[6:8]))
            self.assertLess(abs((ist - got).total_seconds()), 5)
            self.assertTrue(engine_mod.Engine._orders_file().endswith(f"orders_{ist.strftime('%Y-%m-%d')}.csv"))
        finally:
            if old is None:
                os.environ.pop("TZ", None)
            else:
                os.environ["TZ"] = old
            time.tzset()


class LogCount(unittest.TestCase):
    def test_total_keeps_counting_past_the_cap(self):
        e = engine_mod.Engine.__new__(engine_mod.Engine)
        e.log_lines, e.log_total = [], 0
        e.bump = lambda *a: None
        for i in range(1205):
            engine_mod.Engine.log(e, f"line {i}")
        self.assertEqual(len(e.log_lines), 1000)
        self.assertEqual(e.log_total, 1205)
        self.assertTrue(e.log_lines[-1].endswith("line 1204"))


class RoundGuard(unittest.TestCase):
    def test_a_failing_step_does_not_stop_the_positions(self):
        e = _engine()
        e.day = datetime.now(IST).strftime("%Y-%m-%d")
        e.option_ltp_at, e.connected, e.near = None, True, None
        ran = []

        async def ok(label):
            ran.append(label)

        async def boom():
            raise KeyError("strike")
        e.refresh_option_ltps = lambda: ok("ltp")
        e.check_live_watch = boom
        e.check_pending_entries = lambda: ok("pending")
        e.expire_cards = lambda: ok("expire")
        e.check_candle_rules_fast = lambda: ok("candle")
        e.broker_tick = lambda: ok("positions")
        e.warn_other_modes = lambda: None
        e._note_round = lambda *a, **k: None
        with mock.patch.object(market_utils, "is_market_open", return_value=True):
            asyncio.run(e._option_round())
            asyncio.run(e._option_round())
        self.assertIn("positions", ran)
        self.assertEqual(sum("cards error" in x for x in e.lines), 1)   # logged once, not every 2 s


class Deferred(unittest.TestCase):
    def test_exit_asked_during_the_position_step_waits_for_it(self):
        config_mode = config.BROKER_MODE
        config.BROKER_MODE = "dry"
        try:
            e = _engine()
            e._rewrite_orders_file = lambda: None
            st = P.new_state("dry", "BEP-1", "NSE_FO|1", 65, {"sl": None}, 150.0)
            st.update(fill=150.0, fill_qty=65)
            o = {"id": 0, "_bk": st, "detail": ""}
            e._bk_busy = True
            self.assertTrue(e._request_exit(o, "Target"))
            self.assertEqual(st["exit_req"], "")              # not touched while the worker owns the state
            e._bk_busy = False
            e._run_later()
            self.assertEqual(st["exit_req"], "Target")
        finally:
            config.BROKER_MODE = config_mode


class CardsFile(unittest.TestCase):
    def test_parallel_saves_leave_a_valid_file(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(common_watch, "_file",
                                                                   lambda day: os.path.join(d, f"cw_{day}.json")):
            cw = common_watch.CommonWatch(NAME)
            cw.day = "2026-12-01"
            cw.rows = [{"id": i, "index": NAME, "source": "manual", "pad": "x" * 2000} for i in range(50)]
            threads = [threading.Thread(target=cw.save) for _ in range(8)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
            with open(os.path.join(d, "cw_2026-12-01.json"), encoding="utf-8") as f:
                self.assertEqual(len(json.load(f)["rows"]), 50)
            self.assertEqual([x for x in os.listdir(d) if x.endswith(".tmp")], [])


class Feed(unittest.TestCase):
    def test_dropped_key_starts_fresh(self):
        s = market_feed.TickStore(clock=lambda: 1000.0)
        s.add("K", 100.0, 999_000, now=999.0)
        self.assertEqual(s.ltp("K"), 100.0)
        s.drop({"K"})
        self.assertIsNone(s.ltp("K"))
        s.add("K", 90.0, 1_200_000, now=1200.0)                # back later: no close for the time it was away
        self.assertEqual(s.close_at("K", 1100.0, 1.0, now=1201.0), ("none", None))


if __name__ == "__main__":
    unittest.main()
