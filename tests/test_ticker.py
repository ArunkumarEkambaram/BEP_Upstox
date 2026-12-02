"""Header ticker (user, 2 Dec): NIFTY + GIFT NIFTY + up to 10 own items; add / remove; the HTML."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config  # noqa: E402
import ticker  # noqa: E402


class TickerTest(unittest.TestCase):
    def test_add_remove(self):
        items, err = ticker.add_item([], "NSE_INDEX|Nifty Bank", "BANKNIFTY")
        self.assertIsNone(err)
        self.assertIn("already", ticker.add_item(items, "NSE_INDEX|Nifty Bank", "BANKNIFTY")[1])
        full = [{"key": f"k{i}", "label": f"L{i}"} for i in range(config.TICKER_MAX)]
        self.assertIn("at most", ticker.add_item(full, "x", "X")[1])
        self.assertEqual(ticker.remove_item(items, "NSE_INDEX|Nifty Bank"), [])

    def test_entries_html(self):
        rows = ticker.entries(25670, -223.25, 25836, 101.5, 166, [{"key": "k", "label": "BANKNIFTY"},
                                                                  {"key": "m", "label": "NOQUOTE"}],
                              {"k": {"ltp": 63785.55, "net_change": -382.5}})
        self.assertEqual([r["label"] for r in rows], ["Nifty 50", "GIFT NIFTY", "BANKNIFTY", "NOQUOTE"])
        self.assertAlmostEqual(rows[0]["pct"], -223.25 / (25670 + 223.25) * 100)
        h = ticker.html_of(rows)
        self.assertIn('<span class="dn">-223.25 (-0.86%)</span>', h)
        self.assertIn("+166.00 vs NIFTY", h)
        self.assertIn("<b>NOQUOTE</b> --", h)


if __name__ == "__main__":
    unittest.main()
