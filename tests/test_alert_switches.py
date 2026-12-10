"""Decision 64: an Alerts switch per page (Support board, BEP Pair cross, Pair & ⭐ card triggers). OFF = no toast /
notification for those signals; Log, rows and cards stay; saved; default ON."""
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
from tests.test_add_cards import CROSS, make_engine  # noqa: E402

KEYS = ("SUPPORT_ALERTS", "CROSS_ALERTS", "PAIR_ALERTS", "COMMON_NEAR_ALERTS", "ALERTS_PAUSED", "BEP_CROSS_ADD_PAIR")


class AlertSwitchTest(unittest.TestCase):
    def setUp(self):
        self.saved = {k: getattr(config, k) for k in KEYS}
        config.ALERTS_PAUSED = False
        self.e = make_engine()
        self.notes = []
        self.e.notify = lambda *a, **k: self.notes.append(a)
        self.p = [mock.patch.object(engine_mod.notifier, n, return_value=v)
                  for n, v in (("support_short", ["s"]), ("support_label", "S"), ("cross_short", "x"),
                               ("cross_label", "X"), ("common_short", "c"))]
        for p in self.p:
            p.start()

    def tearDown(self):
        for p in self.p:
            p.stop()
        for k, v in self.saved.items():
            setattr(config, k, v)

    def test_defaults_on(self):
        src = open(config.__file__, encoding="utf-8").read()
        for k in ("SUPPORT_ALERTS", "CROSS_ALERTS", "PAIR_ALERTS"):
            self.assertIn(f"\n{k} = True\n", src)

    def test_support(self):
        self.e._support_alerts("NIFTY", [{}])
        self.assertEqual(len(self.notes), 1)
        config.SUPPORT_ALERTS = False
        self.e._support_alerts("NIFTY", [{}, {}])
        self.assertEqual(len(self.notes), 1)
        self.assertIn("2 BEP support alert(s) not shown (Alerts OFF", "\n".join(self.e.log_lines))
        self.assertEqual(self.e.log_lines[-1], "S")                 # the full line still logged

    def test_cross_card_still_added(self):
        config.CROSS_ALERTS, config.BEP_CROSS_ADD_PAIR = False, True
        self.assertTrue(self.e._cross_signals("NIFTY", [CROSS]))    # card added
        self.assertEqual(self.notes, [])
        self.assertTrue(any("Alerts OFF on BEP Pair cross" in x for x in self.e.log_lines))

    def test_pair(self):
        self.e._pair_alerts("NIFTY", [{"id": 1}])
        self.assertEqual(len(self.notes), 1)
        config.PAIR_ALERTS = False
        self.e._pair_alerts("NIFTY", [{"id": 1}])
        self.assertEqual(len(self.notes), 1)
        config.PAIR_ALERTS, config.ALERTS_PAUSED = True, True       # the header bell still mutes
        self.e._pair_alerts("NIFTY", [{"id": 1}])
        self.assertEqual(len(self.notes), 1)

    def test_switch_only_mutes_its_page(self):
        config.SUPPORT_ALERTS = False
        self.e._pair_alerts("NIFTY", [{"id": 1}])
        self.e._cross_signals("NIFTY", [CROSS])
        self.assertEqual(len(self.notes), 2)

    def test_set_alerts_saves_logs_bumps(self):
        with mock.patch.object(settings_store, "save") as save:
            self.assertTrue(self.e.set_alerts("cross", False))
            self.assertFalse(self.e.set_alerts("cross", False))     # no change
            self.assertTrue(self.e.set_alerts("pair", False))
        self.assertEqual(save.call_count, 2)
        self.assertFalse(config.CROSS_ALERTS)
        self.assertEqual(self.e.bumped, ["cross", "watch"])
        self.assertIn("BEP Pair cross alerts OFF", self.e.log_lines[0])

    def test_saved_in_settings(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(settings_store, "PATH", os.path.join(d, "s.json")):
            config.SUPPORT_ALERTS, config.CROSS_ALERTS, config.PAIR_ALERTS = False, True, False
            settings_store.save()
            with open(settings_store.PATH, encoding="utf-8") as f:
                data = json.load(f)
            self.assertEqual((data["alerts_support"], data["alerts_cross"], data["alerts_pair"]), (False, True, False))
            config.SUPPORT_ALERTS = config.PAIR_ALERTS = True
            settings_store.load()
            self.assertEqual((config.SUPPORT_ALERTS, config.PAIR_ALERTS), (False, False))

    def test_common_near_switch(self):
        """Decision 76: Near common price alerts, saved as "alerts_cnear", bumps "cnear"."""
        with tempfile.TemporaryDirectory() as d, mock.patch.object(settings_store, "PATH", os.path.join(d, "s.json")):
            config.COMMON_NEAR_ALERTS = False
            self.assertTrue(self.e.set_alerts("cnear", True))
            with open(settings_store.PATH, encoding="utf-8") as f:
                self.assertTrue(json.load(f)["alerts_cnear"])
            config.COMMON_NEAR_ALERTS = False
            settings_store.load()
            self.assertTrue(config.COMMON_NEAR_ALERTS)
        self.assertEqual(self.e.bumped, ["cnear"])
        self.assertIn("Near common price alerts ON", self.e.log_lines[0])


if __name__ == "__main__":
    unittest.main()
