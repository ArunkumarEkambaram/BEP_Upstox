"""Cross-check of bs_calc.py against an independent Black-Scholes: qtmath (github.com/51bodila/quant-trading-math).

Test-only: the app never imports qtmath. Install it with `pip install -r requirements-dev.txt`; without it these
tests are skipped and the rest of the suite runs as before.

Mind the two conventions:
  bs_calc: price(S, K, T, r, sigma, "CE"); theta per day (year_days), vega per 1 volatility point (1 %).
  qtmath:  black_scholes_call(S, K, r, sigma, T); theta per year, vega per 1.00 of volatility.
"""
import itertools
import os
import sys
import unittest
from math import exp

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import bs_calc as bs  # noqa: E402

try:
    from qtmath import derivatives as qd
except ImportError:          # not installed: skip, the app does not need it
    qd = None

R = 0.065
SPOT = 24000
STRIKES = range(21000, 27001, 250)
TIMES = (1 / (365 * 24), 1 / 365, 3 / 365, 7 / 365, 30 / 365, 90 / 365, 1.0)   # 1 hour .. 1 year
SIGMAS = (0.08, 0.15, 0.30, 0.60)
KINDS = ((bs.CE, "call"), (bs.PE, "put"))


def grid():
    return itertools.product(STRIKES, TIMES, SIGMAS, KINDS)


def q_price(S, K, T, r, sigma, kind, q=0.0):
    f = qd.black_scholes_call if kind == "call" else qd.black_scholes_put
    return float(f(S, K, r, sigma, T, q=q))


@unittest.skipIf(qd is None, "qtmath not installed (pip install -r requirements-dev.txt)")
class TestCrossCheckQtmath(unittest.TestCase):
    def test_price_matches(self):
        for K, T, s, (opt, kind) in grid():
            with self.subTest(K=K, T=T, sigma=s, opt=opt):
                self.assertAlmostEqual(bs.price(SPOT, K, T, R, s, opt), q_price(SPOT, K, T, R, s, kind), places=6)

    def test_greeks_match_in_bs_calc_units(self):
        for K, T, s, (opt, kind) in grid():
            g = bs.greeks(SPOT, K, T, R, s, opt)
            with self.subTest(K=K, T=T, sigma=s, opt=opt):
                self.assertAlmostEqual(g["delta"], float(qd.delta(SPOT, K, R, s, T, kind)), places=9)
                self.assertAlmostEqual(g["gamma"], float(qd.gamma(SPOT, K, R, s, T)), places=12)
                self.assertAlmostEqual(g["theta"], float(qd.theta(SPOT, K, R, s, T, kind)) / 365, places=6)
                self.assertAlmostEqual(g["vega"], float(qd.vega(SPOT, K, R, s, T)) / 100, places=6)

    def test_theta_per_trading_day(self):
        g = bs.greeks(SPOT, 24000, 7 / 365, R, 0.15, bs.CE, year_days=bs.TRADING_DAYS)
        self.assertAlmostEqual(g["theta"], float(qd.theta(SPOT, 24000, R, 0.15, 7 / 365, "call")) / 252, places=6)

    def test_implied_vol_matches(self):
        checked = 0
        for K, T, s, (opt, kind) in grid():
            px = bs.price(SPOT, K, T, R, s, opt)
            fwd = SPOT - K * exp(-R * T)
            intrinsic = max(fwd, 0.0) if opt == bs.CE else max(-fwd, 0.0)
            if px < 0.05 or px - intrinsic < 0.05:      # no time value worth solving for (as on a real chain)
                continue
            iv_b = bs.implied_vol(px, SPOT, K, T, R, opt)
            iv_q = float(qd.implied_vol(px, SPOT, K, R, T, kind))
            with self.subTest(K=K, T=T, sigma=s, opt=opt):
                self.assertIsNotNone(iv_b)
                self.assertAlmostEqual(iv_b, iv_q, places=5)      # bs_calc bisects to 1e-6
                self.assertAlmostEqual(iv_b, s, places=5)
            checked += 1
        self.assertGreater(checked, 500)

    def test_black76_forward_equals_dividend_yield(self):
        # NIFTY's dividend yield priced two ways: qtmath's q vs bs_calc's forward (Black-76 / spot_equiv).
        S, K, T, s, q = 24000, 24000, 7 / 365, 0.15, 0.012
        F = S * exp((R - q) * T)
        for opt, kind in KINDS:
            ref = q_price(S, K, T, R, s, kind, q=q)
            with self.subTest(opt=opt):
                self.assertAlmostEqual(bs.black76_price(F, K, T, R, s, opt), ref, places=6)
                self.assertAlmostEqual(bs.price(bs.spot_equiv(F, T, R), K, T, R, s, opt), ref, places=6)

    def test_implied_forward_recovers_the_forward(self):
        S, T, s, q = 24000, 7 / 365, 0.15, 0.012
        F = S * exp((R - q) * T)
        rows = {k: {bs.CE: {"ltp": q_price(S, k, T, R, s, "call", q=q)},
                    bs.PE: {"ltp": q_price(S, k, T, R, s, "put", q=q)}} for k in range(23800, 24201, 50)}
        self.assertAlmostEqual(bs.implied_forward(rows, S, T, R), F, places=6)


if __name__ == "__main__":
    unittest.main()
