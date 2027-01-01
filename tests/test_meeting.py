"""CE / PE meeting point (meeting.py, decision 99)."""
import unittest
from datetime import datetime

import meeting


class MeetingTests(unittest.TestCase):
    def test_spec_example(self):
        # CE 152 -> 149, PE 147 -> 151: Gap0 = 5, Gap1 = -2 -> 149.86
        self.assertEqual(meeting.meeting_price(152, 149, 5, -2), 149.86)
        c = meeting.crossings({"09:15": 152, "09:16": 149}, {"09:15": 147, "09:16": 151})
        self.assertEqual(len(c), 1)
        self.assertEqual((c[0]["time"], c[0]["price"], c[0]["from"], c[0]["to"]), ("09:16", 149.86, "CE", "PE"))

    def test_no_sign_change(self):
        self.assertIsNone(meeting.meeting_price(150, 149, 5, 3))
        self.assertEqual(meeting.crossings({"a": 10, "b": 9}, {"a": 5, "b": 4}), [])

    def test_exact_zero_counts_once(self):
        ce = {"09:15": 150, "09:16": 148, "09:17": 146}
        pe = {"09:15": 147, "09:16": 148, "09:17": 150}
        c = meeting.crossings(ce, pe)
        self.assertEqual([(x["time"], x["price"], x["exact"]) for x in c], [("09:16", 148.0, True)])
        self.assertEqual((c[0]["from"], c[0]["to"]), ("CE", "PE"))

    def test_zero_touch_and_back(self):
        ce = {"1": 150, "2": 148, "3": 151}
        pe = {"1": 147, "2": 148, "3": 148}
        self.assertEqual(len(meeting.crossings(ce, pe)), 1)

    def test_missing_minute_uses_neighbours(self):
        ce = {"09:15": 152, "09:16": 150, "09:17": 149}
        pe = {"09:15": 147, "09:17": 151}              # no PE candle at 09:16
        c = meeting.crossings(ce, pe)
        self.assertEqual(len(c), 1)
        self.assertEqual(c[0]["time"], "09:17")
        self.assertEqual(c[0]["price"], meeting.meeting_price(152, 149, 5, -2))

    def test_several_crossings_and_latest(self):
        ce = {"1": 10, "2": 8, "3": 12, "4": 9}
        pe = {"1": 8, "2": 10, "3": 9, "4": 11}
        c = meeting.crossings(ce, pe)
        self.assertEqual([x["to"] for x in c], ["PE", "CE", "PE"])

    def test_sideways(self):
        self.assertTrue(meeting.sideways(["09:20", "09:25", "09:33"], 3, 15))
        self.assertFalse(meeting.sideways(["09:20", "09:25", "09:41"], 3, 15))
        self.assertFalse(meeting.sideways(["09:20"], 3, 15))

    def test_trend(self):
        self.assertEqual(meeting.trend(150, 155, 140), "up")
        self.assertEqual(meeting.trend(150, 140, 155), "down")
        self.assertEqual(meeting.trend(150, 160, 155), "up")
        self.assertIsNone(meeting.trend(150, None, 155))

    def test_closes_drop_forming_candle(self):
        cand = [["2026-12-30T09:15:00+05:30", 1, 1, 1, 100, 0], ["2026-12-30T09:16:00+05:30", 1, 1, 1, 101, 0]]
        now = datetime(2026, 12, 30, 9, 16, 30)
        self.assertEqual(meeting.closes(cand, now), {"09:15": 100.0})
        self.assertEqual(meeting.closes(cand), {"09:15": 100.0, "09:16": 101.0})

    def test_build(self):
        data = {25000: ({"09:15": 152, "09:16": 149}, {"09:15": 147, "09:16": 151}), 25050: ({"09:15": 1}, {"09:15": 2})}
        summ, log = meeting.build(data, {(25000, "CE"): 160, (25000, "PE"): 140})
        self.assertEqual(summ[0]["count"], 1)
        self.assertEqual(summ[0]["trend"], "up")
        self.assertEqual(summ[1]["count"], 0)
        self.assertTrue(log[0]["latest"])

    def test_chart_marks_meeting(self):
        import support_chart
        cands = [["2026-12-30T09:15:00+05:30", 150, 151, 148, 149, 10], ["2026-12-30T09:16:00+05:30", 149, 150, 148, 149.5, 10]]
        o = support_chart.chart_options(cands, None, [], meets=[{"time": "09:16", "price": 149.86, "latest": True}])
        pts = o["series"][0]["markPoint"]["data"]
        self.assertTrue(any(p["symbol"] == "diamond" and p["coord"][0] == "09:16" for p in pts))
        self.assertTrue(any(l.get("name") == "Meeting" for l in o["series"][0]["markLine"]["data"] if isinstance(l, dict)))


