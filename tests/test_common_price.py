"""Decision 67: Black-Scholes › Common price - the price where a strike's CE and PE meet (Black-76 with F = K),
each strike on its own IV, the Freeze snapshot and the '+ Pair' card."""
import os
import sys
import tempfile
import unittest
from datetime import datetime
from math import exp, sqrt
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import bs_calc as bs  # noqa: E402
import common_pages  # noqa: E402
import common_price as cp  # noqa: E402
import common_watch  # noqa: E402
import engine as engine_mod  # noqa: E402

R = 0.0588
T = (6 + (15.5 - (9 + 26 / 60)) / 24) / 365       # 09:26 on Wed 9 Dec to 15:30 on Tue 15 Dec, calendar time


def chain(S, sigma, T, strikes):
    """Option-chain rows priced with one sigma (Black-Scholes on the spot)."""
    return {k: {"CE": {"ltp": round(bs.price(S, k, T, R, sigma, bs.CE), 2)},
                "PE": {"ltp": round(bs.price(S, k, T, R, sigma, bs.PE), 2)}} for k in strikes}


class MeetingPriceTest(unittest.TestCase):
    def test_9_dec_26000_is_192(self):
        """The friend's call: 26000 CE / PE common price 192 at 09:26 matches an IV of about 14.16 %."""
        self.assertAlmostEqual(cp.meeting_price(26000, T, R, 0.1416), 192.0, delta=0.3)

    def test_closed_form_and_black76(self):
        K, s = 26000, 0.15
        closed = K * exp(-R * T) * (2 * bs.norm_cdf(s * sqrt(T) / 2) - 1)
        self.assertAlmostEqual(cp.meeting_price(K, T, R, s), closed, places=6)
        self.assertAlmostEqual(cp.meeting_price(K, T, R, s), bs.black76_price(K, K, T, R, s, bs.CE), places=6)
        self.assertAlmostEqual(cp.meeting_price(K, T, R, s), 0.4 * K * s * sqrt(T), delta=1.0)

    def test_ce_equals_pe_at_nifty_needed(self):
        K, s = 25900, 0.14
        S = cp.nifty_needed(K, T, R)
        ce, pe = bs.price(S, K, T, R, s, bs.CE), bs.price(S, K, T, R, s, bs.PE)
        self.assertAlmostEqual(ce, pe, places=6)
        self.assertAlmostEqual(ce, cp.meeting_price(K, T, R, s), places=6)

    def test_needed_with_black76_gap(self):
        self.assertAlmostEqual(cp.nifty_needed(26000, T, R, basis=10.0), cp.nifty_needed(26000, T, R) - 10.0)

    def test_bad_inputs(self):
        for args in ((26000, 0, R, 0.14), (26000, T, R, None), (26000, T, R, 0), (0, T, R, 0.14)):
            self.assertIsNone(cp.meeting_price(*args))

    def test_decay_lowers_it(self):
        self.assertLess(cp.meeting_price(26000, T * 0.8, R, 0.1416), cp.meeting_price(26000, T, R, 0.1416))

    def test_tick(self):
        self.assertEqual(cp.tick(191.97), 191.95)
        self.assertEqual(cp.tick(192.03), 192.05)


class StrikeIvTest(unittest.TestCase):
    def test_otm_leg(self):
        S = 25975.0
        self.assertEqual(cp.otm_leg(26000, S, T, R), bs.PE)       # forward ~26,001: 26000 is just below it
        self.assertEqual(cp.otm_leg(26000, 25950.0, T, R), bs.CE)  # forward ~25,976: 26000 is above it
        self.assertEqual(cp.otm_leg(25900, S, T, R), bs.PE)
        self.assertEqual(cp.otm_leg(26100, S, T, R), bs.CE)

    def test_iv_from_otm_leg_and_fallback(self):
        S, s = 25975.0, 0.142
        ltps = {"CE": bs.price(S, 26200, T, R, s, bs.CE), "PE": None}
        iv, leg = cp.strike_iv(26200, ltps, S, T, R)
        self.assertEqual(leg, bs.CE)
        self.assertAlmostEqual(iv, s, places=4)
        iv, leg = cp.strike_iv(25800, {"CE": bs.price(S, 25800, T, R, s, bs.CE), "PE": None}, S, T, R)
        self.assertEqual(leg, bs.CE)                              # OTM PE missing: the CE is used
        self.assertAlmostEqual(iv, s, places=4)
        self.assertEqual(cp.strike_iv(25800, {}, S, T, R), (None, None))


