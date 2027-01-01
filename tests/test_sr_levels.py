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


def cand(bars_):
    return [[b["t"].strftime("%Y-%m-%dT%H:%M:00+05:30"), b["o"], b["h"], b["l"], b["c"], 0, 0] for b in bars_]


def mk4(start, rows):
    """rows: (open, high, low, close)."""
    return [{**b, "o": r[0]} for b, r in zip(mk(start, [r[1:] for r in rows]), rows)]


# 1 Jan 2027, 25200 PE from 09:50 and CE from 09:55, read off the user's charts (his lines: PE 79.53, CE 180.54)
PE_1JAN = mk4("09:50", [
    (104, 107, 92, 95), (93.6, 102.7, 93.3, 96.9), (96.6, 102, 95.1, 97.7), (98, 98.9, 82, 82.3), (82.4, 96.55, 77, 94.85),
    (94.5, 96.6, 89.4, 91.9), (92, 97.6, 88.2, 92.9), (91.1, 95.8, 83.3, 84.5), (84.2, 87.5, 81.3, 82), (82.2, 83.5, 78.8, 82.2),
    (81.7, 88.2, 78.5, 80.1), (79.9, 83.1, 76, 79.9), (80.3, 87.6, 79.5, 85.8), (85.8, 87.3, 84.7, 87)])
CE_1JAN = mk4("09:55", [
    (150, 156, 146, 152), (156, 163, 148, 154), (153.6, 180.5, 152, 179.6), (179.6, 198, 154, 157.5),
    (157.9, 166.15, 154.3, 161.65), (161.3, 165, 152, 160), (163.5, 175, 153, 173.2), (173.4, 180.5, 172, 178.7),
    (179, 184.7, 176, 177.6), (178, 179.5, 164, 177.3), (178.3, 184.3, 164.4, 178), (177.6, 178.8, 166, 167), (166, 166.8, 163, 164.2)])


# 1 Jan 2027, read off the user's charts: 25400 PE (250 and 209), 25300 CE (77), 25250 PE (121)
PE400_1JAN = mk4("09:15", [
    (224, 295, 222, 246.4), (247, 252.5, 236.3, 244.8), (246.2, 251.6, 231.4, 236.3), (236.3, 252.5, 231, 241.8),
    (241.8, 256.5, 232.5, 234.7), (234.4, 249.2, 222, 246.2), (246.2, 248, 205, 214.8), (216.4, 223.8, 198, 202),
    (201.4, 215.6, 198.6, 206.3), (204.4, 214.5, 203, 207.7), (208, 209.3, 185, 188), (188, 206.3, 186, 202.7),
    (203, 206.8, 193.5, 198.4), (198.4, 208.7, 191, 200.3), (200.3, 206.6, 183, 186)])
CE300_1JAN = mk4("09:15", [
    (74.9, 93, 62, 85.8), (85.8, 91.2, 82.6, 85.2), (85.4, 90.6, 81.2, 87), (86.9, 88.9, 77.2, 83.6), (83.1, 86.4, 76, 85),
    (85.2, 92, 76.6, 78.2), (78.1, 101, 77.5, 96.2), (96.4, 110, 90.25, 106.85)])
PE250_1JAN = mk4("13:30", [
    (75, 96, 72, 88.6), (88.5, 94, 82, 93.5), (93.1, 96, 81.7, 95.5), (95.45, 121.45, 93.9, 116.25), (116.2, 124, 108, 117.7),
    (117.5, 122, 101.1, 103.9), (104, 109, 95, 100.7), (100.7, 103, 95.3, 98.5)])


