"""Option support / resistance levels (sr_levels.py, decision 108). The two 137 cases are read off the 25100 PE / CE
5-minute charts of 31 Dec 2026 (no candle export was available: highs / lows are estimated from the pictures)."""
import unittest
from datetime import datetime, timedelta

import sr_levels


def mk(start, rows):
    """rows: (high, low, close) per 5-minute bar from `start` (HH:MM) -> bars as sr_levels.bars() gives them."""
    t = datetime(2026, 12, 31, int(start[:2]), int(start[3:]))
    out = []
    for i, (h, l, c) in enumerate(rows):
        b = t + timedelta(minutes=5 * i)
        out.append({"time": b.strftime("%H:%M"), "t": b, "o": c, "h": h, "l": l, "c": c})
    return out


# 25100 PE 11:15 - 12:55: wicks to 140 (11:35), 137.5 (11:55) and 139.5 (12:25) are rejected, price falls away each time
PE = mk("11:15", [(131, 123, 129), (133, 128, 132), (134, 129, 131), (133, 129, 132), (140, 130, 133),
                  (135, 125, 127), (128, 118, 121), (128, 119, 126), (130, 124, 129), (137.5, 124, 129),
                  (131, 118, 122), (132, 120, 128), (131, 122, 126), (133, 117, 121), (131, 119, 129),
                  (139.5, 126, 133), (137.5, 130, 133), (134, 128, 131), (135, 127, 130), (129, 109, 110),
                  (112, 100, 105), (108, 96, 100)])
# 25100 CE 12:05 - 12:45: lows 138 and 136.5 (pulled up to 150 in between) are held, then it rallies through
CE = mk("12:05", [(155, 148, 150), (152, 145, 147), (148, 138, 143), (147, 141, 145), (150, 142, 147),
                  (149, 136.5, 141), (155, 141, 152), (170, 150, 168), (190, 160, 185)])