class TableTest(unittest.TestCase):
    def test_rows(self):
        S, s = 25975.0, 0.1416
        rows = cp.table(chain(S, s, T, range(25700, 26250, 50)), S, S, T, R, 26000, 50, 5)
        self.assertEqual([r["strike"] for r in rows], list(range(25750, 26251, 50)))
        self.assertEqual([r["strike"] for r in rows if r["atm"]], [26000])
        r26 = next(r for r in rows if r["strike"] == 26000)
        self.assertAlmostEqual(r26["common"], 192.0, delta=0.4)    # own IV ~ 14.16 % back from the LTPs
        self.assertAlmostEqual(r26["dist"], cp.nifty_needed(26000, T, R) - S, places=6)
        far = next(r for r in rows if r["strike"] == 25750)
        self.assertGreater(far["avg"], far["common"] + 5)          # simple average too high far from the strike
        self.assertLess(far["dist"], 0)                            # NIFTY must fall to get there
        self.assertIsNone(next(r for r in rows if r["strike"] == 26250)["common"])   # no LTPs in the chain

    def test_freeze(self):
        rows = cp.table(chain(25975.0, 0.14, T, range(25750, 26300, 50)), 25975.0, 25975.0, T, R, 26000, 50, 5)
        when = datetime(2026, 12, 9, 9, 26, 10)
        snap = cp.freeze(rows, when, "2026-12-15", 25975.0)
        self.assertEqual(snap["time"], "09:26:10")
        self.assertAlmostEqual(snap["rows"][26000]["common"], rows[5]["common"])
        self.assertIs(cp.frozen_for(snap, "2026-12-09", "2026-12-15"), snap)
        self.assertIsNone(cp.frozen_for(snap, "2026-12-10", "2026-12-15"))     # another day
        self.assertIsNone(cp.frozen_for(snap, "2026-12-09", "2026-12-22"))     # another expiry
        self.assertIsNone(cp.frozen_for(None, "2026-12-09", "2026-12-15"))

    def test_view_rows(self):
        S = 25975.0
        rows = cp.table(chain(S, 0.1416, T, range(25750, 26300, 50)), S, S, T, R, 26000, 50, 5)
        v = common_pages.view_rows(rows)
        r26 = next(x for x in v if x["strike"] == 26000)
        self.assertTrue(r26["meet"] and r26["atm"])
        self.assertEqual(sum(x["meet"] for x in v), 1)
        self.assertEqual(r26["frozen"], "")
        self.assertEqual(r26["pair_price"], f"{cp.tick(rows[5]['common']):.2f}")
        snap = {"rows": {26000: {"common": 195.0}}}
        r26 = next(x for x in common_pages.view_rows(rows, snap) if x["strike"] == 26000)
        self.assertEqual(r26["frozen"], "195.00")
        self.assertEqual(r26["pair_price"], "195.00")             # '+ Pair' uses the frozen number
        self.assertTrue(r26["frozen_sub"].startswith("now -"))
        same = {"rows": {26000: {"common": rows[5]["common"]}}}
        r26 = next(x for x in common_pages.view_rows(rows, same) if x["strike"] == 26000)
        self.assertEqual(r26["frozen_sub"], "now +0.00")         # no "-0.00"


class AddPairTest(unittest.TestCase):
    def test_add_once(self):
        e = engine_mod.Engine.__new__(engine_mod.Engine)
        e.log_lines = []
        e.log = e.log_lines.append
        e.bump = lambda *k: None
        e.watches = {"NIFTY": common_watch.CommonWatch("NIFTY")}
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.object(common_watch, "_file", lambda day: os.path.join(d, f"cw_{day}.json")):
            r, added = e.add_common_pair("NIFTY", 26000, 192.0)
            self.assertTrue(added)
            self.assertEqual((r["kind"], r["ce_strike"], r["pe_strike"], r["ce_price"], r["pe_price"], r["buffer"],
                              r["tf"], r["trig_on"], r["auto_open"]),
                             ("pair", 26000, 26000, 192.0, 192.0, 0.0, 5, "close", False))
            r2, added = e.add_common_pair("NIFTY", 26000, 192.0)
            self.assertFalse(added)
            self.assertIs(r2, r)
            _, added = e.add_common_pair("NIFTY", 26000, 190.0)    # another price: a new card
            self.assertTrue(added)
            self.assertEqual(len(e.watches["NIFTY"].rows), 2)
            self.assertTrue(any("Common price" in line for line in e.log_lines))


if __name__ == "__main__":
    unittest.main()
