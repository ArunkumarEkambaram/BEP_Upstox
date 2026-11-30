"""Expected move (points / day) <-> Manual vol, and HV 10 / 20 / 30 (bs_calc, bs_market, bs_pages.Inputs)."""
import os
import sys
import unittest
from math import exp, log, sqrt

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import bs_calc as bs  # noqa: E402
import bs_market  # noqa: E402
import bs_pages  # noqa: E402


class PointsSigmaTest(unittest.TestCase):
    def test_300_points_at_25600(self):
        self.assertAlmostEqual(bs.points_to_sigma(300, 25600) * 100, 18.60, 2)
        self.assertAlmostEqual(bs.sigma_to_points(0.16, 25600), 258.0, 0)          # VIX 16 ~ 258 pts / day
        self.assertAlmostEqual(bs.sigma_to_points(bs.points_to_sigma(275, 25000), 25000), 275, 9)

    def test_one_sigma_card_matches_with_one_trading_day(self):
        sig = bs.points_to_sigma(300, 25600)
        self.assertAlmostEqual(bs.one_sd_points(25600, 1 / bs.TRADING_DAYS, sig), 300, 6)


class HistVolTest(unittest.TestCase):
    def test_constant_moves(self):
        # alternating +1 % / -1 % days: sample stdev of the log returns, x sqrt(252)
        closes, c = [], 25000.0
        for i in range(31):
            closes.append(c)
            c *= 1.01 if i % 2 == 0 else 1 / 1.01
        hv = bs.hist_vol(closes, 10)
        r = log(1.01)
        sd = sqrt(sum((x - 0) ** 2 for x in [r, -r] * 5) / 9)          # 10 returns, mean 0
        self.assertAlmostEqual(hv, sd * sqrt(252), 9)
        self.assertIsNotNone(bs.hist_vol(closes, 30))
        self.assertIsNone(bs.hist_vol(closes, 31))                      # needs n + 1 closes

    def test_flat_is_zero(self):
        self.assertEqual(bs.hist_vol([100.0] * 12, 10), 0.0)


class FakeClient:
    calls = 0

    def fetch_daily_closes(self, key):
        FakeClient.calls += 1
        return [(f"2026-10-{d:02d}", 25000 * exp(0.01 * (d % 2))) for d in range(1, 32)], None


class HistVolsMarketTest(unittest.TestCase):
    def test_cached_for_the_day(self):
        bs_market._hv_cache.update(day=None, data=None)
        FakeClient.calls = 0
        a = bs_market.hist_vols(FakeClient(), "2026-11-30")
        b = bs_market.hist_vols(FakeClient(), "2026-11-30")
        self.assertEqual(FakeClient.calls, 1)
        self.assertIs(a, b)
        self.assertEqual(set(a["hv"]), {10, 20, 30})
        self.assertEqual(a["last"], "2026-10-31")
        bs_market.hist_vols(FakeClient(), "2026-12-01")
        self.assertEqual(FakeClient.calls, 2)


class InputsSyncTest(unittest.TestCase):
    def _st(self, spot=25600.0):
        st = bs_pages.Inputs()
        st.snap = {"spot": spot, "vix": 0.16, "rows": {}}
        return st

    def test_follows_vix_until_points_typed(self):
        st = self._st()
        st.sync_manual()
        self.assertEqual((st.sigma_source, st.sigma_manual), ("vix", 16.0))
        st.use_manual(points=300)
        self.assertEqual(st.sigma_source, "manual")
        self.assertAlmostEqual(st.sigma_manual, 18.6, 1)
        self.assertAlmostEqual(st.sigma(None), 0.186, 3)

    def test_points_fixed_sigma_follows_spot(self):
        st = self._st()
        st.use_manual(points=300)
        st.snap["spot"] = 24000.0
        st.sync_manual()
        self.assertAlmostEqual(st.sigma_manual, 300 / 24000 * sqrt(252) * 100, 2)

    def test_hv_click_and_back_to_vix(self):
        st = self._st()
        st.use_manual(points=300)
        st.use_manual(sigma_pct=12.345)                 # HV chip: σ typed, points no longer fixed
        self.assertIsNone(st.points_manual)
        self.assertEqual(st.sigma_manual, 12.35)
        st.sigma_source = "vix"
        st.sync_manual()
        self.assertEqual(st.sigma_manual, 16.0)


if __name__ == "__main__":
    unittest.main()
