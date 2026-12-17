"""Floating Near BEP mini panel (user, 2 Dec): Strike, ▲ / ▼ and LTP - BEP for the 4 Near BEP rows."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import near_float  # noqa: E402


class NearFloatTest(unittest.TestCase):
    def test_rows(self):
        st = {"rows": [dict(strike=25850, opt="CE", side="above", diff=3.4, bep=100.5),
                       dict(strike=25800, opt="CE", side="below", diff=-16.1),
                       dict(strike=25950, opt="PE", side="below", diff=None)]}
        r = near_float.mini_rows(st)
        self.assertEqual((r[0]["opt"], r[0]["arrow"], r[0]["diff"], r[0]["near"]), ("25850CE", "▲", "+3.40", True))
        self.assertEqual((r[1]["arrow"], r[1]["up"], r[1]["diff"], r[1]["near"]), ("▼", False, "-16.10", False))
        self.assertEqual((r[0]["bep"], r[1]["bep"]), ("100.50", "--"))
        self.assertTrue(r[2]["empty"])
        html = near_float.table_html(r)
        self.assertIn('class="near pick"', html)
        self.assertIn("emitEvent('bep_float_pick', {strike: 25850, opt: 'CE'})", html)
        self.assertEqual(html.count("bep_float_pick"), 2)                     # not on the empty slot
        self.assertIn("25850CE", html)
        self.assertIn(">100.50</td>", html)
        self.assertIn("Waiting", near_float.table_html([]))
        self.assertEqual(near_float.mini_rows({}), [])


    def test_pick_manual(self):
        import collections
        import engine as engine_mod

        class CW:
            def __init__(self):
                self.rows = []

            def add_manual(self, strike, opt, lots, *a):
                r = {"id": len(self.rows) + 1, "source": "manual", "strike": strike, "opt": opt, "qty": lots,
                     "status": "triggered", "order_status": ""}
                self.rows.append(r)
                return r
        e = engine_mod.Engine.__new__(engine_mod.Engine)
        e.versions = collections.defaultdict(int)
        e.log_lines, e.events, e.event_seq = [], [], 0
        e.watches = {"NIFTY": CW()}
        r, added = e.pick_manual("NIFTY", 25850, "CE")
        self.assertTrue(added)
        self.assertEqual((r["strike"], r["opt"], r["qty"]), (25850, "CE", 1))
        r2, added2 = e.pick_manual("NIFTY", 25850, "CE")           # not placed yet: the same card
        self.assertFalse(added2)
        self.assertIs(r2, r)
        r["order_status"] = "DRY RUN"                               # placed: a click adds a new one
        self.assertTrue(e.pick_manual("NIFTY", 25850, "CE")[1])
        self.assertTrue(e.pick_manual("NIFTY", 25850, "PE")[1])


if __name__ == "__main__":
    unittest.main()
