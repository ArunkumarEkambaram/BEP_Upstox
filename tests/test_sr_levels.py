"""Option support / resistance levels (sr_levels.py, decision 108). The two cases are read off the 25100 PE / CE
5-minute charts of 31 Dec 2026 (PE turned back from about 137 several times, CE held about 137 twice)."""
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


# 25100 PE: wicks to 137-140 at 11:30, 11:55, 12:20, 12:30, each closing back well below; then the fall
PE = mk("11:30", [(139, 130, 133), (135, 128, 131), (134, 126, 129), (133, 125, 128), (132, 124, 126),
                  (131, 123, 125), (137.5, 124, 128), (134, 126, 130), (133, 127, 129), (132, 126, 128),
                  (131, 125, 127), (130, 124, 126), (129, 123, 125), (128, 122, 124), (127, 121, 123),
                  (138, 125, 131), (140, 128, 132), (139, 127, 130), (125, 110, 112), (115, 98, 100)])
# 25100 CE: lows 137-138 at 12:20 and 12:30, each closing back above; then up through 146 and beyond
CE = mk("12:15", [(150, 143, 146), (147, 138, 142), (146, 141, 144), (146, 136, 140), (148, 140, 147),
                  (170, 146, 168), (190, 160, 185)])


class Levels(unittest.TestCase):
    def test_pe_resistance_at_137(self):
        lv = sr_levels.find(PE)
        r = [x for x in lv if x["kind"] == "R" and 136 <= x["price"] <= 140]
        self.assertEqual(len(r), 1)
        self.assertGreaterEqual(r[0]["touches"], 3)
        self.assertEqual(r[0]["status"], "Holding")
        self.assertEqual(r[0]["first"], "11:30")

    def test_ce_support_at_137_two_touches(self):
        lv = [x for x in sr_levels.find(CE) if x["kind"] == "S" and 136 <= x["price"] <= 139]
        self.assertEqual(len(lv), 1)
        self.assertEqual(lv[0]["touches"], 2)
        self.assertEqual(lv[0]["status"], "Holding")

    def test_min_touches_and_gap(self):
        def sup(lv):
            return [x for x in lv if x["kind"] == "S" and 136 <= x["price"] <= 139]
        self.assertEqual(sup(sr_levels.find(CE, min_touches=3)), [])
        close = mk("12:15", [(150, 143, 146), (147, 138, 142), (146, 137.5, 144)])      # two lows 5 min apart
        self.assertEqual(sup(sr_levels.find(close)), [])                                # gap 10: one test, not two
        self.assertEqual(len(sup(sr_levels.find(close, gap=5))), 1)

    def test_break_and_flip(self):
        rows = [(150, 100, 140), (137, 120, 130), (139, 125, 131), (136, 126, 130), (141, 128, 133),
                (145, 142, 143), (150, 144, 148)]        # 137-140 resistance x3, then a close 143 > 140 = broken
        def res(lv):
            return [x for x in lv if x["kind"] == "R" and 136 <= x["price"] <= 140]
        r = res(sr_levels.find(mk("10:00", rows), min_touches=2, gap=5))
        self.assertEqual(r[0]["status"], "Broken")
        self.assertEqual(r[0]["at"], "10:25")
        back = mk("10:00", rows) + mk("10:35", [(146, 138.5, 144)])    # low 138.5 within 3, closes above = flipped
        r = res(sr_levels.find(back, gap=5))
        self.assertEqual(r[0]["status"], "Flipped")
        self.assertEqual(sr_levels.role(r[0]), "S")

    def test_flipped_level_breaks_again(self):
        rows = [(150, 100, 140), (137, 120, 130), (139, 125, 131), (136, 126, 130), (141, 128, 133),
                (145, 142, 143), (146, 138.5, 144), (143, 120, 125)]     # flipped at 10:30, then a close 125 < 138 - 3
        r = [x for x in sr_levels.find(mk("10:00", rows), gap=5) if x["kind"] == "R" and 136 <= x["price"] <= 140]
        self.assertEqual((r[0]["status"], r[0]["at"], r[0]["flipped"]), ("Broken", "10:35", True))
        row = {**r[0], "role": sr_levels.role(r[0])}
        self.assertIsNone(row["role"])
        self.assertEqual(sr_levels.label(row), "Support")              # it had flipped to support before it broke

    def test_near_duplicates_merge(self):
        rows = [(139, 130, 133), (131, 125, 128), (140.5, 126, 129), (131, 125, 128), (138, 126, 129)]
        lv = [x for x in sr_levels.find(mk("10:00", rows), gap=5) if x["kind"] == "R" and x["price"] > 135]
        self.assertEqual(len(lv), 1)                                   # 139 / 140.5 / 138 are one level, 3 touches
        self.assertEqual(lv[0]["touches"], 3)

    def test_percent_zone_merges_close_levels_on_expensive_options(self):
        # 25100 CE style: highs at 244.3 and 240.0 (4.3 apart) are one zone at 2.5 % of 244 (6.1 points), not at 3 points
        rows = [(244.3, 230, 235), (226, 220, 223), (240.0, 229, 233), (226, 220, 223), (244.0, 229, 234),
                (226, 220, 223), (240.5, 229, 233)]
        lv = [x for x in sr_levels.find(mk("13:25", rows), gap=5) if x["kind"] == "R" and x["price"] > 238]
        self.assertEqual(len(lv), 1)
        self.assertEqual(lv[0]["touches"], 4)
        self.assertEqual(lv[0]["last"], "13:55")
        few = [x for x in sr_levels.find(mk("13:25", rows), gap=5, pct=0) if x["kind"] == "R" and x["price"] > 238]
        self.assertGreater(len(few), 1)                                # without the percent rule they stay apart

    def test_one_main_row_per_role_rest_earlier(self):
        def cand(bars_):
            return [[b["t"].strftime("%Y-%m-%dT%H:%M:00+05:30"), b["c"], b["h"], b["l"], b["c"], 0, 0] for b in bars_]
        rows = sr_levels.build({(25100, "PE"): cand(PE), (25100, "CE"): cand(CE)}, {}, datetime(2026, 12, 31, 14, 0))
        for k_o in (("CE",), ("PE",)):
            for role in ("R", "S"):
                self.assertLessEqual(len([r for r in rows if r["opt"] == k_o[0] and r["role"] == role and r["main"]]), 1)
        self.assertTrue(any(not r["main"] for r in rows))
        near137 = [r for r in rows if 136 <= r["price"] <= 139 and r["opt"] in ("CE", "PE")]
        self.assertTrue(near137)                                       # the 137 levels are in the table, main or earlier
        self.assertTrue(any(r["main"] and r["agree"] for r in near137))  # and the CE / PE agreement wins the main row

    def test_far_wick_is_not_a_touch(self):
        rows = [(139, 130, 133), (150, 130, 132), (139, 129, 133), (150, 129, 133)]
        lv = [x for x in sr_levels.find(mk("10:00", rows), gap=5) if x["kind"] == "R"]
        self.assertEqual([x["price"] for x in lv if x["price"] < 145], [139.0])        # the two 150s are one level

    def test_bars_closed_only(self):
        c = [[f"2026-12-31T09:{15 + i}:00+05:30", 100 + i, 101 + i, 99 + i, 100 + i, 0, 0] for i in range(7)]
        b = sr_levels.bars(c, datetime(2026, 12, 31, 9, 20, 5))
        self.assertEqual([(x["time"], x["h"], x["l"], x["o"], x["c"]) for x in b], [("09:15", 105, 99, 100, 104)])
        self.assertEqual(len(sr_levels.bars(c, datetime(2026, 12, 31, 9, 25, 5))), 2)

    def test_agree_and_short(self):
        raw = {}
        def cand(bars_):
            return [[b["t"].strftime("%Y-%m-%dT%H:%M:00+05:30"), b["c"], b["h"], b["l"], b["c"], 0, 0] for b in bars_]
        raw[(25100, "PE")] = cand(PE)
        raw[(25100, "CE")] = cand(CE)
        rows = sr_levels.build(raw, {(25100, "CE"): 140.0, (25100, "PE"): 130.0}, datetime(2026, 12, 31, 14, 0))
        self.assertTrue(any(r["agree"] and r["opt"] == "CE" for r in rows))
        self.assertTrue(any(r["agree"] and r["opt"] == "PE" for r in rows))
        sh = sr_levels.short(rows, 1)
        self.assertEqual(len(sh), 1)


if __name__ == "__main__":
    unittest.main()
