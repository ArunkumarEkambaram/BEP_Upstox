import os
import tempfile
import unittest
from datetime import datetime
from unittest import mock

import last_view
import near_float
import sniper_float
from market_utils import IST

AT = IST.localize(datetime(2026, 12, 31, 15, 29, 50))
ROW = {"opt": "CE", "side": "above", "strike": 25300, "ltp": 120.5, "bep": 110.0, "src": "csv", "diff": 10.5,
       "last": {"start": AT, "end": AT, "c": 1.0}, "forming": {"o": 1}}
EMPTY = {"opt": "PE", "side": "below"}
ST = {"rows": [ROW, EMPTY], "atm": 25300, "nifty": 25310.5, "strikes": [25250, 25300], "at": AT}


class LastViewTests(unittest.TestCase):
    def test_round_trip_keeps_rows_without_candles(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "lv.json")
            self.assertTrue(last_view.save({"NIFTY": ST}, {"NIFTY": ST}, p))
            near, snip = last_view.load(p)
        r = near["NIFTY"]["rows"][0]
        self.assertEqual((r["strike"], r["diff"], r["bep"]), (25300, 10.5, 110.0))
        self.assertNotIn("last", r)
        self.assertEqual(near["NIFTY"]["rows"][1], EMPTY)
        self.assertEqual(snip["NIFTY"]["at"], AT)
        self.assertEqual(near["NIFTY"]["atm"], 25300)
        self.assertEqual(len(near_float.mini_rows(near["NIFTY"])), 2)
        self.assertEqual(len(sniper_float.mini_rows(snip["NIFTY"])), 2)

    def test_nothing_to_keep_does_not_overwrite(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "lv.json")
            last_view.save({"NIFTY": ST}, {}, p)
            self.assertFalse(last_view.save({"NIFTY": {"rows": [EMPTY], "at": AT}}, {}, p))
            self.assertIn("NIFTY", last_view.load(p)[0])

    def test_missing_or_broken_file(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(last_view.load(os.path.join(d, "none.json")), ({}, {}))
            p = os.path.join(d, "bad.json")
            open(p, "w").write("{oops")
            self.assertEqual(last_view.load(p), ({}, {}))

    def test_footer_text(self):
        with mock.patch("near_float.market_utils.is_market_open", return_value=False):
            self.assertEqual(near_float.last_view_stale({"at": AT}), "last at 15:29 (31 Dec)"
                             if AT.date() != datetime.now(IST).date() else "last at 15:29")
            self.assertEqual(near_float.last_view_stale({}), "")
        with mock.patch("near_float.market_utils.is_market_open", return_value=True):
            self.assertEqual(near_float.last_view_stale({"at": AT}), "")


if __name__ == "__main__":
    unittest.main()
