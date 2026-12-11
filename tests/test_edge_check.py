"""tools/edge_check.py (decision 80): trades read from the orders files, charges, days, report and CSVs.
Sample orders files are written in the app's own format (engine.ORDER_FILE_COLUMNS, positions.new_state)."""
import contextlib
import csv
import io
import json
import os
import random
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import positions  # noqa: E402
from engine import ORDER_FILE_COLUMNS  # noqa: E402
from tools import edge_check as ec  # noqa: E402

try:
    import qtmath  # noqa: F401
    HAVE_QTMATH = True
except ImportError:
    HAVE_QTMATH = False

LOT = 65


def state(mode, fill, qty, exit_=None, parts=None, kind="pair", product="I", carried=None):
    st = positions.new_state(mode, "BEP-x", "NSE_FO|1", qty, {}, fill, kind)
    st.update(fill=fill, fill_qty=qty, fill_time="09:20:05", exit=exit_, exit_time="10:01:00" if exit_ else "",
              exit_reason="Target" if exit_ else "")
    if product == "D":
        st["product"] = "D"
    if parts:
        st["parts"] = [{"price": p, "qty": q, "time": "09:40:00"} for p, q in parts]
        st["out_qty"] = sum(q for _, q in parts)
    if carried:
        st["carried"] = carried
    return st


def row(i, st, status="SENT", kind="Manual — pair", index="NIFTY", strike=26000, opt="CE"):
    r = {k: "" for k in ORDER_FILE_COLUMNS}
    r.update(id=i, time="09:20:00", index=index, opt=opt, strike=strike, kind=kind, status=status,
             bk=json.dumps(st) if st else "")
    return r


