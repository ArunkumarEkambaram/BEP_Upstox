"""A 2nd support on a strike alerts too (the 3rd and later don't); the star card is replaced if never ordered, ignored if
ordered (user, 30 Nov: 25750CE took support again at 10:25 with no alert)."""
import os
import sys
import tempfile
import unittest
import unittest.mock
from datetime import datetime, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import common_watch  # noqa: E402
import market_utils  # noqa: E402
import notifier  # noqa: E402
from bep_monitor import BepMonitor  # noqa: E402

IST = market_utils.IST


def _ev(time, close, nth=1):
    return {"index": "NIFTY", "strike": 25750, "opt": "CE", "bep": 164.73, "close": close, "time": time,
            "rule": 2, "in_window": True, "nth": nth}


class RepeatAlertTest(unittest.TestCase):
    def test_second_support_alerts_with_its_number(self):
        m = BepMonitor("NIFTY")
        t1 = IST.localize(datetime(2026, 11, 30, 9, 20))
        t2 = IST.localize(datetime(2026, 11, 30, 10, 20))
        t3 = IST.localize(datetime(2026, 11, 30, 10, 50))
        with unittest.mock.patch.object(market_utils, "is_market_open", lambda now=None: True):
            m._add_support(25750, "CE", t1, "09:25", 164.73, 166.95, 160.0, 2, t1 + timedelta(minutes=5, seconds=5))
            m._add_support(25750, "CE", t2, "10:25", 164.73, 167.80, 162.0, 2, t2 + timedelta(minutes=5, seconds=5))
            m._add_support(25750, "CE", t3, "10:55", 164.73, 166.20, 162.0, 2, t3 + timedelta(minutes=5, seconds=5))
        self.assertEqual([e["nth"] for e in m.new_support], [1, 2])               # no alert for the 3rd
        self.assertEqual([r["star"] for r in m.support["CE"]], [True, False, False])     # board mark unchanged

    def test_texts(self):
        self.assertEqual(notifier.nth_text(2), "2nd today")
        self.assertEqual(notifier.nth_text(11), "11th today")
        self.assertEqual(notifier.support_short([_ev("10:25", 167.8, 2)]),
                         ["⭐ Support 25750CE · touch and go · 2nd today"])
        self.assertIn("2nd today on this strike", notifier.support_label(_ev("10:25", 167.8, 2)))


class UpsertStarTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.cw = common_watch.CommonWatch("NIFTY")
        self.cw.save = lambda: None
        self.now = IST.localize(datetime(2026, 11, 30, 10, 31))

    def tearDown(self):
        self.tmp.cleanup()

    def test_added_replaced_ordered_same(self):
        r, how = self.cw.upsert_star(_ev("09:25", 166.95), self.now)
        self.assertEqual(how, "added")
        r["c_sl"] = '{"type": "POINT", "kind": "sl", "value": 12}'            # the user's own SL stays
        r2, how = self.cw.upsert_star(_ev("10:25", 167.80, 2), self.now)
        self.assertEqual((how, r2["id"], r2["trig_time"], r2["trig_close"]), ("replaced", r["id"], "10:25", 167.8))
        self.assertIn("POINT", r2["c_sl"])
        self.assertEqual(len([x for x in self.cw.rows if x.get("source") == "star"]), 1)
        self.assertEqual(self.cw.upsert_star(_ev("10:25", 167.80, 2), self.now), (None, "same"))
        r2.update(order_status="DRY RUN", order_id=3)                            # ordered: ignored
        self.assertEqual(self.cw.upsert_star(_ev("10:55", 166.20, 2), self.now), (None, "ordered"))

    def test_failed_card_never_ordered_is_replaced(self):
        r, _ = self.cw.upsert_star(_ev("09:25", 166.95), self.now)
        r.update(status="failed", fail_time="09:40")
        r2, how = self.cw.upsert_star(_ev("10:25", 167.80, 2), self.now)
        self.assertEqual((how, r2["status"], r2["fail_time"]), ("replaced", "triggered", ""))


if __name__ == "__main__":
    unittest.main()