if __name__ == "__main__":
    unittest.main()


class EngineMeetingTest(unittest.TestCase):
    """Engine.refresh_meeting with a fake client: strikes fixed from the 09:15 open, one meeting found."""

    def test_refresh(self):
        import asyncio
        from unittest import mock

        import config
        import engine as engine_mod

        def cand(vals):
            return [[f"2026-12-30T09:{15 + i}:00+05:30", v, v, v, v, 0, 0] for i, v in enumerate(vals)]

        class Client:
            def fetch_intraday_candles(self, ik, minutes):
                return {"NIFTY": cand([25012, 25020, 25030]), "CE": cand([152, 149, 148]),
                        "PE": cand([147, 151, 152])}[ik.split("|")[1]], None

        class Mon:
            expiry = "2026-12-31"

        e = engine_mod.Engine.__new__(engine_mod.Engine)
        e.connected, e.client, e.monitors = True, Client(), {"NIFTY": Mon()}
        e.meeting, e._meeting_slot, e._meeting_strikes, e.srlevels = {}, {}, {}, {}
        e.ltp, e._sr_old = {}, {}
        e.option_ltp = {("NIFTY", 25000, "CE"): 148.0, ("NIFTY", 25000, "PE"): 152.0}
        e.active = lambda: ["NIFTY"]
        e.bump = lambda *k: None
        step = config.INDEXES["NIFTY"]["strike_interval"]
        mapping = {k: {"CE": "x|CE", "PE": "x|PE"} for k in (25000 - step, 25000, 25000 + step)}
        config.INDEXES["NIFTY"]["index_key"] = "x|NIFTY"

        async def io_bound(fn, *a):
            return fn(*a)
        now = datetime(2026, 12, 30, 9, 20, 10, tzinfo=engine_mod.market_utils.IST)
        with mock.patch.object(engine_mod.run, "io_bound", io_bound), \
                mock.patch.object(engine_mod.market_utils, "option_instrument_keys", lambda *a: (mapping, None)), \
                mock.patch.object(engine_mod.market_utils, "is_trading_day", lambda *a: True), \
                mock.patch.object(engine_mod.market_utils, "is_market_open", lambda *a: True):
            asyncio.run(e.refresh_meeting(now))
        st = e.meeting["NIFTY"]
        self.assertEqual(st["strikes"], [25000 - step, 25000, 25000 + step])
        self.assertEqual(len([r for r in st["log"] if r["strike"] == 25000]), 1)
        self.assertEqual(st["summary"][1]["trend"], "down")
        self.assertEqual(e.srlevels["NIFTY"]["since"], {25000 - step: "", 25000: "", 25000 + step: ""})   # all from the open

        config.MEETING_STRIKES = 2                       # decision 103: more strikes each side, same day's ATM
        mapping.update({k: {"CE": "x|CE", "PE": "x|PE"} for k in (25000 - 2 * step, 25000 + 2 * step)})
        e._meeting_slot.clear()
        try:
            with mock.patch.object(engine_mod.run, "io_bound", io_bound), \
                    mock.patch.object(engine_mod.market_utils, "option_instrument_keys", lambda *a: (mapping, None)), \
                    mock.patch.object(engine_mod.market_utils, "is_trading_day", lambda *a: True), \
                    mock.patch.object(engine_mod.market_utils, "is_market_open", lambda *a: True):
                asyncio.run(e.refresh_meeting(now))
        finally:
            config.MEETING_STRIKES = 1
        self.assertEqual(e.meeting["NIFTY"]["strikes"], [25000 + i * step for i in range(-2, 3)])

    def test_atm_follows_live_nifty_with_buffer(self):
        """Decision 115: the ATM follows live NIFTY, moving only 10 points past the midpoint."""
        from unittest import mock
        import asyncio
        from datetime import datetime
        import engine as engine_mod
        e = engine_mod.Engine.__new__(engine_mod.Engine)
        e.connected, e.client = True, None
        e.monitors = {"NIFTY": type("M", (), {"expiry": "2026-12-31"})()}
        e.meeting, e._meeting_slot, e.srlevels = {}, {}, {}
        e._sr_old = {"NIFTY": {"day": "2026-12-30", "atms": {}, "seeded": True, "raw": {}}}
        e._meeting_strikes = {"NIFTY": ("2026-12-30", 25000)}
        e.option_ltp, e.active, e.bump = {}, (lambda: ["NIFTY"]), (lambda *k: None)
        async def io_bound(fn, *a):
            return fn(*a)
        now = datetime(2026, 12, 30, 10, 0, 10, tzinfo=engine_mod.market_utils.IST)
        def run_at(ltp):
            e.ltp = {"NIFTY": ltp}
            e._meeting_slot.clear()
            with mock.patch.object(engine_mod.run, "io_bound", io_bound), \
                    mock.patch.object(engine_mod.market_utils, "option_instrument_keys", lambda *a: ({}, None)), \
                    mock.patch.object(engine_mod.market_utils, "is_trading_day", lambda *a: True), \
                    mock.patch.object(engine_mod.market_utils, "is_market_open", lambda *a: True), \
                    mock.patch.object(engine_mod.meeting, "build", lambda *a: ([], [])), \
                    mock.patch.object(engine_mod.sr_levels, "build", lambda *a: []):
                asyncio.run(e.refresh_meeting(now))
            return e._meeting_strikes["NIFTY"][1]
        self.assertEqual(run_at(25030), 25000)           # nearest is 25050 but within midpoint + buffer
        self.assertEqual(run_at(25034), 25000)
        self.assertEqual(run_at(25036), 25050)
        self.assertEqual(run_at(25020), 25050)           # no flip back until 35 points below 25050


