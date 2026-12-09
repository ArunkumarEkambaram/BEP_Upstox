"""Decision 69: Setup › Order mode › Start in (the order mode after a restart), saved in settings.json."""
import json
import os
import tempfile
import unittest
from unittest import mock

import config
import settings_store


def write(path, data):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f)


def read(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


class StartModeTest(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.path = os.path.join(self.d, "settings.json")
        self.p = mock.patch.object(settings_store, "PATH", self.path)
        self.p.start()
        self.old = (config.BROKER_START_MODE, config.BROKER_MODE, config.AUTO_ORDER_DRY_RUN)

    def tearDown(self):
        self.p.stop()
        config.BROKER_START_MODE, config.BROKER_MODE, config.AUTO_ORDER_DRY_RUN = self.old

    def test_default_dry(self):
        self.assertEqual(config.BROKER_START_MODE, "dry")

    def test_saved_and_loaded(self):
        config.BROKER_START_MODE = "live"
        settings_store.save()
        self.assertEqual(read(self.path)["broker_start"], "live")
        config.BROKER_START_MODE = "dry"
        settings_store.load()
        self.assertEqual(config.BROKER_START_MODE, "live")

    def test_bad_value_ignored(self):
        write(self.path, {"broker_start": "real"})
        config.BROKER_START_MODE = "dry"
        settings_store.load()
        self.assertEqual(config.BROKER_START_MODE, "dry")

    def test_engine_starts_in_it(self):
        from engine import Engine
        write(self.path, {"broker_start": "live"})
        e = Engine()
        self.assertEqual(config.BROKER_MODE, "live")
        self.assertFalse(config.AUTO_ORDER_DRY_RUN)
        self.assertTrue(any("Order mode: Live" in line for line in e.log_lines))

    def test_engine_dry_no_warning(self):
        from engine import Engine
        e = Engine()
        self.assertEqual(config.BROKER_MODE, "dry")
        self.assertTrue(config.AUTO_ORDER_DRY_RUN)
        self.assertTrue(any("Order mode: Dry run" in line for line in e.log_lines))

    def test_set_start_mode(self):
        from engine import Engine
        e = Engine()
        self.assertIn("start in Live", e.set_start_mode("live"))
        self.assertEqual(config.BROKER_START_MODE, "live")
        self.assertEqual(config.BROKER_MODE, "dry")                 # the running mode is not changed
        self.assertEqual(read(self.path)["broker_start"], "live")
        self.assertEqual(e.set_start_mode("x"), "Unknown mode.")


if __name__ == "__main__":
    unittest.main()