def write_day(folder, date, rows):
    with open(os.path.join(folder, f"orders_{date}.csv"), "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=ORDER_FILE_COLUMNS)
        w.writeheader()
        w.writerows(rows)


class TestCharges(unittest.TestCase):
    def test_worked_round_trip(self):
        # BUY 65 @ 100 (turnover 6500): 20 + 2.27695 exchange + 0.0065 SEBI, GST 18 % on those, stamp 0.195
        self.assertAlmostEqual(ec.order_charges("NIFTY", 6500, "B"), 22.28345 * 1.18 + 0.195, places=6)
        # SELL 65 @ 120 (7800): 20 + 2.73234 + 0.0078, GST, STT 0.15 % = 11.70
        self.assertAlmostEqual(ec.order_charges("NIFTY", 7800, "S"), 22.74014 * 1.18 + 11.70, places=6)

    def test_sensex_uses_bse_rate(self):
        self.assertLess(ec.order_charges("SENSEX", 10000, "B"), ec.order_charges("NIFTY", 10000, "B"))

    def test_brokerage_cap_when_set(self):
        old = ec.BROKERAGE_PCT_CAP
        try:
            ec.BROKERAGE_PCT_CAP = 0.001                  # Rs 20 or 0.1 %, whichever is lower
            small = ec.order_charges("NIFTY", 5000, "B")     # 0.1 % of 5000 = Rs 5 brokerage
            big = ec.order_charges("NIFTY", 50000, "B")      # 0.1 % = Rs 50 -> capped at Rs 20
        finally:
            ec.BROKERAGE_PCT_CAP = old
        self.assertAlmostEqual(ec.order_charges("NIFTY", 5000, "B") - small, 15 * 1.18, places=6)
        self.assertAlmostEqual(ec.order_charges("NIFTY", 50000, "B"), big, places=6)


class TestLoad(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        d = self.tmp.name
        write_day(d, "2026-12-09", [
            row(0, state("live", 100.0, LOT, 120.0)),                                         # +1300 gross
            row(1, state("live", 150.0, 2 * LOT, 140.0, parts=[(170.0, LOT)]),                # part +1300, rest -650
                kind="Manual — ⭐ support — limit"),
            row(2, state("live", 80.0, LOT, None, product="D", kind="manual"), kind="Manual entry — DELIVERY"),
            row(3, state("dry", 100.0, LOT, 90.0)),                                           # Dry run
            row(4, None, status="FAILED"),
            row(5, state("sandbox", 100.0, LOT, 101.0)),
        ])
        write_day(d, "2026-12-10", [
            row(0, state("live", 80.0, LOT, 95.0, product="D", kind="manual", carried="2026-12-09#2"),
                kind="Manual entry — DELIVERY"),                                              # the carried one closes
            row(1, state("live", 200.0, LOT, 180.0)),                                         # -1300
        ])
        write_day(d, "2026-12-11", [row(0, None, status="FAILED")])                           # a Live day, no trade
        open(os.path.join(d, "notes.csv"), "w").close()                                       # not an orders file

    def tearDown(self):
        self.tmp.cleanup()

    def test_live_trades_carried_counted_once(self):
        trades, days, open_count = ec.load([self.tmp.name], "live")
        self.assertEqual(len(trades), 4)
        self.assertEqual(open_count, 1)                   # the Delivery row still open in the 9 Dec file
        self.assertEqual(days, ["2026-12-09", "2026-12-10", "2026-12-11"])
        carried = [t for t in trades if t["carried"]]
        self.assertEqual(len(carried), 1)
        self.assertEqual((carried[0]["date"], carried[0]["gross"], carried[0]["product"]),
                         ("2026-12-10", 975.0, "DELIVERY"))

    def test_partial_exit_pnl_and_charges(self):
        trades, _, _ = ec.load([self.tmp.name], "live")
        t = next(t for t in trades if t["type"] == "Manual — ⭐ support")
        self.assertEqual(t["gross"], 1300.0 - 650.0)
        self.assertEqual(t["avg_exit"], 155.0)
        expect = (ec.order_charges("NIFTY", 150 * 2 * LOT, "B") + ec.order_charges("NIFTY", 170 * LOT, "S")
                  + ec.order_charges("NIFTY", 140 * LOT, "S"))   # 3 orders = 3 x Rs 20 brokerage
        self.assertAlmostEqual(t["charges"], round(expect, 2), places=2)
        self.assertAlmostEqual(t["net"], round(t["gross"] - t["charges"], 2), places=2)

    def test_modes_and_dates(self):
        self.assertEqual([t["gross"] for t in ec.load([self.tmp.name], "dry")[0]], [-650.0])
        self.assertEqual(len(ec.load([self.tmp.name], "sandbox")[0]), 1)
        self.assertEqual(len(ec.load([self.tmp.name], "all")[0]), 6)
        trades, days, _ = ec.load([self.tmp.name], "live", date_from="2026-12-10")
        self.assertEqual((len(trades), days), (2, ["2026-12-10", "2026-12-11"]))

    def test_daily_rows_include_quiet_days(self):
        trades, days, _ = ec.load([self.tmp.name], "live")
        rows = ec.daily(trades, days)
        self.assertEqual([(r["date"], r["trades"]) for r in rows],
                         [("2026-12-09", 2), ("2026-12-10", 2), ("2026-12-11", 0)])
        self.assertEqual(rows[1]["gross"], 975.0 - 1300.0)
        self.assertEqual(rows[2]["net"], 0.0)


class TestHelpers(unittest.TestCase):
    def test_kind_group(self):
        self.assertEqual(ec.kind_group("Manual entry — limit — DELIVERY"), "Manual entry")
        self.assertEqual(ec.kind_group("Manual — pair — stop-limit"), "Manual — pair")
        self.assertEqual(ec.kind_group(""), "Other")

    def test_drawdown(self):
        self.assertEqual(ec.drawdown_rs([100, -50, -80, 200, -30]), 130.0)
        self.assertEqual(ec.drawdown_rs([-40, -10]), 50.0)

    def test_trade_stats(self):
        s = ec.trade_stats([300, -100, 300, -100])
        self.assertEqual((s["win_rate"], s["avg_win"], s["avg_loss"], s["payoff"]), (0.5, 300, 100, 3))
        self.assertAlmostEqual(s["mean"], 100)


def many_days(folder, n_days=30, per_day=3, seed=7, edge=0.0):
    rng = random.Random(seed)
    for d in range(n_days):
        rows = []
        for i in range(per_day):
            fill = 100.0
            ex = round(fill + rng.gauss(edge, 12), 2)
            kind = "Manual — pair" if i % 2 == 0 else "Manual — ⭐ support"
            rows.append(row(i, state("live", fill, LOT, max(ex, 1.0)), kind=kind))
        write_day(folder, f"2026-{10 + d // 28:02d}-{d % 28 + 1:02d}", rows)


@unittest.skipIf(not HAVE_QTMATH, "qtmath not installed (pip install -r requirements-dev.txt)")
class TestReport(unittest.TestCase):
    def test_few_trades_say_so(self):
        with tempfile.TemporaryDirectory() as d:
            write_day(d, "2026-12-09", [row(0, state("live", 100.0, LOT, 120.0))])
            text = ec.report(*ec.load([d], "live"))
        self.assertIn("TOO FEW TRADES", text)

    def test_noise_is_not_an_edge(self):
        with tempfile.TemporaryDirectory() as d:
            many_days(d, edge=0.0)
            trades, days, oc = ec.load([d], "live")
            text = ec.report(trades, days, oc, capital=200000)
        self.assertEqual(len(trades), 90)
        self.assertIn("NO EVIDENCE OF EDGE", text)
        self.assertIn("By order type", text)
        self.assertIn("Return / vol", text)              # the daily part ran with --capital

    def test_strong_edge_is_found(self):
        with tempfile.TemporaryDirectory() as d:
            many_days(d, edge=10.0)                    # +10 points a trade on a 12-point spread
            trades, days, oc = ec.load([d], "live")
            text = ec.report(trades, days, oc, capital=200000, n_trials=1)
        self.assertIn("Verdict           EDGE LOOKS REAL", text.split("-- Per day")[0])

    def test_cli_writes_csvs(self):
        with tempfile.TemporaryDirectory() as d, tempfile.TemporaryDirectory() as out:
            many_days(d, n_days=12, per_day=2)
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                self.assertEqual(ec.main([d, "--capital", "100000", "--out", out]), 0)
            with open(os.path.join(out, "edge_daily.csv"), newline="") as f:
                daily = list(csv.DictReader(f))
            with open(os.path.join(out, "edge_trades.csv"), newline="") as f:
                trades = list(csv.DictReader(f))
        self.assertEqual((len(daily), len(trades)), (12, 24))
        self.assertEqual(list(daily[0])[-1], "ret")      # last column: qtmath-check reads the last numeric one
        self.assertAlmostEqual(float(daily[0]["ret"]), float(daily[0]["net"]) / 100000, places=6)
        self.assertIn("Edge check: Live trades", buf.getvalue())

    def test_cli_no_files(self):
        with tempfile.TemporaryDirectory() as d:
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(ec.main([d]), 1)


if __name__ == "__main__":
    unittest.main()
