"""Floating Near BEP mini panel (user, 2 Dec): Strike, ▲ / ▼ and LTP - BEP for the 4 Near BEP rows."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import near_float  # noqa: E402


class NearFloatTest(unittest.TestCase):
    def test_rows(self):
        st = {"rows": [dict(strike=25850, opt="CE", side="above", diff=3.4),
                       dict(strike=25800, opt="CE", side="below", diff=-16.1),
                       dict(strike=25950, opt="PE", side="below", diff=None)]}
        r = near_float.mini_rows(st)
        self.assertEqual((r[0]["opt"], r[0]["arrow"], r[0]["diff"], r[0]["near"]), ("25850CE", "▲", "+3.40", True))
        self.assertEqual((r[1]["arrow"], r[1]["up"], r[1]["diff"], r[1]["near"]), ("▼", False, "-16.10", False))
        self.assertTrue(r[2]["empty"])
        html = near_float.table_html(r)
        self.assertIn('class="near"', html)
        self.assertIn("25850CE", html)
        self.assertIn("Waiting", near_float.table_html([]))
        self.assertEqual(near_float.mini_rows({}), [])


if __name__ == "__main__":
    unittest.main()
