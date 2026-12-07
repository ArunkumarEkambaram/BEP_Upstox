"""BEP Support on 1 / 3 / 5-min candles (decision 59): the timeframe chosen above the Support board applies
from the moment it is changed; rows found before stay. Nothing is sent: a fake client serves candles built
from one 1-minute series (the user's 25900PE, 7 Dec 2026, BEP 145.40)."""
import os
import sys
import unittest
from datetime import datetime, timedelta
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config  # noqa: E402
import market_utils  # noqa: E402
import support_logic as S  # noqa: E402
from bep_monitor import BepMonitor, support_tf_at  # noqa: E402

IST = market_utils.IST
BEP = 145.40
DAY = IST.localize(datetime(2026, 12, 7, 9, 15))


def t(h, m):
    return DAY.replace(hour=h, minute=m)


def one_minute_series():
    """09:15-12:00: well above BEP, sliding down to 147 by 11:17; 11:18 red touch (low 143.5, close 145.8);
    11:19 green 147.4; then up. 12:00 on: a second touch at 12:05 that fails at 12:08 (close 142)."""
    out = {}
    m = t(9, 15)
    while m < t(12, 30):
        k = int((m - t(9, 15)).total_seconds() // 60)
        if m < t(11, 0):
            c = 165 + (k % 4)                                    # 165-168, far above
        elif m < t(11, 18):
            c = 160 - (m - t(11, 0)).total_seconds() / 60 * 0.75   # 160 -> ~147.3
        else:
            c = 150 + (m - t(11, 18)).total_seconds() / 60 * 0.5
        o, lo, hi = c + 0.3, c - 0.5, c + 0.8
        if m == t(11, 18):
            o, hi, lo, c = 147.2, 147.4, 143.5, 145.8
        elif m == t(11, 19):
            o, hi, lo, c = 145.9, 147.6, 145.2, 147.4
        elif t(11, 20) <= m < t(12, 0):
            lo = max(lo, 147.5)
        elif m >= t(12, 0):
            c, o, hi, lo = 150.0, 150.2, 150.6, 149.6
            if m == t(12, 5):
                o, hi, lo, c = 149.0, 149.2, 145.0, 146.0         # touch and go on 1m
            elif m == t(12, 8):
                o, hi, lo, c = 146.5, 146.8, 141.0, 142.0         # closes below its fail level 145.0
        out[m] = [o, hi, lo, c]
        m += timedelta(minutes=1)
    return out


SERIES = one_minute_series()


def candles(minutes):
    groups = {}
    for m in sorted(SERIES):
        k = int((m - t(9, 15)).total_seconds() // 60)
        start = t(9, 15) + timedelta(minutes=k - k % minutes)
        o, h, lo, c = SERIES[m]
        g = groups.setdefault(start, [o, h, lo, c])
        g[1], g[2], g[3] = max(g[1], h), min(g[2], lo), c
    return [[s.strftime("%Y-%m-%dT%H:%M:00+05:30"), *v, 100, 0] for s, v in sorted(groups.items())]


class FakeClient:
    def __init__(self):
        self.calls = []

    def fetch_intraday_candles(self, ik, minutes=5):
        self.calls.append((ik, minutes))
        if ik == "IDX":
            return [[c[0], 25900, 25900, 25900, 25900, 0, 0] for c in candles(minutes)], None
        return (candles(minutes), None) if ik == "PE" else ([], None)

    def fetch_ce_pe_ltp_for_strikes(self, *a, **k):
        return {}, None

    def fetch_ltp(self, keys):
        return {}, None


class Base(unittest.TestCase):
    def setUp(self):
        self.saved = (config.SUPPORT_TF, config.SUPPORT_TF_LOG)
        for p in (mock.patch.object(market_utils, "option_instrument_keys",
                                    lambda *a, **k: ({25900: {"PE": "PE"}}, None)),
                  mock.patch.object(market_utils, "build_strike_window", lambda ltp, step: [25900]),
                  mock.patch.object(market_utils, "is_market_open", lambda *a, **k: True),
                  mock.patch.dict(config.INDEXES["NIFTY"], {"index_key": "IDX"})):
            p.start()
            self.addCleanup(p.stop)

    def tearDown(self):
        config.SUPPORT_TF, config.SUPPORT_TF_LOG = self.saved

    def monitor(self):
        m = BepMonitor("NIFTY")
        m.bep_fn = lambda client, strike: (BEP, "csv")
        m.scan_all_csv = False
        return m

    def rows(self, m):
        return [(r["time"], r.get("tf", 5), r["state"]) for r in m.support["PE"]]


class LogicTest(unittest.TestCase):
    def test_one_minute_touch_and_go(self):
        """The 11:18 1-min candle: the 11:17 candle stayed clear of BEP, so it is a touch and go."""
        one = timedelta(minutes=1)
        st = S.new_leg_state()
        S.remember(st, 148.3, 147.6, 148.0, t(11, 16))
        S.remember(st, 148.0, 146.8, 147.3, t(11, 17))
        self.assertEqual(S.qualifies(st, BEP, 147.2, 143.5, 145.8, t(11, 18), t(9, 15), one), (2, 143.5))
        # with 5-min spacing the 11:17 candle is not "the one before": no support
        self.assertIsNone(S.qualifies(st, BEP, 147.2, 143.5, 145.8, t(11, 18), t(9, 15)))

    def test_fail_window_is_15_minutes_on_every_timeframe(self):
        self.assertEqual(S.fail_window_minutes(), 15)
        row = {"strike": 1, "state": "green", "resolved": False, "start": t(11, 18), "active_flush_low": 143.5,
               "tf": 1}
        self.assertFalse(S.check_failures([row], 1, t(11, 34), 140, "11:34", 1))     # 16 min later: too late
        self.assertFalse(S.check_failures([row], 1, t(11, 30), 140, "11:30", 5))     # another timeframe
        self.assertTrue(S.check_failures([row], 1, t(11, 33), 140, "11:33", 1))


class TfAtTest(unittest.TestCase):
    def setUp(self):
        self.saved = (config.SUPPORT_TF, config.SUPPORT_TF_LOG)

    def tearDown(self):
        config.SUPPORT_TF, config.SUPPORT_TF_LOG = self.saved

    def test_switch_log(self):
        config.SUPPORT_TF = 1
        config.SUPPORT_TF_LOG = {"date": "2026-12-07", "log": [["00:00:00", 5], ["11:02:30", 1]]}
        self.assertEqual(support_tf_at(t(11, 0)), 5)        # the 5-min 10:55 candle closed before the switch
        self.assertEqual(support_tf_at(t(11, 5)), 1)        # 11:00-11:05 closes after it: not a 5-min row
        self.assertEqual(support_tf_at(t(11, 3)), 1)        # the 1-min 11:02 candle
        self.assertEqual(support_tf_at(t(11, 2) + timedelta(seconds=30)), 5)   # exactly at the switch: old one
        self.assertEqual(support_tf_at(t(11, 3) + timedelta(days=1)), 1)       # another day: the current choice


class MonitorTest(Base):
    def test_five_minutes_all_day(self):
        config.SUPPORT_TF, config.SUPPORT_TF_LOG = 5, {}
        m = self.monitor()
        m.step(FakeClient(), 25900, "2026-12-08", t(15, 45))
        self.assertIn(("11:15", 5, "green"), self.rows(m))
        self.assertFalse(any(tf == 1 for _t, tf, _s in self.rows(m)))

    def test_switch_to_one_minute_from_that_time(self):
        """5 min until 11:02:30, then 1 min: the 11:18 1-min touch is a row, the 5-min 11:15 candle is not."""
        config.SUPPORT_TF = 1
        config.SUPPORT_TF_LOG = {"date": "2026-12-07", "log": [["00:00:00", 5], ["11:02:30", 1]]}
        m = self.monitor()
        c = FakeClient()
        m.step(c, 25900, "2026-12-08", t(15, 45))
        rows = self.rows(m)
        self.assertIn(("11:18", 1, "green"), rows)
        self.assertNotIn(("11:15", 5, "green"), rows)
        self.assertIn(("12:05", 1, "red"), rows)              # the 12:08 1-min close below 145.0 failed it
        self.assertTrue(all(tf == 1 for tm, tf, _s in rows if tm >= "11:02"))
        self.assertIn(("PE", 1), c.calls)
        self.assertEqual(m.board_view()["PE"][0]["tf"], "1m")
        self.assertEqual({r["tf"] for r in m.export_rows()}, {"1m"} | ({"5m"} if any(tf == 5 for _t, tf, _s in rows)
                                                                     else set()))

    def test_live_alert_carries_the_timeframe(self):
        config.SUPPORT_TF = 1
        config.SUPPORT_TF_LOG = {"date": "2026-12-07", "log": [["00:00:00", 5], ["11:02:30", 1]]}
        m = self.monitor()
        m.step(FakeClient(), 25900, "2026-12-08", t(11, 19) + timedelta(seconds=15))
        alerts = m.pop_support_alerts()
        self.assertEqual([(a["time"], a["tf"]) for a in alerts], [("11:18", 1)])

    def test_five_minute_row_keeps_its_fail_check_after_a_switch(self):
        """A 5-min row found just before a switch to 1 min is still checked on 5-min candles in its window."""
        config.SUPPORT_TF, config.SUPPORT_TF_LOG = 5, {}
        m = self.monitor()
        m.step(FakeClient(), 25900, "2026-12-08", t(11, 20) + timedelta(seconds=15))
        self.assertIn(("11:15", 5, "green"), self.rows(m))
        config.SUPPORT_TF = 1
        config.SUPPORT_TF_LOG = {"date": "2026-12-07", "log": [["00:00:00", 5], ["11:21:00", 1]]}
        c = FakeClient()
        m.step(c, 25900, "2026-12-08", t(11, 26) + timedelta(seconds=15))
        self.assertIn(("PE", 5), c.calls)                     # 11:20 5-min candle read for the fail check
        self.assertEqual(m.support["PE"][0]["state"], "green")

    def test_replay_uses_its_own_timeframe(self):
        config.SUPPORT_TF, config.SUPPORT_TF_LOG = 5, {}
        m = self.monitor()
        m.replay, m.tf_fixed = True, 1
        m.step(FakeClient(), 25900, "2026-12-08", t(15, 45))
        self.assertIn(("11:18", 1, "green"), self.rows(m))
        self.assertEqual(m.pop_support_alerts(), [])


class EngineTest(unittest.TestCase):
    def setUp(self):
        self.saved = (config.SUPPORT_TF, config.SUPPORT_TF_LOG)

    def tearDown(self):
        config.SUPPORT_TF, config.SUPPORT_TF_LOG = self.saved

    def test_set_support_tf_logs_the_switch(self):
        import engine as engine_mod
        e = engine_mod.Engine.__new__(engine_mod.Engine)
        e.log_lines, e.versions = [], {"board": 0}
        e.log = e.log_lines.append
        e.bump = lambda *k: None
        config.SUPPORT_TF, config.SUPPORT_TF_LOG = 5, {"date": "2026-12-06", "log": [["00:00:00", 3]]}
        with mock.patch.object(engine_mod.settings_store, "save") as save:
            self.assertTrue(e.set_support_tf(1, t(11, 2) + timedelta(seconds=30)))
            self.assertFalse(e.set_support_tf(1, t(11, 3)))
            self.assertTrue(e.set_support_tf(3, t(13, 0)))
        self.assertEqual(save.call_count, 2)
        self.assertEqual(config.SUPPORT_TF, 3)
        self.assertEqual(config.SUPPORT_TF_LOG, {"date": "2026-12-07",
                                                 "log": [["00:00:00", 5], ["11:02:30", 1], ["13:00:00", 3]]})
        self.assertIn("5-min -> 1-min", e.log_lines[0])


class StarCardTest(unittest.TestCase):
    def test_star_card_takes_the_row_timeframe(self):
        import common_watch
        cw = common_watch.CommonWatch.__new__(common_watch.CommonWatch)
        cw.rows, cw._seq, cw.index = [], 0, "NIFTY"
        cw.save = lambda: None
        cw._roll_day = lambda now: None
        ev = {"strike": 25900, "opt": "PE", "bep": BEP, "close": 145.8, "time": "11:18", "tf": 1}
        row, how = cw.upsert_star(ev, t(11, 19))
        self.assertEqual((how, row["tf"]), ("added", 1))
        failed = cw.sync_star_failures({"PE": [{"strike": 25900, "time": "11:18", "tf": 5, "state": "red"}]})
        self.assertFalse(failed)                               # a 5-min row at the same time is another row
        self.assertTrue(cw.sync_star_failures({"PE": [{"strike": 25900, "time": "11:18", "tf": 1, "state": "red",
                                                       "fail_time": "11:25", "fail_close": 142.0}]}))


if __name__ == "__main__":
    unittest.main()
