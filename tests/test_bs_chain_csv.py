"""Black-Scholes option chain CSV download (bs_pages.chain_data / chain_csv)."""
import csv
import io
import os
import sys
import unittest
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import bs_calc as bs  # noqa: E402
import bs_pages  # noqa: E402
import config  # noqa: E402
import market_utils  # noqa: E402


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


class ChainCsvTest(unittest.TestCase):
    def setUp(self):
        self.saved = (config.BS_MODEL, config.BS_TIME)
        config.BS_MODEL, config.BS_TIME = "bs", "cal"

    def tearDown(self):
        config.BS_MODEL, config.BS_TIME = self.saved

    def test_model_time_forward_columns(self):
        st = FakeInputs()
        rows = list(csv.DictReader(io.StringIO(bs_pages.chain_csv(st, 1).decode("utf-8"))))
        self.assertEqual(rows[0]["Model"], "Black-Scholes (spot)")
        self.assertEqual(rows[0]["Time"], "Calendar")
        self.assertAlmostEqual(float(rows[0]["Forward"]), 25610.0, delta=0.1)   # parity: K + CE - PE = 25610
        config.BS_MODEL, config.BS_TIME = "b76", "trade"
        rows2 = list(csv.DictReader(io.StringIO(bs_pages.chain_csv(st, 1).decode("utf-8"))))
        self.assertEqual((rows2[0]["Model"], rows2[0]["Time"]), ("Black-76 (forward)", "Trading"))
        self.assertNotEqual(rows[1]["CE fair"], rows2[1]["CE fair"])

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

    def test_numbers_and_context(self):
        st = FakeInputs()
        when = datetime(2026, 11, 30, 10, 5, tzinfo=market_utils.IST)
        rows = list(csv.DictReader(io.StringIO(bs_pages.chain_csv(st, 2, when).decode("utf-8"))))
        self.assertEqual([r["Strike"] for r in rows], ["25500", "25550", "25600", "25650", "25700"])
        self.assertEqual([r["ATM"] for r in rows], ["", "", "Y", "", ""])
        atm = rows[2]
        self.assertEqual(atm["Saved at"], "2026-11-30 10:05:00")
        self.assertEqual(atm["Expiry"], "2026-12-01")
        self.assertEqual(atm["NIFTY spot"], "25610.0")
        self.assertEqual(atm["India VIX %"], "16.55")
        self.assertEqual(atm["Vol source"], "India VIX")
        self.assertEqual(atm["CE LTP"], "150.0")
        self.assertEqual(atm["CE IV Upstox %"], "12.5")
        self.assertEqual(atm["PE IV Upstox %"], "")          # missing -> empty cell, not "--"
        self.assertEqual(atm["CE vol used %"], "16.55")
        for k in ("CE fair", "CE IV (BS) %", "CE delta", "CE ITM %", "PE fair", "PE delta"):
            float(atm[k])                                     # plain numbers, no "%" / ","
        self.assertNotIn("%", atm["CE ITM %"])

    def test_empty_without_snapshot(self):
        st = FakeInputs()
        st.snap = None
        self.assertEqual(bs_pages.chain_data(st, 2), [])

    def test_target_and_decay(self):
        st = FakeInputs()
        lot = bs_pages.lot_size()
        rows = {d["Strike"]: d for d in bs_pages.chain_data(st, 1)}
        atm = rows[25600]
        self.assertIsNone(atm["CE at target Rs/lot"])        # no target typed
        self.assertLess(atm["CE decay Rs/lot/day"], 0)       # theta per lot, a loss
        rows = {d["Strike"]: d for d in bs_pages.chain_data(st, 1, 25700)}
        atm = rows[25600]
        self.assertGreater(atm["CE at target Rs/lot"], 0)    # NIFTY up: CE gains, PE loses
        self.assertLess(atm["PE at target Rs/lot"], 0)
        # priced from its own LTP: at the current spot the P/L is 0
        same = {d["Strike"]: d for d in bs_pages.chain_data(st, 1, st.spot())}[25600]
        self.assertAlmostEqual(same["CE at target Rs/lot"], 0, delta=1)
        # equals the beginner view's formula (own IV, move at once)
        Sm, T, r = st.S_model(), st.T(), st.r()
        iv = bs.implied_vol(150.0, Sm, 25600, T, r, bs.CE)
        exp = (bs.target_row(st.spot(), 25700, 25600, T, 0.0, r, iv, bs.CE, Sm - st.spot())["price"] - 150.0) * lot
        self.assertAlmostEqual(atm["CE at target Rs/lot"], exp, delta=1)
        csv_rows = list(csv.DictReader(io.StringIO(bs_pages.chain_csv(st, 1, target=25700).decode("utf-8"))))
        self.assertEqual(csv_rows[0]["Target NIFTY"], "25700.0")
        float(csv_rows[1]["CE at target Rs/lot"])
        float(csv_rows[1]["PE decay Rs/lot/day"])

    def test_near_bep(self):
        """1 Dec: NIFTY ~25,610 here; which CE / PE would trade near their BEP if NIFTY reached the target."""
        st = FakeInputs()
        S, T, r = st.spot(), st.T(), st.r()
        iv = bs.implied_vol(140.0, S, 25600, T, r, bs.PE)
        bep_pe = bs.price(25510.0, 25600, T, r, iv, bs.PE)    # the 25600PE would be at its BEP at NIFTY 25,510
        lvl = bs.level_for_price(S, bep_pe, 25600, T, r, iv, bs.PE)
        self.assertAlmostEqual(lvl, 25510.0, delta=0.5)
        self.assertIsNone(bs.level_for_price(S, 5000.0, 25600, T, r, iv, bs.PE))   # out of reach
        beps = {25550: 400.0, 25600: bep_pe, 25650: 1.0}
        rows = {d["Strike"]: d for d in bs_pages.chain_data(st, 1, 25515, beps, 10, 10)}
        pe = rows[25600]
        self.assertEqual(pe["BEP"], round(bep_pe, 2))
        self.assertAlmostEqual(pe["PE NIFTY at BEP"], 25510, delta=1)
        self.assertEqual(pe["PE near BEP"], "Y")                # 5 NIFTY pts from the target
        self.assertLess(abs(pe["PE at target - BEP"]), 10)
        self.assertEqual(rows[25650]["PE near BEP"], "")         # far from its BEP
        rows = {d["Strike"]: d for d in bs_pages.chain_data(st, 1, 25700, beps, 1, 1)}
        self.assertEqual(rows[25600]["PE near BEP"], "")         # NIFTY 25,700: far away
        self.assertEqual(bs_pages.chain_data(st, 1, None, beps)[1]["PE near BEP"], "")   # no target: nothing marked
        csv_rows = list(csv.DictReader(io.StringIO(bs_pages.chain_csv(st, 1, target=25515, beps=beps).decode("utf-8"))))
        self.assertEqual(csv_rows[1]["PE near BEP"], "Y")
        float(csv_rows[1]["BEP"])

    def test_file_name(self):
        when = datetime(2026, 11, 30, 10, 5, tzinfo=market_utils.IST)
        self.assertEqual(bs_pages.chain_csv_name("2026-12-01", when),
                         "bs_option_chain_2026-12-01_2026-11-30_1005.csv")


if __name__ == "__main__":
    unittest.main()
