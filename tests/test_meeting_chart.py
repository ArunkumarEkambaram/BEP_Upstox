"""CE / PE meeting chart (meeting_chart.py): CE over PE on one axis, Met dots, meeting price lines."""
import unittest

import meeting_chart as mc


def cand(t, o, h, l, c):
    return [f"2026-12-30T{t}:00+05:30", o, h, l, c, 0]


CE = [cand("13:35", 160, 165, 158, 163), cand("13:40", 163, 173, 162, 167), cand("13:45", 167, 168, 160, 161)]
PE = [cand("13:35", 150, 166, 149, 164), cand("13:40", 164, 165, 153, 159)]   # no PE trade at 13:45
MEETS = [{"time": "13:37", "price": 163.5, "latest": False}, {"time": "13:42", "price": 161.0, "latest": True}]


class MeetingChartTests(unittest.TestCase):
    def test_two_panes_one_axis(self):
        o = mc.chart_options(CE, PE, 25100, MEETS)
        self.assertEqual(len(o["series"]), 2)
        self.assertEqual([s["name"] for s in o["series"]], ["25100 CE", "25100 PE"])
        self.assertEqual(o["xAxis"][0]["data"], ["13:35", "13:40", "13:45"])
        self.assertEqual(o["series"][1]["data"][2], "-")                 # missing PE candle is a gap
        self.assertEqual(o["series"][0]["data"][1], [163, 167, 162, 173])  # open, close, low, high
        self.assertEqual(o["dataZoom"][0]["xAxisIndex"], [0, 1])

    def test_met_dot_and_line_on_both_legs(self):
        o = mc.chart_options(CE, PE, 25100, MEETS)
        for s in o["series"]:
            self.assertEqual([p["value"] for p in s["markPoint"]["data"]], ["Met", "Met"])
            self.assertEqual([p["coord"][0] for p in s["markPoint"]["data"]], ["13:35", "13:40"])
        segs = [d for d in o["series"][0]["markLine"]["data"] if isinstance(d, list)][:2]   # the two meeting lines; the third is the LTP tag line
        self.assertEqual([(a["coord"], b["coord"]) for a, b in segs],
                         [(["13:35", 163.5], ["13:40", 163.5]), (["13:40", 161.0], ["13:45", 161.0])])
        self.assertIn("Meeting 161.00", segs[1][0]["label"]["formatter"])      # latest is labelled
        self.assertFalse(segs[0][0]["label"]["show"])

    def test_no_meetings_no_marks(self):
        o = mc.chart_options(CE, PE, 25100, [])
        self.assertEqual(o["series"][0]["markPoint"]["data"], [])

    def test_empty(self):
        o = mc.chart_options([], [], 25100, None)
        self.assertEqual(o["xAxis"][0]["data"], [])

    def test_readout_both_legs(self):
        r = mc.readout_map(CE, PE)
        self.assertEqual(r["13:40"], "13:40   CE O 163.00 H 173.00 L 162.00 C 167.00   PE O 164.00 H 165.00 L 153.00 C 159.00")
        self.assertIn("PE no trades", r["13:45"])

    def test_detail_and_title(self):
        self.assertEqual(mc.detail(MEETS), "Met 13:37 at 163.50, 13:42 at 161.00.")
        self.assertIn("No CE / PE meeting", mc.detail([]))
        self.assertEqual(mc.day_title("2026-12-30", 25100), "Wed, 30 Dec, 2026: 25,100 CE and PE")


if __name__ == "__main__":
    unittest.main()
