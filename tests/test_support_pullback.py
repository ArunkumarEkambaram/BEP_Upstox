"""BEP Support needs the candle before to be clear of BEP (user, 7 Dec): a breakout from below, or a candle
that touched BEP itself, is not "from above". Prices read roughly from the user's 7 Dec 5-min charts."""
import os
import sys
import unittest
from datetime import datetime, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import support_logic as S  # noqa: E402

DAY = datetime(2026, 12, 7, 9, 15)


def run(level, candles, start=DAY):
    """candles = [(o, h, l, c), ...] from `start` (the day starts at 09:15); returns (time, rule, fail)."""
    st, rows = S.new_leg_state(), []

    def add(strike, opt, s, label, lv, close, fail_low, rule):
        rows.append({"strike": strike, "opt": opt, "start": s, "time": label, "state": "green",
                     "resolved": False, "active_flush_low": fail_low, "rule": rule})
    for i, (o, h, l, c) in enumerate(candles):
        s = start + timedelta(minutes=5 * i)
        S.check_failures(rows, 25750, s, c, s.strftime("%H:%M"))
        S.process_candle(st, rows, 25750, "CE", level, o, l, c, s, s.strftime("%H:%M"), DAY, add)
    return [(r["time"], r["rule"], r["active_flush_low"]) for r in rows]


class PullbackTest(unittest.TestCase):
    def test_25750ce_breakout_then_touches_no_row(self):
        # BEP 138.05: 09:15 opens below, 09:20-09:25 close below, 09:30 breaks out, 09:35 touches (the old
        # rule's row) and 09:40 touches again: neither came from clear above
        self.assertEqual(run(138.05, [(124, 146, 98, 141), (141.5, 151, 125, 126), (125, 134, 113, 113.5),
                                      (114, 142, 111, 141.5), (141, 150, 136.6, 148.9),
                                      (148.5, 150, 129, 144.5), (143.5, 152.5, 129, 133),
                                      (134, 141, 125, 128.5)]), [])

    def test_25650ce_first_touch_from_far_above(self):
        # BEP 146.85: all morning well above, 10:10 low 153, 10:15 wicks to 141 and closes 153
        start = DAY.replace(hour=9, minute=55)
        self.assertEqual(run(146.85, [(195, 198, 182, 183), (183, 187, 172, 174), (174, 182, 166, 172),
                                      (178, 181, 153, 154), (157, 160, 141, 153), (153, 176, 152, 175)],
                             start=start), [("10:15", 2, 141)])

    def test_25750pe_breakout_then_pullback_at_1025(self):
        # BEP 94: 09:30-09:50 below, 09:55 breaks out, 10:00-10:20 stay clear above, 10:25 touches
        self.assertEqual(run(94, [(137, 163, 99, 101), (101, 112, 99, 109), (109, 118, 99, 118),
                                  (118, 118, 88, 89), (89, 90, 84, 85), (84, 85, 81, 82), (83, 90, 78, 89),
                                  (89, 95, 84, 93), (90, 101, 90, 101), (101, 105, 98, 101),
                                  (102, 110, 97, 98), (98, 119, 97, 118), (118, 130, 112, 115),
                                  (118, 119, 98, 98.5), (99, 105, 93, 99.5)]), [("10:25", 2, 93)])

    def test_previous_touched_but_closed_above_is_not_from_above(self):
        st = S.new_leg_state()
        S.remember(st, 165, 157, 163, DAY.replace(hour=10, minute=0))     # touched 158, closed above
        self.assertIsNone(S.qualifies(st, 158, 162, 156, 160, DAY.replace(hour=10, minute=5), DAY))
        st = S.new_leg_state()
        S.remember(st, 165, 158.04, 163, DAY.replace(hour=10, minute=0))  # within the 0.05 tolerance
        self.assertIsNone(S.qualifies(st, 158, 162, 156, 160, DAY.replace(hour=10, minute=5), DAY))
        st = S.new_leg_state()
        S.remember(st, 165, 158.1, 163, DAY.replace(hour=10, minute=0))   # clear above
        self.assertEqual(S.qualifies(st, 158, 162, 156, 160, DAY.replace(hour=10, minute=5), DAY), (2, 156))

    def test_failed_breakdown_needs_clear_candle_before_the_dip(self):
        start = DAY.replace(hour=11, minute=5)
        # 11:05 below, 11:10 breaks out from below, 11:15 closes below, 11:20 back above: no row
        self.assertEqual(run(158, [(154, 156, 152, 155), (155, 163, 154, 161), (161, 162, 155, 156),
                                   (156, 160, 154, 159)], start=start), [])
        # 11:10 clear above: failed breakdown, fail = the lowest low of the dip and the reclaim
        self.assertEqual(run(158, [(166, 168, 163, 165), (165, 166, 160, 161), (161, 162, 155, 156),
                                   (156, 160, 154, 159)], start=start), [("11:20", 1, 154)])


if __name__ == "__main__":
    unittest.main()
