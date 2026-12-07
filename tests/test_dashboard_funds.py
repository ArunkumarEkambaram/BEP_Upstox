"""Dashboard Funds available + Today P&L per order mode + Upstox account P&L (decision 58). Nothing is sent:
requests.get is faked."""
import asyncio
import json
import os
import sys
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config  # noqa: E402
import engine as engine_mod  # noqa: E402
import positions  # noqa: E402
import upstox_client  # noqa: E402
from brokers import base as bk  # noqa: E402


class Resp:
    def __init__(self, code, body):
        self.status_code, self._body = code, body
        self.text = json.dumps(body)

    def json(self):
        return self._body


FUNDS = {"status": "success", "data": {"equity": {"used_margin": 9750.5, "payin_amount": 200.0, "span_margin": 0.0,
                                                  "adhoc_margin": 0.0, "notional_cash": 0.0,
                                                  "available_margin": 15507.46, "exposure_margin": 0.0},
                                       "commodity": {"available_margin": 0}}}
POSITIONS = {"status": "success", "data": [
    {"instrument_token": "NSE_FO|1", "quantity": 0, "pnl": -884.0, "realised": -884.0, "unrealised": 0.0},
    {"instrument_token": "NSE_FO|2", "quantity": 65, "pnl": 325.5, "realised": 0.0, "unrealised": 325.5},
    {"instrument_token": "NSE_FO|3", "quantity": 0, "realised": 100.0, "unrealised": 0.0}]}   # no pnl field


class ClientTest(unittest.TestCase):
    def setUp(self):
        self.c = upstox_client.UpstoxClient("t")

    def test_funds(self):
        with mock.patch.object(upstox_client.requests, "get", return_value=Resp(200, FUNDS)) as g:
            f, err = self.c.fetch_funds()
        self.assertIsNone(err)
        self.assertEqual(f, {"available": 15507.46, "used": 9750.5, "payin": 200.0})
        self.assertTrue(g.call_args.args[0].endswith("/v2/user/get-funds-and-margin"))
        self.assertEqual(g.call_args.kwargs["params"], {"segment": "SEC"})

    def test_funds_off_at_night(self):
        body = {"status": "error", "errors": [{"errorCode": "UDAPI100072",
                                               "message": "The Funds service is accessible from 5:30 AM to 12:00 AM"
                                                          " IST daily"}]}
        with mock.patch.object(upstox_client.requests, "get", return_value=Resp(423, body)):
            f, err = self.c.fetch_funds()
        self.assertIsNone(f)
        self.assertTrue(err.startswith("UDAPI100072: The Funds service"))

    def test_positions_pnl(self):
        with mock.patch.object(upstox_client.requests, "get", return_value=Resp(200, POSITIONS)):
            p, err = self.c.fetch_positions_pnl()
        self.assertIsNone(err)
        self.assertEqual(p, {"pnl": -458.5, "realised": -784.0, "unrealised": 325.5, "n": 3, "open": 1})


def _order(oid, mode, status, pnl=None, fill=100.0):
    st = positions.new_state(mode, f"BEP-{oid}", "NSE_FO|1", 65, {"sl": {"type": "POINT", "value": 12}}, fill)
    st.update(entry_id="E", entry_st=bk.COMPLETE, fill=fill, fill_qty=65, high=fill)
    o = {"id": oid, "time": "10:00:00", "index": "NIFTY", "opt": "CE", "strike": 25900, "kind": "Manual entry",
         "status": status, "entry": fill, "filled_qty": 65, "qty": 1, "points": "--", "pnl": "--"}
    if pnl is not None:
        st.update(exit=fill + pnl / 65, exit_time="10:30:00", closed="Target")
        o.update(exit=fill + pnl / 65, points=round(pnl / 65, 2), pnl=pnl)
    o["bk"] = json.dumps(st)
    return o


class ModePnlTest(unittest.TestCase):
    def setUp(self):
        self.saved = config.BROKER_MODE
        e = engine_mod.Engine.__new__(engine_mod.Engine)
        e.order_log = [_order(1, "dry", "DRY RUN", pnl=650.0), _order(2, "live", "SENT", pnl=-325.0),
                       _order(3, "live", "SENT"),                         # open: LTP 104 → +260
                       {"id": 4, "status": "DRY RUN", "opt": "CE", "strike": 25900, "index": "NIFTY",
                        "entry": 90.0, "exit": 95.0, "points": 5.0, "pnl": 325.0}]   # old row without bk
        e.option_ltp = {("NIFTY", 25900, "CE"): 104.0}
        self.e = e

    def tearDown(self):
        config.BROKER_MODE = self.saved

    def test_only_the_current_mode_counts(self):
        config.BROKER_MODE = "live"
        s = self.e.mode_pnl()
        self.assertEqual((s["pnl"], s["open_pnl"], s["total"]), (-325.0, 260.0, -65.0))
        config.BROKER_MODE = "dry"
        s = self.e.mode_pnl()
        self.assertEqual((s["pnl"], s["open_pnl"], s["total"]), (975.0, 0.0, 975.0))
        self.assertEqual(self.e.mode_pnl("sandbox")["total"], 0.0)


class FakeClient:
    def __init__(self):
        self.calls, self.funds_err = [], None

    def fetch_funds(self):
        self.calls.append("funds")
        return (None, self.funds_err) if self.funds_err else ({"available": 15507.46, "used": 9750.5,
                                                               "payin": 200.0}, None)

    def fetch_positions_pnl(self):
        self.calls.append("positions")
        return {"pnl": -458.5, "realised": -784.0, "unrealised": 325.5, "n": 3, "open": 1}, None


class RefreshTest(unittest.TestCase):
    def setUp(self):
        self.saved = config.BROKER_MODE
        e = engine_mod.Engine.__new__(engine_mod.Engine)
        e.connected, e.client, e.log_lines = True, FakeClient(), []
        e.log = e.log_lines.append
        self.e = e

        async def io_bound(fn, *a):
            return fn(*a)
        p = mock.patch.object(engine_mod.run, "io_bound", io_bound)
        p.start()
        self.addCleanup(p.stop)

    def tearDown(self):
        config.BROKER_MODE = self.saved

    def test_dry_run_reads_funds_only(self):
        config.BROKER_MODE = "dry"
        self.assertTrue(self.e.funds_due())
        asyncio.run(self.e.refresh_funds())
        self.assertEqual(self.e.client.calls, ["funds"])
        self.assertEqual(self.e.funds["available"], 15507.46)
        self.assertFalse(self.e.funds_due())                     # not again within the interval

    def test_live_also_reads_the_account_pnl(self):
        config.BROKER_MODE = "live"
        asyncio.run(self.e.refresh_funds())
        self.assertEqual(self.e.client.calls, ["funds", "positions"])
        self.assertEqual(self.e.acct_pnl["pnl"], -458.5)

    def test_error_keeps_the_last_value_and_logs_once(self):
        config.BROKER_MODE = "dry"
        asyncio.run(self.e.refresh_funds())
        self.e.client.funds_err = "UDAPI100072: off"
        for _ in range(2):
            self.e._funds_at = -1e9
            asyncio.run(self.e.refresh_funds())
        self.assertEqual((self.e.funds["available"], self.e.funds["err"]), (15507.46, "UDAPI100072: off"))
        self.assertEqual(sum("funds unavailable" in m for m in self.e.log_lines), 1)

    def test_not_connected_not_due(self):
        self.e.connected = False
        self.assertFalse(self.e.funds_due())
        self.e.connected, self.e._funds_at = True, time.monotonic()
        self.assertFalse(self.e.funds_due())


if __name__ == "__main__":
    unittest.main()
