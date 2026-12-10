"""SENSEX for Manual Entry only (decision 75): no scans, its own expiry and lot size, its cards in the 2 s LTP batch."""
import asyncio
import os
import sys
import unittest
from datetime import datetime
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config  # noqa: E402
import engine as engine_mod  # noqa: E402
import market_utils  # noqa: E402
from bep_monitor import BepMonitor  # noqa: E402

SX = config.INDEXES["SENSEX"]["underlying_key"]


async def _direct(fn, *a):
    return fn(*a)


class Feed:
    def __init__(self):
        self.keys = None

    def set_keys(self, keys):
        self.keys = dict(keys)

    def ltp(self, ik):
        return None


class Client:
    def __init__(self, expiries=("2026-12-10", "2026-12-17"), lot=20):
        self.expiries, self.lot, self.asked = list(expiries), lot, []

    def fetch_option_expiries(self, key):
        return list(self.expiries), None

    def fetch_option_contracts(self, key, expiry):
        return [{"strike_price": 85000, "instrument_type": t, "instrument_key": f"BSE_FO|85000{t}",
                 "lot_size": self.lot} for t in ("CE", "PE")], None

    def fetch_ltp(self, keys):
        self.asked.append(list(keys))
        return {k: 210.0 for k in keys}, None


def make_engine(client=None):
    e = engine_mod.Engine.__new__(engine_mod.Engine)
    e.connected = True
    e._opt_ltp_busy = False
    e.option_ltp, e.order_log, e.ltp = {}, [], {}
    e.watches = {"NIFTY": SimpleNamespace(rows=[]), "SENSEX": SimpleNamespace(rows=[])}
    e.monitors = {"NIFTY": SimpleNamespace(expiry="2026-12-15", cross=SimpleNamespace(rows=[])),
                  "SENSEX": BepMonitor("SENSEX")}
    e.feed = Feed()
    e.client = client or Client()
    e.logs = []
    e.log = e.logs.append
    e.bump = lambda *a: None
    return e


class SensexManualTest(unittest.TestCase):
    def setUp(self):
        self.lot = config.INDEXES["SENSEX"]["lot_size"]
        market_utils._option_key_cache.clear()
        market_utils._option_lot_cache.clear()

    def tearDown(self):
        config.INDEXES["SENSEX"]["lot_size"] = self.lot
        market_utils._option_key_cache.clear()
        market_utils._option_lot_cache.clear()

    def test_sensex_is_manual_only(self):
        e = make_engine()
        self.assertEqual(e.active(), ["NIFTY"])                  # no scans / Pair / Near for SENSEX
        self.assertEqual(e.manual_only(), ["SENSEX"])
        self.assertEqual(e.card_indexes(), ["NIFTY", "SENSEX"])
        self.assertEqual(config.INDEXES["SENSEX"]["strike_interval"], 100)
        self.assertIn("SENSEX", config.AUTO_ORDER)                # its own order defaults

    def test_lot_size_from_contracts(self):
        mapping, _ = market_utils.option_instrument_keys(Client(lot=25), "2027-01-07", SX)
        self.assertEqual(mapping[85000]["CE"], "BSE_FO|85000CE")
        self.assertEqual(market_utils.option_lot_size(SX, "2027-01-07"), 25)
        self.assertIsNone(market_utils.option_lot_size(SX, "2027-01-14"))

    def run_step(self, e, now):
        with mock.patch.object(engine_mod.run, "io_bound", _direct):
            asyncio.run(e._manual_index_step("SENSEX", now))

    def test_step_sets_expiry_and_lot(self):
        e = make_engine(Client(lot=25))
        self.run_step(e, datetime(2026, 12, 10, 9, 20))
        self.assertEqual(e.monitors["SENSEX"].expiry, "2026-12-10")
        self.assertEqual(config.INDEXES["SENSEX"]["lot_size"], 25)
        self.assertIsNone(e.monitors["SENSEX"].strikes)           # no Support board work

    def test_expiry_rolls_over(self):
        e = make_engine(Client(expiries=("2026-12-17",)))
        e.monitors["SENSEX"].expiry = "2026-12-10"
        self.run_step(e, datetime(2026, 12, 11, 9, 20))
        self.assertEqual(e.monitors["SENSEX"].expiry, "2026-12-17")

    def test_lot_kept_while_an_order_is_open(self):
        e = make_engine(Client(lot=25))
        o = {"id": 1, "index": "SENSEX"}
        e.order_log = [o]
        e.is_open = lambda x: x is o
        e.entry_open = lambda x: False
        self.run_step(e, datetime(2026, 12, 10, 9, 20))
        self.assertEqual(config.INDEXES["SENSEX"]["lot_size"], self.lot)

    def test_sensex_card_in_ltp_batch(self):
        e = make_engine()
        e.monitors["SENSEX"].expiry = "2026-12-10"
        e.watches["SENSEX"].rows = [{"source": "manual", "strike": 85000, "opt": "PE"}]
        mapping = {85000: {"CE": "BSE_FO|85000CE", "PE": "BSE_FO|85000PE"}}
        with mock.patch.object(engine_mod.run, "io_bound", _direct), \
                mock.patch.object(engine_mod.market_utils, "is_market_open", lambda *a: True), \
                mock.patch.object(engine_mod.market_utils, "option_instrument_keys", lambda *a: (mapping, None)):
            asyncio.run(e.refresh_option_ltps())
        self.assertEqual(e.option_ltp[("SENSEX", 85000, "PE")], 210.0)
        self.assertIn("BSE_FO|85000PE", e.feed.keys)


if __name__ == "__main__":
    unittest.main()
