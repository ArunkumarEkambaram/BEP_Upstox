"""The option expiry rolls over on the always-on server (9 Dec 2026: the app kept the 8 Dec expiry all day,
so every option LTP was "--")."""
import unittest
from datetime import datetime
from unittest import mock

import pytz

import bep_monitor
import upstox_client
from bep_monitor import BepMonitor

IST = pytz.timezone("Asia/Kolkata")


class _Resp:
    status_code = 200

    def __init__(self, data):
        self._data = data

    def json(self):
        return {"data": self._data}


class _Clock(datetime):
    at = IST.localize(datetime(2026, 12, 9, 0, 0, 5))

    @classmethod
    def now(cls, tz=None):
        return cls.at


class ExpiryListTest(unittest.TestCase):
    def test_expired_series_left_out(self):
        contracts = [{"expiry": "2026-12-08"}, {"expiry": "2026-12-15"}, {"expiry": "2026-12-22"}]
        with mock.patch.object(upstox_client.requests, "get", return_value=_Resp(contracts)), \
                mock.patch.object(upstox_client, "datetime", _Clock):
            lst, err = upstox_client.UpstoxClient("t").fetch_option_expiries("NSE_INDEX|Nifty 50")
        self.assertIsNone(err)
        self.assertEqual(lst, ["2026-12-15", "2026-12-22"])

    def test_expiry_day_itself_kept(self):
        contracts = [{"expiry": "2026-12-08"}, {"expiry": "2026-12-15"}]
        _Clock.at = IST.localize(datetime(2026, 12, 8, 15, 0))
        try:
            with mock.patch.object(upstox_client.requests, "get", return_value=_Resp(contracts)), \
                    mock.patch.object(upstox_client, "datetime", _Clock):
                lst, _ = upstox_client.UpstoxClient("t").fetch_option_expiries("k")
        finally:
            _Clock.at = IST.localize(datetime(2026, 12, 9, 0, 0, 5))
        self.assertEqual(lst[0], "2026-12-08")


class MonitorRolloverTest(unittest.TestCase):
    def test_past_expiry_read_again(self):
        m = BepMonitor("NIFTY")
        m.expiry = "2026-12-08"
        now = IST.localize(datetime(2026, 12, 9, 9, 20))
        with mock.patch.object(bep_monitor.market_utils, "current_weekly_expiry", return_value="2026-12-15") as cur, \
                mock.patch.object(m, "_refresh_quotes"), mock.patch.object(m, "_schedule"), \
                mock.patch.object(m, "_process", return_value=False), \
                mock.patch.object(m, "_cross_step", return_value=False), \
                mock.patch.object(m, "_update_first", return_value=False), \
                mock.patch.object(m, "_update_latest", return_value=False):
            res = m.step(object(), 25985.0, None, now)
        cur.assert_called_once()
        self.assertEqual(m.expiry, "2026-12-15")
        self.assertTrue(any("2026-12-08 has passed" in x for x in res["logs"]))

    def test_current_expiry_kept(self):
        m = BepMonitor("NIFTY")
        m.expiry = "2026-12-15"
        now = IST.localize(datetime(2026, 12, 9, 9, 20))
        with mock.patch.object(bep_monitor.market_utils, "current_weekly_expiry") as cur, \
                mock.patch.object(m, "_refresh_quotes"), mock.patch.object(m, "_schedule"), \
                mock.patch.object(m, "_process", return_value=False), \
                mock.patch.object(m, "_cross_step", return_value=False), \
                mock.patch.object(m, "_update_first", return_value=False), \
                mock.patch.object(m, "_update_latest", return_value=False):
            m.step(object(), 25985.0, None, now)
        cur.assert_not_called()
        self.assertEqual(m.expiry, "2026-12-15")


if __name__ == "__main__":
    unittest.main()
