"""Decision 81: Black-Scholes › Levels (Level → CE / PE): the friend's calls priced at a NIFTY level with rate 0,
the saved levels, the Manual Entry card from a click."""
import json
import os
import sys
import tempfile
import unittest
from datetime import datetime
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import bs_calc as bs  # noqa: E402
import common_watch  # noqa: E402
import config  # noqa: E402
import engine as engine_mod  # noqa: E402
import level_pages  # noqa: E402
import levels as lv  # noqa: E402
import market_utils  # noqa: E402
import settings_store  # noqa: E402

EXPIRY = "2026-12-15"


def T_at(h, m):
    return bs.years_to_expiry(market_utils.IST.localize(datetime(2026, 12, 11, h, m)), EXPIRY)


class FriendCallsTest(unittest.TestCase):
    def test_650_ce_187_pe_137(self):
        """11 Dec 09:40: '650 ce buy @187, Sl 185, Opponent should not close above 137' = level 25,700, IV 14.56 %."""
        rows = lv.rows(25700, T_at(9, 40), 0.0, 0.1456, 50, 2, sl_pts=2)
        self.assertEqual([r["strike"] for r in rows], [25600, 25650, 25700, 25750, 25800])
        r = rows[1]
        self.assertEqual((r["ce"], r["pe"], r["ce_sl"]), (187.05, 137.05, 185.05))
        self.assertTrue(rows[2]["mid"])
        for x in rows:                                  # rate 0: strike + CE - PE = the level (to the tick)
            self.assertAlmostEqual(x["check"], 25700, delta=0.1)

    def test_850_pe_at_25938_7(self):
        """11 Dec 13:24: '850pe above 108.25' = 25850 PE at the 25,938.7 level (IV ~13.6 %)."""
        ce, pe = lv.leg_prices(25938.7, 25850, T_at(13, 24), 0.0, 0.136)
        self.assertAlmostEqual(pe, 108.25, delta=1.0)
        self.assertAlmostEqual(25850 + ce - pe, 25938.7, delta=0.1)

    def test_no_sigma_or_time(self):
        self.assertEqual(lv.leg_prices(25700, 25650, 0, 0, 0.14), (None, None))
        self.assertEqual(lv.leg_prices(25700, 25650, 0.01, 0, None), (None, None))
        r = lv.rows(25700, 0.01, 0.0, None, 50)[0]
        self.assertEqual((r["ce"], r["ce_sl"], r["check"]), (None, None, None))

    def test_live_ltps_and_view(self):
        chain = {25650: {"CE": {"ltp": 190.0}, "PE": {"ltp": 130.0}}}
        rows = lv.rows(25700, T_at(9, 40), 0.0, 0.1456, 50, 1, chain)
        self.assertEqual([r["strike"] for r in rows], [25650, 25700, 25750])
        self.assertEqual((rows[0]["ce_ltp"], rows[0]["pe_ltp"], rows[1]["ce_ltp"]), (190.0, 130.0, None))
        v = level_pages.view_rows(rows)[0]
        self.assertEqual((v["ce"], v["ce_sl"], v["ce_cls"], v["pe_cls"]), ("187.05", "185.05", "text-green-5",
                                                                           "text-red-5"))
        self.assertEqual(v["ce_num"], 187.05)


class ParseTest(unittest.TestCase):
    def test_parse(self):
        self.assertEqual(lv.parse_levels("25,938.7 / 25780 25700"), ([25938.7, 25780.0, 25700.0], []))
        self.assertEqual(lv.parse_levels("25700;abc 12"), ([25700.0], ["abc", "12"]))
        self.assertEqual(lv.parse_levels(""), ([], []))

    def test_add_sorted_no_duplicates(self):
        self.assertEqual(lv.add_levels([25700.0], [25938.7, 25700, 25780]), [25938.7, 25780.0, 25700.0])
        self.assertEqual(len(lv.add_levels([], [20000 + i for i in range(20)])), lv.MAX_LEVELS)

    def test_side(self):
        self.assertEqual(lv.side_text(25700, 25750.25), ("above", 50.25))
        self.assertEqual(lv.side_text(25700, 25650), ("below", -50))
        self.assertEqual(lv.side_text(25700, 25700.2)[0], "at")
        self.assertEqual(lv.side_text(25700, None), ("", None))


class SavedTest(unittest.TestCase):
    def test_saved_and_loaded(self):
        keep = (config.LEVELS, config.LEVEL_SL_PTS, config.LEVEL_RATE_ZERO)
        try:
            with tempfile.TemporaryDirectory() as d, mock.patch.object(settings_store, "PATH",
                                                                       os.path.join(d, "settings.json")):
                config.LEVELS, config.LEVEL_SL_PTS, config.LEVEL_RATE_ZERO = [25938.7, 25700.0], 3.0, False
                settings_store.save()
                with open(settings_store.PATH, encoding="utf-8") as f:
                    data = json.load(f)
                self.assertEqual((data["levels"], data["level_sl_pts"], data["level_rate_zero"]),
                                 ([25938.7, 25700.0], 3.0, False))
                config.LEVELS, config.LEVEL_SL_PTS, config.LEVEL_RATE_ZERO = [], 2.0, True
                settings_store.load()
                self.assertEqual((config.LEVELS, config.LEVEL_SL_PTS, config.LEVEL_RATE_ZERO),
                                 ([25938.7, 25700.0], 3.0, False))
        finally:
            config.LEVELS, config.LEVEL_SL_PTS, config.LEVEL_RATE_ZERO = keep


class AddCardTest(unittest.TestCase):
    def test_card_with_candle_sl_once(self):
        e = engine_mod.Engine.__new__(engine_mod.Engine)
        e.log_lines = []
        e.log = e.log_lines.append
        e.bump = lambda *k: None
        e.watches = {"NIFTY": common_watch.CommonWatch("NIFTY")}
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.object(common_watch, "_file", lambda day: os.path.join(d, f"cw_{day}.json")):
            r, added = e.add_level_card("NIFTY", 25650, "CE", 187.05, sl_pts=2)
            self.assertTrue(added)
            self.assertEqual((r["source"], r["strike"], r["opt"], r["entry_price"], r["status"], r["order_status"]),
                             ("manual", 25650, "CE", 187.05, "triggered", ""))
            self.assertEqual((r["c_sl"]["type"], r["c_sl"]["value"], r["c_sl"]["tf"]), ("CANDLE", 185.05, 5))
            self.assertEqual(r["qty"], int(config.AUTO_ORDER["NIFTY"].get("qty", 1) or 1))
            r2, added = e.add_level_card("NIFTY", 25650, "CE", 187.05)
            self.assertFalse(added)
            self.assertIs(r2, r)
            _, added = e.add_level_card("NIFTY", 25650, "PE", 137.05)
            self.assertTrue(added)
            self.assertTrue(any("Levels" in line for line in e.log_lines))


if __name__ == "__main__":
    unittest.main()
