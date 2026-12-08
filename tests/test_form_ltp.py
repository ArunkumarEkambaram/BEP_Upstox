"""Manual Entry form: its LTP follows the 2 s batch / live feed (user, 8 Dec 2026: it only changed on ↻)."""
import asyncio
import os
import sys
import time
import unittest
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import engine as engine_mod  # noqa: E402


class Feed:
    def __init__(self):
        self.keys = None

    def set_keys(self, keys):
        self.keys = dict(keys)

    def ltp(self, ik):
        return 66.4 if ik == "NSE_FO|25950PE" else None


class Client:
    def __init__(self):
        self.asked = []

    def fetch_ltp(self, keys):
        self.asked.append(list(keys))
        return {k: 10.0 for k in keys}, None


def make_engine():
    e = engine_mod.Engine.__new__(engine_mod.Engine)
    e.connected = True
    e._opt_ltp_busy = False
    e.option_ltp = {}
    e.order_log = []
    e.ltp = {}
    e.watches = {"NIFTY": SimpleNamespace(rows=[])}
    e.monitors = {"NIFTY": SimpleNamespace(expiry="2026-12-15", cross=SimpleNamespace(rows=[]))}
    e.feed = Feed()
    e.client = Client()
    e.active = lambda: ["NIFTY"]
    e.log = lambda *a, **k: None
    e.bump = lambda *a: None
    return e


async def _direct(fn, *a):
    return fn(*a)


MAPPING = {25950: {"CE": "NSE_FO|25950CE", "PE": "NSE_FO|25950PE"}}


class FormLtpTest(unittest.TestCase):
    def run_refresh(self, e):
        with mock.patch.object(engine_mod.run, "io_bound", _direct), \
                mock.patch.object(engine_mod.market_utils, "is_market_open", lambda *a: True), \
                mock.patch.object(engine_mod.market_utils, "option_instrument_keys", lambda *a: (MAPPING, None)):
            asyncio.run(e.refresh_option_ltps())

    def test_form_option_joins_the_batch(self):
        e = make_engine()
        e.watch_form_option("NIFTY", 25950, "PE")
        self.run_refresh(e)
        self.assertIn("NSE_FO|25950PE", e.feed.keys)              # the feed follows it
        self.assertEqual(e.option_ltp[("NIFTY", 25950, "PE")], 66.4)
        self.assertEqual(e.client.asked, [])                      # the feed had it: no REST call

    def test_no_form_no_key(self):
        e = make_engine()
        self.run_refresh(e)
        self.assertIsNone(e.feed.keys)                            # nothing wanted, nothing asked
        self.assertEqual(e.client.asked, [])

    def test_dropped_after_keep(self):
        e = make_engine()
        e.watch_form_option("NIFTY", 25950, "CE")
        self.assertEqual(e.form_options(), {("NIFTY", 25950, "CE")})
        e.form_ltp[("NIFTY", 25950, "CE")] = time.monotonic() - 1   # not touched for FORM_LTP_KEEP s
        self.assertEqual(e.form_options(), set())
        self.assertEqual(e.form_ltp, {})

    def test_engine_without_attr(self):
        e = engine_mod.Engine.__new__(engine_mod.Engine)
        e.monitors = {"NIFTY": None}
        self.assertEqual(e.form_options(), set())
        e.watch_form_option("NIFTY", 26000, "PE")
        self.assertEqual(e.form_options(), {("NIFTY", 26000, "PE")})


if __name__ == "__main__":
    unittest.main()
