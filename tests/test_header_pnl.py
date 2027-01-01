"""Top bar P&L chips (decision 118): today's total + the open trades of the current mode."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config  # noqa: E402
import engine as engine_mod  # noqa: E402


def _engine(rows, opens):
    e = engine_mod.Engine.__new__(engine_mod.Engine)
    e.order_log = rows
    e.order_mode = lambda o: o["mode"]
    e.open_pnl = lambda o: (1.0, opens[o["id"]]) if o["id"] in opens else None
    e.mode_pnl = lambda mode=None: {"total": 900.0}
    return e


class HeaderPnlTest(unittest.TestCase):
    def setUp(self):
        self.saved = config.BROKER_MODE

    def tearDown(self):
        config.BROKER_MODE = self.saved

    def test_open_trades_of_current_mode_only(self):
        config.BROKER_MODE = "dry"
        rows = [{"id": 1, "mode": "dry", "index": "NIFTY", "strike": 25100, "opt": "CE"},
                {"id": 2, "mode": "dry", "index": "NIFTY", "strike": 25200, "opt": "PE"},
                {"id": 3, "mode": "live", "index": "NIFTY", "strike": 25000, "opt": "CE"}]
        e = _engine(rows, {1: -320.0, 2: 100.0, 3: 5000.0})
        e.acct_pnl = {"pnl": 7777.0}                       # ignored outside Live
        h = e.header_pnl()
        self.assertEqual((h["total"], h["open"], len(h["trades"])), (900.0, -220.0, 2))
        self.assertEqual(h["trades"][0][0], "NIFTY 25100CE")

    def test_live_uses_upstox_figure(self):
        config.BROKER_MODE = "live"
        e = _engine([], {})
        e.acct_pnl = {"pnl": 1240.5}
        self.assertEqual(e.header_pnl()["total"], 1240.5)
        e.acct_pnl = {}
        self.assertEqual(e.header_pnl()["total"], 900.0)


if __name__ == "__main__":
    unittest.main()