class OldStrikesTest(unittest.TestCase):
    """Decision 119: strikes tracked earlier today keep their candles (levels) after the ATM moves, also after a restart."""

    def test_atms_today(self):
        import meeting
        c = [[f"2027-01-01T09:{15 + i}:00+05:30", p, p, p, p, 0, 0] for i, p in enumerate([25190, 25230, 25236, 25280, 25290])]
        atms = meeting.atms_today(c[::-1], 50, 10)
        self.assertEqual(atms, {25200: "09:15", 25250: "09:18", 25300: "09:20"})
        self.assertEqual(meeting.atms_today([], 50, 10), {})
        since = [meeting.in_range_since(atms, k, 50, 1) for k in (25150, 25250, 25300, 25350, 25600)]
        self.assertEqual(since, ["", "", "09:18", "09:20", ""])        # "" = in range from the open (or never)

    def test_status_says_when_a_strike_came_in_range(self):
        import ast
        from pathlib import Path
        import sr_levels
        tree = ast.parse((Path(__file__).resolve().parent.parent / "app.py").read_text(encoding="utf-8"))   # app.py starts the server on import
        ns = {"sr_levels": sr_levels}
        fn = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "sr_rows"]
        exec(compile(ast.Module(body=fn, type_ignores=[]), "app.py", "exec"), ns)
        row = {"strike": 25400, "opt": "PE", "kind": "R", "role": "R", "status": "Holding", "at": "", "price": 252.15, "touches": 3,
               "last": "09:30", "hits": [("09:20", 252.4)], "ltp": None, "agree": False, "main": False, "old": True}
        st = {"rows": [row], "since": {25400: "13:20", 25200: ""}}
        self.assertEqual(ns["sr_rows"](st, main=False)[0]["status"], "Holding \u00b7 strike out of range now (came in range at 13:20)")

    def test_old_strikes_read_after_restart_and_dropped_next_day(self):
        import asyncio
        from datetime import datetime
        from unittest import mock
        import config
        import engine as engine_mod
        reads = []

        class Client:
            def fetch_intraday_candles(self, ik, minutes):
                reads.append(ik)
                if ik == config.INDEXES["NIFTY"]["index_key"]:
                    return [["2027-01-01T09:15:00+05:30", 25200, 25200, 25200, 25200, 0, 0],
                            ["2027-01-01T09:16:00+05:30", 25300, 25300, 25300, 25300, 0, 0]], None
                return [["2027-01-01T09:15:00+05:30", 1, 1, 1, 1, 0, 0]], None
        e = engine_mod.Engine.__new__(engine_mod.Engine)
        e.client, e._sr_old = Client(), {}
        mapping = {k: {"CE": f"{k}CE", "PE": f"{k}PE"} for k in range(25000, 25500, 50)}

        async def io_bound(fn, *a):
            return fn(*a)

        def go(day, minute):
            with mock.patch.object(engine_mod.run, "io_bound", io_bound):
                return asyncio.run(e._sr_old_strikes("NIFTY", day, 25300, [25250, 25300, 25350], mapping,
                                                     datetime(2027, 1, 1, 12, minute)))
        want = {(k, o) for k in (25150, 25200) for o in ("CE", "PE")}
        self.assertEqual(set(go("2027-01-01", 1)), want)
        n = len(reads)
        self.assertEqual(set(go("2027-01-01", 2)), want)               # kept, not read again
        self.assertEqual(len(reads), n)
        go("2027-01-01", 5)                                            # read again on the 5-minute close
        self.assertEqual(len(reads), n + 4)
        e.client.fetch_intraday_candles = lambda ik, m: (None, "x")     # a failed read keeps the last candles
        self.assertEqual(set(go("2027-01-01", 10)), want)
        self.assertEqual(go("2027-01-02", 1), {})                       # a new day starts empty