class Levels(unittest.TestCase):
    def test_pe_one_resistance_near_137(self):
        r = [x for x in sr_levels.find(PE) if x["role"] == "R"]
        self.assertEqual(len(r), 1)                                   # one level, not several nearby ones
        self.assertTrue(136 <= r[0]["price"] <= 140.5)
        self.assertEqual(r[0]["touches"], 3)
        self.assertEqual([h[0] for h in r[0]["hits"]], ["11:35", "12:00", "12:30"])
        self.assertEqual(r[0]["status"], "Holding")
        self.assertEqual(r[0]["last"], "12:30")

    def test_ce_support_137_two_touches(self):
        s = [x for x in sr_levels.find(CE) if x["role"] == "S"]
        self.assertEqual(len(s), 1)
        self.assertTrue(136 <= s[0]["price"] <= 139)
        self.assertEqual([h[0] for h in s[0]["hits"]], ["12:15", "12:30"])
        self.assertEqual(s[0]["status"], "Holding")

    def test_plain_wicks_are_not_levels(self):
        # a steady climb with an upper wick on every bar: no bar is a turn, so no level
        rows = [(100 + 4 * i + 3, 100 + 4 * i - 2, 100 + 4 * i + 1) for i in range(14)]
        self.assertEqual(sr_levels.find(mk("10:00", rows), gap=5), [])

    def test_same_rejection_is_one_touch(self):
        # turns at 140 and 139.5 while price never leaves the level (lows stay at 135+): the second is not a new touch
        rows = [(130, 120, 125), (132, 124, 128), (140, 135, 136), (136, 135, 135.5), (135.5, 135, 135.2), (137, 135, 136),
                (139.5, 135, 136), (135.5, 135, 135.2), (135.2, 135, 135.1)]
        self.assertEqual(sr_levels.find(mk("10:00", rows), gap=5), [])
        rows[4] = (135, 120, 130)                                      # now price pulls away by more than 2 zones between
        lv = sr_levels.find(mk("10:00", rows), gap=5)
        self.assertEqual([x["touches"] for x in lv if x["role"] == "R"], [2])

    def test_min_touches_and_gap(self):
        self.assertEqual([x for x in sr_levels.find(CE, min_touches=3) if x["role"] == "S"], [])
        self.assertEqual([x for x in sr_levels.find(CE, gap=20) if x["role"] == "S"], [])      # 15 min apart < 20

    def test_break_flip_restarts_count(self):
        # resistance at 137-140 with 3 touches (10:10, 10:30, 10:50), a close above it at 11:00, a retest from above
        rows = [(128, 120, 124), (130, 122, 126), (138, 124, 128), (130, 120, 124), (128, 118, 122), (129, 121, 125),
                (131, 123, 127), (139, 125, 129), (130, 120, 124), (128, 119, 123), (130, 122, 126), (131, 121, 125),
                (138.5, 126, 130), (131, 122, 126), (129, 121, 124), (150, 138, 148), (152, 146, 150)]
        lv = [x for x in sr_levels.find(mk("10:00", rows), gap=5) if x["role"] == "R"]
        self.assertEqual(lv[0]["touches"], 3)
        self.assertEqual(lv[0]["status"], "Broken")
        self.assertEqual(lv[0]["at"], "11:15")
        back = rows + [(149, 139.5, 144), (150, 140, 148), (153, 146, 151), (158, 150, 156), (160, 154, 158)]
        allv = sr_levels.find(mk("10:00", back), min_touches=1, gap=5)
        fl = [x for x in allv if x["status"] == "Flipped" and x["prior"] == 3]
        self.assertEqual(len(fl), 1)
        self.assertEqual((fl[0]["role"], fl[0]["prior"], fl[0]["prior_role"]), ("S", 3, "R"))
        self.assertEqual(fl[0]["touches"], 1)                          # only the retest: the old 3 are not support touches
        self.assertFalse([x for x in sr_levels.find(mk("10:00", back), gap=5) if x["status"] == "Flipped"])   # not listed until 2 new touches

    def test_flipped_level_breaks_again(self):
        rows = [(128, 120, 124), (130, 122, 126), (138, 124, 128), (130, 120, 124), (128, 118, 122), (129, 121, 125),
                (131, 123, 127), (139, 125, 129), (130, 120, 124), (128, 119, 123), (130, 122, 126), (131, 121, 125),
                (138.5, 126, 130), (131, 122, 126), (129, 121, 124), (150, 138, 148), (152, 146, 150),
                (149, 139.5, 144), (150, 140, 148), (140, 120, 125)]
        allv = sr_levels.find(mk("10:00", rows), min_touches=1, gap=5)
        b = [x for x in allv if x["flipped"] and x["status"] == "Broken"]
        self.assertEqual(len(b), 1)
        self.assertIsNone(sr_levels.role(b[0]))
        self.assertEqual(sr_levels.label({**b[0], "kind": b[0]["role"]}), "Support")    # last role = support

    def test_percent_zone_joins_expensive_levels(self):
        # highs 244.3 and 240.5 (3.8 apart) are one level at 1.5 % of 244 = 3.7? no: 3.8 > 3.7 -> use 2.5 % to join
        rows = [(225, 215, 220), (230, 220, 225), (244.3, 232, 236), (232, 222, 226), (226, 216, 220), (228, 218, 222),
                (240.5, 230, 234), (231, 221, 225), (226, 216, 220)]
        two = [x for x in sr_levels.find(mk("13:25", rows), gap=5, pct=2.5) if x["role"] == "R"]
        self.assertEqual([x["touches"] for x in two], [2])
        self.assertEqual(sr_levels.find(mk("13:25", rows), gap=5, pct=0), [])

    def test_no_crash_when_a_turn_is_older_than_a_flip_retest(self):
        # regression (1 Jan 2027): after a level flipped, a turn confirmed later but older than the retest bar made
        # max() of an empty slice raise and blanked the whole table; 300 seeded random days must all run
        import random
        for seed in range(300):
            random.seed(seed)
            o, rows = 150.0, []
            for _ in range(75):
                c = o * (1 + random.gauss(0, 0.03))
                rows.append((max(o, c) * (1 + abs(random.gauss(0, 0.015))), min(o, c) * (1 - abs(random.gauss(0, 0.015))), c))
                o = c
            bars = mk("09:15", rows)
            for b, prev in zip(bars, [{"c": 150.0}] + bars):
                b["o"] = prev["c"]
            sr_levels.find(bars)

    def test_bars_closed_only(self):
        c = [[f"2026-12-31T09:{15 + i}:00+05:30", 100 + i, 101 + i, 99 + i, 100 + i, 0, 0] for i in range(7)]
        b = sr_levels.bars(c, datetime(2026, 12, 31, 9, 20, 5))
        self.assertEqual([(x["time"], x["h"], x["l"], x["o"], x["c"]) for x in b], [("09:15", 105, 99, 100, 104)])
        self.assertEqual(len(sr_levels.bars(c, datetime(2026, 12, 31, 9, 25, 5))), 2)

    def test_build_one_main_row_per_role_and_agree(self):
        def cand(bars_):
            return [[b["t"].strftime("%Y-%m-%dT%H:%M:00+05:30"), b["c"], b["h"], b["l"], b["c"], 0, 0] for b in bars_]
        # the CE and PE 137 levels at the same time window: CE support 137.25, PE resistance 139
        pe = mk("12:05", [(131, 123, 129), (133, 128, 132), (140, 130, 133), (135, 125, 127), (128, 118, 121),
                          (128, 119, 126), (130, 124, 129), (137.5, 124, 129), (131, 118, 122), (132, 120, 128)])
        raw = {(25100, "PE"): cand(pe), (25100, "CE"): cand(CE)}
        rows = sr_levels.build(raw, {(25100, "CE"): 185.0, (25100, "PE"): 100.0}, datetime(2026, 12, 31, 14, 0))
        for opt in ("CE", "PE"):
            for role in ("R", "S"):
                self.assertLessEqual(len([r for r in rows if r["opt"] == opt and r["role"] == role and r["main"]]), 1)
        near = [r for r in rows if 136 <= r["price"] <= 140.5]
        self.assertTrue(any(r["agree"] and r["main"] for r in near))
        self.assertEqual(len(sr_levels.short(rows, 1)), 1)


if __name__ == "__main__":
    unittest.main()
