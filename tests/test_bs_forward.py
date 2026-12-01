"""Black-Scholes Strike calculator: the forward implied by the option chain (Inputs.forward)."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import bs_calc as bs  # noqa: E402
import bs_pages  # noqa: E402
import config  # noqa: E402


class FakeInputs(bs_pages.Inputs):
    def __init__(self):
        super().__init__()
        self.expiry = "2026-12-01"
        self.snap = {"spot": 25610.0, "vix": 0.1655, "rows": {
            k: {"CE": {"ltp": 150.0 - (k - 25600) * 0.5, "iv": 0.125},
                "PE": {"ltp": 140.0 + (k - 25600) * 0.5, "iv": None}}
            for k in range(25300, 25950, 50)}}

    def T_cal(self):
        return 2 / 365

    def T_trade(self):
        return 1.5 / bs.TRADING_DAYS


class ForwardTest(unittest.TestCase):
    def setUp(self):
        self.saved = (config.BS_MODEL, config.BS_TIME)
        config.BS_MODEL, config.BS_TIME = "bs", "cal"

    def tearDown(self):
        config.BS_MODEL, config.BS_TIME = self.saved

    def test_forward_follows_spot_override(self):
        st = FakeInputs()
        f_live, src = st.forward()
        self.assertEqual(src, "option chain")
        st.spot_override = 25710.0
        self.assertAlmostEqual(st.forward()[0], f_live + 100.0, 6)
        config.BS_MODEL = "b76"
        self.assertAlmostEqual(st.S_model(), bs.spot_equiv(f_live + 100.0, st.T(), st.r()), 6)
        st.snap["rows"] = {}
        self.assertEqual(st.forward()[1], "spot + interest")


if __name__ == "__main__":
    unittest.main()