class RecentMeetingsTest(unittest.TestCase):
    """Decision 101: the Recent meetings panel lists only meetings that closed within the last N minutes."""

    def test_recent_window(self):
        from datetime import datetime
        import meeting
        log = [{"time": "09:50", "strike": 25300, "price": 100.0, "from": "PE", "to": "CE"},
               {"time": "09:44", "strike": 25350, "price": 90.0, "from": "CE", "to": "PE"},
               {"time": "09:30", "strike": 25300, "price": 80.0, "from": "CE", "to": "PE"}]
        now = datetime(2026, 12, 31, 9, 55, 3)
        got = meeting.recent(log, now, 5)
        self.assertEqual([(r["time"], a) for r, a in got], [("09:50", 4)])   # 09:50 closed 09:51, 4 min ago
        self.assertEqual([r["time"] for r, _ in meeting.recent(log, now, 11)], ["09:50", "09:44"])
        self.assertEqual(meeting.recent(log, datetime(2026, 12, 31, 9, 50, 30), 5), [])   # not closed yet

    def test_panel_rows(self):
        from datetime import datetime
        import meeting_float
        log = [{"time": "09:50", "strike": 25300, "price": 100.0, "from": "PE", "to": "CE"},
               {"time": "09:51", "strike": 25350, "price": 90.5, "from": "CE", "to": "PE"}]
        rows = meeting_float.mini_rows(log, datetime(2026, 12, 31, 9, 52, 5), 5)
        self.assertEqual([(r["strike"], r["dir"], r["ago"]) for r in rows], [(25350, "DOWN", "now"), (25300, "UP", "1m ago")])
        self.assertIn("No CE / PE meeting in the last 5 min", meeting_float.table_html([], 5))
        old = meeting_float.mini_rows(log, datetime(2026, 12, 31, 10, 30), 5)    # nothing recent: keep the latest
        self.assertEqual([(r["strike"], r["old"]) for r in old], [(25350, True)])
        self.assertIn("Latest meeting, older than 5 min", meeting_float.table_html(old, 5))
        self.assertEqual(meeting_float.mini_rows([], datetime(2026, 12, 31, 10, 30), 5), [])
        html = meeting_float.table_html(rows, 5)
        self.assertIn("25350 \u25bc", html)       # PE above: red down arrow next to the strike
        self.assertIn("25300 \u25b2", html)       # CE above: green up arrow
        self.assertNotIn("Ago", html)
        self.assertNotIn("Then", html)


class GroupTests(unittest.TestCase):
    def _r(self, t, k, p, fr="PE", to="CE"):
        return {"time": t, "strike": k, "price": p, "from": fr, "to": to}

    def test_same_strike_nearby_prices_make_one_row(self):
        log = [self._r("13:48", 25100, 141.2), self._r("14:40", 25100, 142.9, "CE", "PE"),
               self._r("15:12", 25100, 141.8), self._r("14:33", 25050, 167.45)]
        g = meeting.group(log)
        self.assertEqual([(x["strike"], x["count"], x["first"], x["last"], x["price"]) for x in g],
                         [(25100, 3, "13:48", "15:12", 141.8), (25050, 1, "14:33", "14:33", 167.45)])
        self.assertEqual((g[0]["lo"], g[0]["hi"], g[0]["to"]), (141.2, 142.9, "CE"))

    def test_far_prices_stay_apart(self):
        g = meeting.group([self._r("10:00", 25100, 100.0), self._r("10:30", 25100, 140.0)])
        self.assertEqual(len(g), 2)
