"""Order Details: no live LTP (no Upstox request) for closed orders; open ones keep it (user, 1 Dec)."""
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import positions  # noqa: E402
import trade_tracker  # noqa: E402


class Client:
    def __init__(self):
        self.asked = []

    def fetch_ltp(self, keys):
        self.asked.append(list(keys))
        return {k: 101.5 for k in keys}, None

    def fetch_intraday_candles(self, ik, minutes):
        return [], None


def _row(i, ik, closed):
    st = positions.new_state("dry", f"BEP-{i}", ik, 65, {}, 100.0)
    st.update(fill=100.0, fill_qty=65)
    if closed:
        st.update(exit=110.0, exit_time="10:30:00", closed="Target")
    return {"id": i, "index": "NIFTY", "strike": 25900, "opt": "CE", "status": "DRY RUN", "ik": ik,
            "ltp_live": 99.0, "bk": json.dumps(st)}


class ClosedLtpTest(unittest.TestCase):
    def test_only_open_orders_fetch_ltp(self):
        c = Client()
        rows = [_row(1, "NSE_FO|1", closed=True), _row(2, "NSE_FO|2", closed=False)]
        out, _ = trade_tracker.compute(c, rows, {}, live_ids={2})
        self.assertEqual(c.asked, [["NSE_FO|2"]])                # one request, only the open order's option
        self.assertEqual(out[1]["ltp_live"], "")                  # closed: LTP column cleared
        self.assertEqual(out[1]["points"], 10.0)                  # its result still from the exit
        self.assertEqual(out[2]["ltp_live"], 101.5)

    def test_all_closed_no_request(self):
        c = Client()
        trade_tracker.compute(c, [_row(1, "NSE_FO|1", closed=True)], {}, live_ids=set())
        self.assertEqual(c.asked, [])


if __name__ == "__main__":
    unittest.main()
