"""The uploaded BEP CSV survives a restart on the same day (settings_store + Engine.restore_bep)."""
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import bep  # noqa: E402
import engine as engine_mod  # noqa: E402
import settings_store  # noqa: E402

CSV = b"Strike,CE PDC,PE PDC,BEP\n26000,120,360,240\n26150,80,520,300.48\n"


class BepRestoreTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        d = self.tmp.name
        self.p1 = mock.patch.object(settings_store, "BEP_UPLOAD_INFO", os.path.join(d, "bep_upload.json"))
        self.p2 = mock.patch.object(settings_store, "_bep_upload_path", lambda i: os.path.join(d, f"bep_upload_{i}.csv"))
        self.p1.start()
        self.p2.start()
        bep._csv_store("NIFTY").clear()
        bep._info_store("NIFTY").update(loaded_at=None, count=0, filename="")

    def tearDown(self):
        self.p1.stop()
        self.p2.stop()
        self.tmp.cleanup()
        bep._csv_store("NIFTY").clear()

    def test_same_day_only(self):
        settings_store.save_bep_upload("NIFTY", CSV, "bep_30Nov.csv", "2026-11-30", "08:52")
        self.assertEqual(settings_store.load_bep_upload("NIFTY", "2026-11-30"), (CSV, "bep_30Nov.csv", "08:52"))
        self.assertIsNone(settings_store.load_bep_upload("NIFTY", "2026-12-01"))
        self.assertIsNone(settings_store.load_bep_upload("SENSEX", "2026-11-30"))

    def _engine(self):
        e = engine_mod.Engine.__new__(engine_mod.Engine)
        e.monitors = {"NIFTY": mock.Mock()}
        e.bep_upload_text = {"NIFTY": ""}
        e.logs = []
        e.log = e.logs.append
        e.bump = lambda *a: None
        return e

    def test_restore_at_start(self):
        today = engine_mod._now().strftime("%Y-%m-%d")
        settings_store.save_bep_upload("NIFTY", CSV, "bep_30Nov.csv", today, "08:52")
        e = self._engine()
        e.restore_bep()
        self.assertEqual(bep.csv_strikes("NIFTY"), {26000, 26150})
        self.assertIn("restored after restart", e.bep_upload_text["NIFTY"])
        self.assertTrue(any("restored at start" in x and "2 strikes" in x for x in e.logs))
        self.assertEqual(bep._info_store("NIFTY")["loaded_at"].strftime("%H:%M"), "08:52")
        e.monitors["NIFTY"].reset_backfill.assert_called_once()

    def test_yesterday_ignored(self):
        settings_store.save_bep_upload("NIFTY", CSV, "old.csv", "2000-01-01", "08:52")
        e = self._engine()
        e.restore_bep()
        self.assertEqual(bep.csv_strikes("NIFTY"), set())
        self.assertEqual(e.logs, [])


if __name__ == "__main__":
    unittest.main()
