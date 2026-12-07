"""Decision 60: switches above the Support board / BEP Pair cross table decide whether new ⭐ / BEP cross
signals add an Order Management card. OFF = alert + Log only; saved in settings.json; default ON."""
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config  # noqa: E402
import engine as engine_mod  # noqa: E402
import settings_store  # noqa: E402

STAR = {"strike": 25900, "opt": "PE", "bep": 145.4, "close": 145.8, "time": "11:15", "tf": 5, "in_window": True}
CROSS = {"time": "10:35", "buy": "CE"}


class FakeWatch:
    def __init__(self):
        self.stars, self.cross = [], []

    def cross_twin(self, *a):
        return False

    def upsert_star(self, e):
        self.stars.append(e)
        return {"id": 1}, "added"

    def add_cross_pair(self, sig):
        self.cross.append(sig)
        return {"id": 2, "ce_strike": 25700, "pe_strike": 25750, "ce_price": 1, "pe_price": 1}, ""

    def drop_star_twins(self, row):
        return []


def make_engine():
    e = engine_mod.Engine.__new__(engine_mod.Engine)
    e.log_lines, e.bumped = [], []
    e.log = e.log_lines.append
    e.bump = lambda *k: e.bumped.extend(k)
    e.notify = lambda *a, **k: None
    e.watches = {"NIFTY": FakeWatch()}
    return e


class AddCardsTest(unittest.TestCase):
    def setUp(self):
        self.saved = (config.STAR_ADD_CARDS, config.BEP_CROSS_ADD_PAIR, config.ALERTS_PAUSED)
        config.ALERTS_PAUSED = False

    def tearDown(self):
        config.STAR_ADD_CARDS, config.BEP_CROSS_ADD_PAIR, config.ALERTS_PAUSED = self.saved

    def test_defaults_on(self):
        src = open(config.__file__, encoding="utf-8").read()   # the code default, without reloading config
        self.assertIn("\nSTAR_ADD_CARDS = True\n", src)
        self.assertIn("\nBEP_CROSS_ADD_PAIR = True ", src)

    def test_star_switch(self):
        e = make_engine()
        config.STAR_ADD_CARDS = True
        self.assertTrue(e._add_star_rows("NIFTY", [STAR]))
        config.STAR_ADD_CARDS = False
        self.assertFalse(e._add_star_rows("NIFTY", [STAR]))
        self.assertEqual(len(e.watches["NIFTY"].stars), 1)
        self.assertIn("(Add ⭐ cards OFF)", e.log_lines[-1])

    def test_cross_switch_keeps_the_alert(self):
        e = make_engine()
        notes = []
        e.notify = lambda *a, **k: notes.append(a)
        config.BEP_CROSS_ADD_PAIR = False
        with mock.patch.object(engine_mod.notifier, "cross_short", return_value="x"), \
                mock.patch.object(engine_mod.notifier, "cross_label", return_value="label"):
            self.assertFalse(e._cross_signals("NIFTY", [CROSS]))
            self.assertEqual(e.watches["NIFTY"].cross, [])
            self.assertEqual(len(notes), 1)                     # the toast still shows
            self.assertIn("(Add BEP cross cards OFF)", e.log_lines[-1])
            config.BEP_CROSS_ADD_PAIR = True
            self.assertTrue(e._cross_signals("NIFTY", [CROSS]))
        self.assertEqual(len(e.watches["NIFTY"].cross), 1)

    def test_star_switch_off_does_not_touch_cross(self):
        e = make_engine()
        config.STAR_ADD_CARDS, config.BEP_CROSS_ADD_PAIR = False, True
        with mock.patch.object(engine_mod.notifier, "cross_short", return_value="x"), \
                mock.patch.object(engine_mod.notifier, "cross_label", return_value="label"):
            self.assertTrue(e._cross_signals("NIFTY", [CROSS]))

    def test_set_add_cards_saves_logs_bumps(self):
        e = make_engine()
        config.STAR_ADD_CARDS = config.BEP_CROSS_ADD_PAIR = True
        with mock.patch.object(engine_mod.settings_store, "save") as save:
            self.assertTrue(e.set_add_cards("star", False))
            self.assertFalse(e.set_add_cards("star", False))     # no change
            self.assertTrue(e.set_add_cards("cross", False))
            self.assertTrue(e.set_add_cards("cross", True))
        self.assertEqual(save.call_count, 3)
        self.assertFalse(config.STAR_ADD_CARDS)
        self.assertTrue(config.BEP_CROSS_ADD_PAIR)
        self.assertIn("⭐ cards (BEP Support) OFF", e.log_lines[0])
        self.assertEqual(e.bumped, ["board", "cross", "cross"])

    def test_saved_in_settings(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "settings.json")
            with mock.patch.object(settings_store, "PATH", path):
                config.STAR_ADD_CARDS, config.BEP_CROSS_ADD_PAIR = False, True
                settings_store.save()
                with open(path, encoding="utf-8") as f:
                    data = json.load(f)
                self.assertEqual((data["add_star_cards"], data["add_cross_cards"]), (False, True))
                config.STAR_ADD_CARDS, config.BEP_CROSS_ADD_PAIR = True, False
                settings_store.load()
                self.assertEqual((config.STAR_ADD_CARDS, config.BEP_CROSS_ADD_PAIR), (False, True))


if __name__ == "__main__":
    unittest.main()
