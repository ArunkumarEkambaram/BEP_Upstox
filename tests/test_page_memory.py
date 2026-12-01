"""Inputs remembered until the app restarts (page_memory.py)."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import page_memory as pm  # noqa: E402


class _El:
    def __init__(self, value=None, options=None):
        self.value, self.options, self.handlers = value, options, []

    def set_value(self, v):
        self.value = v
        for h in self.handlers:
            h(type("E", (), {"value": v})())

    def on_value_change(self, h):
        self.handlers.append(h)


class PageMemoryTest(unittest.TestCase):
    def tearDown(self):
        pm.clear("t")

    def test_restore_and_remember(self):
        a = pm.keep(_El(25900), "t", "ce")
        a.set_value(26000)                                   # typed
        b = pm.keep(_El(25900), "t", "ce")                   # page opened again
        self.assertEqual(b.value, 26000)

    def test_invalid_option_not_restored(self):
        pm.store("t")["tf"] = "15s"                          # seconds timeframe no longer offered
        r = pm.keep(_El(5, options=[1, 3, 5]), "t", "tf")
        self.assertEqual(r.value, 5)

    def test_clear_then_typing_still_remembered(self):
        a = pm.keep(_El(None), "t", "price")
        a.set_value(140)
        pm.clear("t")                                        # Add / Clear form
        self.assertEqual(pm.keep(_El(None), "t", "price").value, None)
        a.set_value(150)                                     # the same (still open) form typed again
        self.assertEqual(pm.store("t")["price"], 150)


if __name__ == "__main__":
    unittest.main()
