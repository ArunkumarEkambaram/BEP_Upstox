"""Manual Entry form: SL / Target typed on the form (user, 8 Dec 2026)."""
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import exit_rules  # noqa: E402
import common_watch  # noqa: E402


class FormRuleTest(unittest.TestCase):
    def test_default_is_none(self):
        self.assertIsNone(exit_rules.form_rule("sl", "DEFAULT", 12))
        self.assertIsNone(exit_rules.form_rule("tgt", None, None))

    def test_types(self):
        r = exit_rules.form_rule("sl", "POINT", "15")
        self.assertEqual((r["kind"], r["type"], r["value"], r["tf"]), ("sl", "POINT", 15.0, None))
        r = exit_rules.form_rule("sl", "CANDLE5", 236)
        self.assertEqual((r["type"], r["value"], r["tf"]), ("CANDLE", 236.0, 5))
        r = exit_rules.form_rule("tgt", "CANDLE1", 300)
        self.assertEqual((r["kind"], r["type"], r["tf"]), ("tgt", "CANDLE", 1))
        r = exit_rules.form_rule("tgt", "LTP", 300)
        self.assertEqual((r["type"], r["value"]), ("LTP", 300.0))
        self.assertTrue(exit_rules.is_none(exit_rules.form_rule("tgt", "NONE", None)))
        self.assertEqual(exit_rules.parse(exit_rules.form_rule("sl", "LTP", 50))["type"], "LTP")

    def test_refused(self):
        for args in (("sl", "POINT", None), ("sl", "LTP", 0), ("tgt", "CANDLE3", "x"), ("sl", "NONE", None)):
            with self.assertRaises(ValueError):
                exit_rules.form_rule(*args)

    def test_choices_match(self):
        for k in exit_rules.FORM_TGT:
            if k not in ("DEFAULT", exit_rules.NONE):
                self.assertIsNotNone(exit_rules.form_rule("tgt", k, 10, {"strike": 25500, "opt": "PE"}))


class ManualCardTest(unittest.TestCase):
    def test_card_gets_rules(self):
        cw = common_watch.CommonWatch("NIFTY")
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.object(common_watch, "_file", lambda day: os.path.join(d, f"cw_{day}.json")):
            sl = exit_rules.form_rule("sl", "CANDLE5", 236)
            tgt = exit_rules.form_rule("tgt", "NONE", None)
            r = cw.add_manual(25950, "PE", 1, 53, None, "limit", sl=sl, tgt=tgt)
            self.assertEqual(r["c_sl"], sl)
            self.assertTrue(exit_rules.is_none(r["c_tgt"]))
            r2 = cw.add_manual(25950, "CE", 1)
            self.assertNotIn("c_sl", r2)
            self.assertNotIn("c_tgt", r2)


if __name__ == "__main__":
    unittest.main()