class Levels(unittest.TestCase):
    def test_1jan_lines_found_with_three_touches(self):
        # decision 119: the 198 spike and the 184 wicks no longer hide the 180 touches
        raw = {(25200, "CE"): cand(CE_1JAN), (25200, "PE"): cand(PE_1JAN)}
        rows = sr_levels.build(raw, {}, datetime(2026, 12, 31, 14, 0), min_touches=3)
        got = {(r["opt"], r["role"]): r for r in rows if r["main"]}
        self.assertAlmostEqual(got[("CE", "R")]["price"], 180.54, delta=1)
        self.assertEqual([h[0] for h in got[("CE", "R")]["hits"]], ["10:05", "10:30", "10:40", "10:50"])
        self.assertAlmostEqual(got[("PE", "S")]["price"], 79.53, delta=3)
        self.assertEqual([h[0] for h in got[("PE", "S")]["hits"]], ["10:10", "10:35", "10:45", "10:50"])

    def at(self, bars_, hhmm, opt="PE", **kw):
        """The levels as the page shows them at hh:mm (:05 s), from the bars closed by then."""
        now = datetime(2026, 12, 31, int(hhmm[:2]), int(hhmm[3:]), 5)
        rows = sr_levels.build({(1, opt): cand([b for b in bars_ if b["t"] + timedelta(minutes=5) <= now])}, {}, now, **kw)
        return [r for r in rows if r["main"] or r["fresh"]]

    def near(self, rows, role, price, pts=3):
        return [r for r in rows if r["role"] == role and abs(r["price"] - price) <= pts]

    def test_shown_right_after_the_second_touch(self):
        # decision 121: his charts of 1 Jan, each level in time for the next touch
        for bars_, role, price, before, shown in (
                (PE400_1JAN, "R", 250, "09:25", "09:30"), (CE300_1JAN, "S", 77, "09:35", "09:40"),
                (PE250_1JAN, "R", 121, "13:50", "13:55"), (PE400_1JAN, "R", 209, "10:20", "10:25"),
                ([{**b, "o": p["c"]} for b, p in zip(PE, PE[:1] + PE)], "R", 139, "12:00", "12:05")):
            self.assertEqual(self.near(self.at(bars_, before), role, price), [], price)
            got = self.near(self.at(bars_, shown), role, price)
            self.assertEqual([(r["touches"], r["early"]) for r in got], [(2, False)], price)

    def test_early_level_while_the_candle_runs(self):
        run = [b for b in PE400_1JAN if b["time"] <= "09:25"]           # 09:25 - 09:30 still running at 09:28
        now = datetime(2026, 12, 31, 9, 28, 5)
        rows = sr_levels.build({(1, "PE"): cand(run)}, {}, now)
        self.assertEqual([(r["early"], r["fresh"], r["main"]) for r in self.near(rows, "R", 250)], [(True, True, False)])
        import sr_float
        self.assertIn("R(2) ?", sr_float.table_html(sr_float.mini_rows(rows, 6)))
        run[-1] = {**run[-1], "h": 262, "c": 261}                       # it went through instead: no level
        self.assertEqual(self.near(sr_levels.build({(1, "PE"): cand(run)}, {}, now), "R", 250), [])

    def test_fresh_level_leaves_the_table_after_30_minutes(self):
        quiet = mk4("09:30", [(236, 238, 234, 236)] * 12)
        self.assertTrue(self.near(self.at(PE400_1JAN[:3] + quiet, "09:55"), "R", 250)[0]["fresh"])
        self.assertFalse(self.near(self.at(PE400_1JAN[:3] + quiet, "10:05"), "R", 250)[0]["fresh"])   # stays as the main one only

    def test_old_strikes_go_to_earlier_levels(self):
        raw = {(25200, "CE"): cand(CE_1JAN), (25200, "PE"): cand(PE_1JAN)}
        rows = sr_levels.build(raw, {}, datetime(2026, 12, 31, 14, 0), 3.0, 3, 10, 1.5, {25200})
        self.assertEqual({r["opt"] for r in rows}, {"CE", "PE"})
        self.assertTrue(all(r["old"] and not r["main"] for r in rows))
        self.assertEqual(sr_levels.short(rows), [])

    def test_pe_one_resistance_near_137(self):
        rows = sr_levels.build({(25100, "PE"): cand(PE)}, {}, datetime(2026, 12, 31, 14, 0))
        r = [x for x in rows if x["role"] == "R" and x["main"]]        # not the busier 134, which the 137 - 140 wicks went past
        self.assertEqual(len(r), 1)
        self.assertTrue(136 <= r[0]["price"] <= 140.5)
        self.assertEqual(r[0]["touches"], 4)
        self.assertEqual([h[0] for h in r[0]["hits"]], ["11:35", "12:00", "12:30", "12:35"])
        self.assertEqual(r[0]["status"], "Holding")
        self.assertEqual(r[0]["last"], "12:35")

    def test_ce_support_137_two_touches(self):
        s = [x for x in sr_levels.find(CE) if x["role"] == "S"]
        self.assertEqual(len(s), 1)
        self.assertTrue(136 <= s[0]["price"] <= 139)
        self.assertEqual([h[0] for h in s[0]["hits"]], ["12:15", "12:20", "12:30"])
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
        self.assertEqual([x for x in sr_levels.find(CE, min_touches=4) if x["role"] == "S"], [])
        self.assertEqual([x for x in sr_levels.find(CE, gap=20) if x["role"] == "S"], [])      # 15 min at most < 20

    def test_break_flip_restarts_count(self):
        # resistance at 137-140 with 3 touches (10:10, 10:30, 10:50), a close above it at 11:00, a retest from above
        rows = [(128, 120, 124), (130, 122, 126), (138, 124, 128), (130, 120, 124), (128, 118, 122), (129, 121, 125),
                (131, 123, 127), (139, 125, 129), (130, 120, 124), (128, 119, 123), (130, 122, 126), (131, 121, 125),
                (138.5, 126, 130), (131, 122, 126), (129, 121, 124), (150, 138, 148), (152, 146, 150)]
        lv = [x for x in sr_levels.find(mk("10:00", rows), gap=5) if x["role"] == "R" and x["price"] > 137]
        self.assertEqual(lv[0]["touches"], 3)
        self.assertEqual(lv[0]["status"], "Broken")
        self.assertEqual(lv[0]["at"], "11:15")
        back = rows + [(149, 139.5, 144), (150, 140, 148), (153, 146, 151), (158, 150, 156), (160, 154, 158)]
        allv = sr_levels.find(mk("10:00", back), min_touches=1, gap=10)
        fl = [x for x in allv if x["status"] == "Flipped" and x["prior"] == 3 and x["price"] > 137]
        self.assertEqual(len(fl), 1)
        self.assertEqual((fl[0]["role"], fl[0]["prior"], fl[0]["prior_role"]), ("S", 3, "R"))
        self.assertEqual(fl[0]["touches"], 1)                          # only the retest: the old 3 are not support touches
        self.assertFalse([x for x in sr_levels.find(mk("10:00", back), gap=10) if x["status"] == "Flipped"])   # not listed until 2 new touches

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
        self.assertEqual([x for x in sr_levels.find(mk("13:25", rows), gap=5, pct=0) if x["price"] > 235], [])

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

    def test_small_table_newest_last_touch_first(self):
        def row(strike, last, dist):
            return {"strike": strike, "last": last, "dist": dist, "touches": 3, "main": True}
        rows = [row(1, "10:45", 1.0), row(2, "13:30", 50.0), row(3, "12:00", 9.0), row(4, "12:00", -2.0), row(5, "09:50", None)]
        self.assertEqual([r["strike"] for r in sr_levels.short(rows)], [2, 4, 3, 1, 5])
        self.assertEqual([r["strike"] for r in sr_levels.short(rows, 2)], [2, 4])

    def test_small_table_shows_last_touch(self):
        import sr_float
        rows = sr_levels.build({(25200, "PE"): cand(PE_1JAN)}, {}, datetime(2026, 12, 31, 14, 0), min_touches=3)
        mini = sr_float.mini_rows(rows, 6)
        self.assertEqual([(r["who"], r["last"]) for r in mini], [("25200PE", "10:50"), ("25200PE", "10:25")])
        self.assertIn(">Last<", sr_float.table_html(mini))
        self.assertIn("10:50", sr_float.table_html(mini))

    def test_bars_closed_only(self):
        c = [[f"2026-12-31T09:{15 + i}:00+05:30", 100 + i, 101 + i, 99 + i, 100 + i, 0, 0] for i in range(7)]
        b = sr_levels.bars(c, datetime(2026, 12, 31, 9, 20, 5))
        self.assertEqual([(x["time"], x["h"], x["l"], x["o"], x["c"]) for x in b], [("09:15", 105, 99, 100, 104)])
        self.assertEqual(len(sr_levels.bars(c, datetime(2026, 12, 31, 9, 25, 5))), 2)

    def test_build_one_main_row_per_role_and_agree(self):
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
