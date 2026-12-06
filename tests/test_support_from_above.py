"""BEP Support = a test of BEP from above (user, 6 Dec). Prices are read roughly from the user's 25800PE
charts with BEP 158; only their side of BEP matters."""
import os
import sys
import unittest
from datetime import datetime, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import support_logic as S  # noqa: E402

BEP = 158.0
DAY = datetime(2026, 12, 3, 9, 15)


def run(candles, first=DAY, start=DAY):
    """candles = [(o, h, l, c), ...] from `start`; returns the rows added."""
    st, rows = S.new_leg_state(), []

    def add(strike, opt, s, label, level, close, fail_low, rule):
        rows.append({"strike": strike, "opt": opt, "start": s, "time": label, "state": "green",
                     "resolved": False, "active_flush_low": fail_low, "rule": rule})
    for i, (o, h, l, c) in enumerate(candles):
        s = start + timedelta(minutes=5 * i)
        S.check_failures(rows, 25800, s, c, s.strftime("%H:%M"))
        S.process_candle(st, rows, 25800, "PE", BEP, o, l, c, s, s.strftime("%H:%M"), first, add)
    return rows


class FromAboveTest(unittest.TestCase):
    def test_3dec_cross_from_below_is_not_support(self):
        # all morning below BEP, 09:45 opens below and closes above: a breakout
        rows = run([(156, 157, 146, 147), (147, 152, 145, 151), (151, 151, 146, 147), (147, 149, 145, 148),
                    (148, 152, 147, 151), (151, 155, 150, 154), (154, 162, 153, 161), (161, 166, 160, 165)])
        self.assertEqual(rows, [])

    def test_3dec_later_pullback_one_candle_below_is_support(self):
        # 11:10 above, 11:15 closes below, 11:20 closes back above -> failed breakdown, fail = lowest low
        start = DAY.replace(hour=11, minute=5)
        rows = run([(166, 168, 163, 165), (165, 166, 160, 161), (161, 162, 155, 156), (156, 160, 154, 159)],
                   start=start)
        self.assertEqual([(r["time"], r["rule"], r["active_flush_low"]) for r in rows], [("11:20", 1, 154)])

    def test_two_candles_below_is_a_breakout(self):
        start = DAY.replace(hour=11, minute=5)
        rows = run([(166, 168, 163, 165), (165, 166, 156, 157), (157, 158, 155, 156), (156, 160, 155, 159)],
                   start=start)
        self.assertEqual(rows, [])

    def test_4dec_red_touch_from_above(self):
        # 10:40 closes above, 10:45 red wicks below BEP and closes above
        start = DAY.replace(hour=10, minute=40)
        rows = run([(166, 167, 160, 161), (161, 162, 155, 159)], start=start)
        self.assertEqual([(r["time"], r["rule"], r["active_flush_low"]) for r in rows], [("10:45", 2, 155)])

    def test_1dec_failed_breakdown_from_the_open(self):
        # 09:15 opens and closes above, 09:20 above, 09:25 closes below, 09:30 closes back above
        rows = run([(175, 177, 165, 167), (167, 168, 164, 166), (166, 167, 156, 157), (157, 161, 152, 160)])
        self.assertEqual([(r["time"], r["rule"], r["active_flush_low"]) for r in rows], [("09:30", 1, 152)])

    def test_0915_open_above_dip_closing_below_then_back(self):
        rows = run([(165, 166, 154, 156), (156, 161, 153, 160)])
        self.assertEqual([(r["time"], r["rule"], r["active_flush_low"]) for r in rows], [("09:20", 1, 153)])

    def test_0915_open_above_touch(self):
        self.assertEqual([r["time"] for r in run([(165, 166, 157, 162)])], ["09:15"])
        self.assertEqual(run([(150, 166, 149, 162)]), [])        # opened below BEP: a breakout

    def test_gap_in_history_no_support(self):
        st = S.new_leg_state()
        S.remember(st, 165, 160, 163, DAY.replace(hour=10, minute=0))
        self.assertIsNone(S.qualifies(st, BEP, 162, 157, 160, DAY.replace(hour=10, minute=10), DAY))
        self.assertEqual(S.qualifies(st, BEP, 162, 157, 160, DAY.replace(hour=10, minute=5), DAY), (2, 157))

    def test_fail_window(self):
        start = DAY.replace(hour=10, minute=40)
        rows = run([(166, 167, 160, 161), (161, 162, 155, 159), (159, 160, 153, 154)], start=start)
        self.assertEqual(rows[0]["state"], "red")


if __name__ == "__main__":
    unittest.main()


class MonitorSeedTest(unittest.TestCase):
    def test_strike_entering_window_uses_fetched_candles(self):
        import market_utils
        from bep_monitor import BepMonitor
        ist = market_utils.IST
        m = BepMonitor("NIFTY")
        m.get_bep = lambda client, strike: (BEP, "csv")
        m.first_start = ist.localize(DAY)
        s1040 = ist.localize(DAY.replace(hour=10, minute=40))
        s1045 = s1040 + timedelta(minutes=5)
        key = lambda s: s.strftime("%Y-%m-%dT%H:%M") + ":00+05:30"  # noqa: E731
        candles = [[key(s1040), 166, 167, 160, 161, 0], [key(s1045), 161, 162, 155, 159, 0]]
        m.candle_windows[s1045] = {25800}
        m.candle_atm[s1045] = 25800
        res = m._evaluate_leg(None, 25800, "PE", "IK", s1045, "10:45", {"IK": candles}, s1045 + timedelta(minutes=5))
        self.assertEqual(res, "changed")
        self.assertEqual([(r["time"], r["rule"]) for r in m.support["PE"]], [("10:45", 2)])
        self.assertEqual(m.first_found["PE"], 25800)
