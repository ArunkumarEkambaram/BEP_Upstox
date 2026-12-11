"""
tools/edge_check.py - does my trading have a real edge? (decision 80)

Reads the app's daily orders files (orders_YYYY-MM-DD.csv), takes every CLOSED trade of one order mode (Live by
default), works out its P&L gross and net of estimated charges, and runs the qtmath statistics on it:
per trade (win rate, average win / loss, expectancy, t-stat, Probabilistic / Deflated Sharpe, trades still needed)
and per day (needs --capital: Sharpe, drawdown, VaR, Kelly). Overall and by order type.

    python tools/edge_check.py                              # orders files in the current folder, Live trades
    python tools/edge_check.py ~/BEP_Upstox --capital 200000
    python tools/edge_check.py . --mode dry --trials 8 --from 2026-11-24

Needs qtmath for the statistics (pip install -r requirements-dev.txt). Nothing is sent anywhere and the orders
files are only read. Writes edge_trades.csv (one row per trade) and edge_daily.csv (one row per day; with
--capital its last column "ret" = net / capital, so `qtmath-check edge_daily.csv` reads it) to --out (default: the
current folder).

A statistical check, never proof: it cannot see a change in the market, fills you could not repeat, or ideas you
tried and dropped (count them in --trials).
"""
from __future__ import annotations

import argparse
import csv
import glob
import json
import math
import os
import re
import sys
from collections import OrderedDict

# --------------------------------------------------------------------------------------------- charges (edit me)
# Estimates for one NIFTY / SENSEX option order on Upstox, as fractions of the premium turnover (price x units).
# Check them once against a real contract note and correct here. Sources looked at on 11 Dec 2026: Budget 2026
# raised STT on option sales 0.10 % -> 0.15 % of premium from 1 Apr 2026; Upstox's pages list the NSE options
# transaction charge as 0.03503 % (one page says 0.0495 %) and brokerage as Rs 20 per executed order (one
# calculator says "Rs 20 or 0.1 %, whichever is lower": set BROKERAGE_PCT_CAP = 0.001 if your contract notes show it).
BROKERAGE_PER_ORDER = 20.0         # Rs per executed order (entry BUY, each partial SELL, the final SELL)
BROKERAGE_PCT_CAP = None           # e.g. 0.001 = brokerage is the lower of Rs 20 and 0.1 % of that order's turnover
STT_SELL = 0.0015                  # on the sell-side premium
EXCHANGE = {"NIFTY": 0.0003503, "SENSEX": 0.000325}   # exchange transaction charge, both sides (NSE / BSE)
EXCHANGE_DEFAULT = 0.0003503
SEBI = 10 / 1e7                    # Rs 10 per crore, both sides
STAMP_BUY = 0.00003                # 0.003 % on the buy side
GST = 0.18                         # on brokerage + exchange + SEBI

TRACKED = ("SENT", "DRY RUN")
MODES = ("live", "sandbox", "dry")
MODE_NAMES = {"live": "Live", "sandbox": "Sandbox", "dry": "Dry run", "all": "all modes"}
MIN_TRADES = 10                    # fewer closed trades: no statistics for that group
FILE_RE = re.compile(r"orders_(\d{4}-\d{2}-\d{2})\.csv$")
SUFFIXES = (" — DELIVERY", " — stop-limit", " — limit")


def order_charges(index: str, turnover: float, side: str) -> float:
    """Estimated charges of one executed order (Rs). side "B" (buy) or "S" (sell)."""
    brokerage = BROKERAGE_PER_ORDER
    if BROKERAGE_PCT_CAP is not None:
        brokerage = min(brokerage, BROKERAGE_PCT_CAP * turnover)
    exch = EXCHANGE.get(index, EXCHANGE_DEFAULT) * turnover
    sebi = SEBI * turnover
    tax = STT_SELL * turnover if side == "S" else STAMP_BUY * turnover
    return brokerage + exch + sebi + GST * (brokerage + exch + sebi) + tax


def kind_group(kind: str) -> str:
    """The Order Details Type without the entry / product suffix ("Manual entry — limit" -> "Manual entry")."""
    k = (kind or "").strip() or "Other"
    changed = True
    while changed:
        changed = False
        for s in SUFFIXES:
            if k.endswith(s):
                k, changed = k[: -len(s)].strip(), True
    return k


def _bk(row):
    try:
        st = json.loads(row.get("bk") or "null")
    except (TypeError, ValueError):
        return None
    return st if isinstance(st, dict) else None


def row_mode(row, st) -> str:
    if st and st.get("mode"):
        return st["mode"]
    return "dry" if row.get("status") == "DRY RUN" else "live"


def find_files(paths) -> list:
    """[(date, path)] of the orders files in the given files / folders, oldest first."""
    out = {}
    for p in paths or ["."]:
        p = os.path.expanduser(p)
        cands = glob.glob(os.path.join(p, "orders_*.csv")) if os.path.isdir(p) else [p]
        for c in cands:
            m = FILE_RE.search(os.path.basename(c))
            if m:
                out[os.path.abspath(c)] = m.group(1)
    return sorted(((d, f) for f, d in out.items()))


def load(paths, mode="live", date_from=None, date_to=None):
    """Closed trades and the trading days of `mode` ("all" = every mode).

    Returns (trades, days, open_count). A trade is counted once, in the file of the day it closed: a Delivery
    position carried to the next day (decision 77) stays open in the earlier file, so it is not counted twice.
    days = the dates whose file has at least one order of that mode (any status): a day the app traded nothing
    in that mode is not a zero-return day here."""
    trades, days, open_count = [], [], 0
    for date, path in find_files(paths):
        if (date_from and date < date_from) or (date_to and date > date_to):
            continue
        with open(path, newline="", encoding="utf-8") as f:
            rows = list(csv.DictReader(f))
        active = False
        for r in rows:
            st = _bk(r)
            m = row_mode(r, st)
            if mode != "all" and m != mode:
                continue
            active = True
            if r.get("status") not in TRACKED or not st or st.get("fill") is None or not st.get("fill_qty"):
                continue
            if st.get("exit") is None:
                open_count += 1
                continue
            t = trade_from(r, st, date, m)
            if t:
                trades.append(t)
        if active:
            days.append(date)
    return trades, days, open_count


def trade_from(row, st, date, mode) -> dict | None:
    fill, qty = float(st["fill"]), int(st["fill_qty"])
    parts = [(float(p["price"]), int(p["qty"])) for p in st.get("parts") or []]
    held = max(0, qty - int(st.get("out_qty") or sum(q for _, q in parts)))
    sells = parts + ([(float(st["exit"]), held)] if held else [])
    if not sells:
        return None
    index = row.get("index") or ""
    gross = sum((px - fill) * q for px, q in sells)
    buy_turn = fill * qty
    charges = order_charges(index, buy_turn, "B") + sum(order_charges(index, px * q, "S") for px, q in sells if q)
    return {
        "date": date, "time": (st.get("fill_time") or row.get("time") or "")[:8],
        "exit_time": (st.get("exit_time") or row.get("exit_time") or "")[:8],
        "index": index, "option": f"{row.get('strike', '')}{row.get('opt', '')}", "type": kind_group(row.get("kind")),
        "mode": mode, "product": "DELIVERY" if st.get("product") == "D" else "INTRADAY",
        "carried": bool(st.get("carried")), "units": qty, "entry": round(fill, 2),
        "avg_exit": round(sum(px * q for px, q in sells) / qty, 2) if qty else None,
        "points": round(gross / qty, 2), "premium": round(buy_turn, 2), "gross": round(gross, 2),
        "charges": round(charges, 2), "net": round(gross - charges, 2), "exit_reason": st.get("exit_reason") or "",
    }


def daily(trades, days) -> list:
    """[{date, trades, gross, charges, net}] for every active day (0 on a day without a closed trade)."""
    by = OrderedDict((d, {"date": d, "trades": 0, "gross": 0.0, "charges": 0.0, "net": 0.0}) for d in days)
    for t in trades:
        d = by.setdefault(t["date"], {"date": t["date"], "trades": 0, "gross": 0.0, "charges": 0.0, "net": 0.0})
        d["trades"] += 1
        for k in ("gross", "charges", "net"):
            d[k] += t[k]
    out = [by[k] for k in sorted(by)]
    for d in out:
        for k in ("gross", "charges", "net"):
            d[k] = round(d[k], 2)
    return out


def drawdown_rs(pnls) -> float:
    """Largest fall (Rs) of the running total of P&L from its high (the start counts as 0)."""
    peak = cum = 0.0
    worst = 0.0
    for p in pnls:
        cum += p
        peak = max(peak, cum)
        worst = max(worst, peak - cum)
    return round(worst, 2)


def trade_stats(nets) -> dict:
    """Plain per-trade figures (no qtmath needed)."""
    n = len(nets)
    wins = [x for x in nets if x > 0]
    losses = [x for x in nets if x <= 0]
    mean = sum(nets) / n if n else 0.0
    sd = math.sqrt(sum((x - mean) ** 2 for x in nets) / (n - 1)) if n > 1 else 0.0
    t = mean / (sd / math.sqrt(n)) if n > 1 and sd > 0 else 0.0
    avg_win = sum(wins) / len(wins) if wins else 0.0
    avg_loss = -sum(losses) / len(losses) if losses else 0.0
    return {"n": n, "total": round(sum(nets), 2), "mean": mean, "sd": sd, "t": t,
            "win_rate": len(wins) / n if n else 0.0, "avg_win": avg_win, "avg_loss": avg_loss,
            "payoff": avg_win / avg_loss if avg_loss > 0 else None, "drawdown": drawdown_rs(nets)}


# --------------------------------------------------------------------------------------------- statistics (qtmath)
def _qtmath():
    try:
        import qtmath
        from qtmath.check import check_strategy
    except ImportError:
        sys.exit("qtmath is needed for the statistics: pip install -r requirements-dev.txt")
    return qtmath, check_strategy


def per_trade_check(trades, n_trials, capital=None) -> dict | None:
    """qtmath's strategy check on one return per trade: net P&L / capital, else / the premium paid.
    The "periods" are trades, so the track record it asks for is a number of trades."""
    if len(trades) < MIN_TRADES:
        return None
    _, check = _qtmath()
    rets = [t["net"] / capital if capital else t["net"] / t["premium"] for t in trades]
    if min(rets) <= -1:
        rets = [max(r, -0.999) for r in rets]          # a total loss of the premium: kept just above -100 %
    span = max(1, len({t["date"] for t in trades}))
    ppy = len(trades) / span * 252                     # trades a year at the pace so far
    try:
        return check(rets, periods_per_year=ppy, n_trials=max(1, n_trials))
    except ValueError:                                 # e.g. every trade the same P&L
        return None


def per_day_check(days_rows, capital, n_trials) -> dict | None:
    if not capital or len(days_rows) < MIN_TRADES:
        return None
    _, check = _qtmath()
    try:
        return check([d["net"] / capital for d in days_rows], periods_per_year=252, n_trials=max(1, n_trials))
    except ValueError:
        return None


def kelly(stats) -> float | None:
    if not stats["payoff"]:
        return None
    qm, _ = _qtmath()
    return float(qm.kelly_bet_fraction(stats["win_rate"], stats["payoff"]))


# --------------------------------------------------------------------------------------------- report
def _rs(x) -> str:
    return f"Rs {x:,.0f}" if abs(x) >= 100 else f"Rs {x:,.2f}"


def _pct(x) -> str:
    return "n/a" if x is None else f"{x:.0%}"


def verdict_text(res) -> str:
    return res["verdict"].upper() if res else "TOO FEW TRADES"


def group_lines(name, trades, n_trials, capital) -> list:
    nets = [t["net"] for t in trades]
    s = trade_stats(nets)
    gross = sum(t["gross"] for t in trades)
    lines = [f"-- {name}: {s['n']} trades --",
             f"  P&L               gross {_rs(gross)}, charges {_rs(gross - s['total'])}, net {_rs(s['total'])}",
             f"  Win rate          {_pct(s['win_rate'])}   avg win {_rs(s['avg_win'])}, avg loss {_rs(s['avg_loss'])}"
             + (f", win/loss size {s['payoff']:.2f}" if s["payoff"] else ""),
             f"  Per trade (net)   {_rs(s['mean'])} on average, t = {s['t']:.2f}"
             + ("  (2 or more = unlikely to be luck)" if s["n"] >= MIN_TRADES else ""),
             f"  Worst run         {_rs(s['drawdown'])} down from the best point"]
    res = per_trade_check(trades, n_trials, capital)
    if res is None:
        lines.append(f"  Verdict           TOO FEW TRADES (need {MIN_TRADES}+ for any statistics)")
        return lines
    lines.append(f"  Verdict           {verdict_text(res)}")
    lines.append(f"  Chance it is real {_pct(res['psr'])} (Probabilistic Sharpe)"
                 + (f", {_pct(res['dsr'])} after {res['n_trials']} ideas tried (Deflated)" if res["dsr"] is not None
                    else ""))
    need = res["min_track_record"]
    days = len({t["date"] for t in trades})
    if need is None:
        lines.append("  Trades needed     no number of trades is enough at this average (it is not above zero/luck)")
    elif need <= s["n"]:
        lines.append(f"  Trades needed     {need:.0f}: you have enough at this average")
    else:
        per_day = s["n"] / max(1, days)
        lines.append(f"  Trades needed     about {need:.0f} at this average: {need - s['n']:.0f} more, "
                     f"~{(need - s['n']) / per_day:.0f} trading days at {per_day:.1f} trades a day")
    k = kelly(s)
    if k is not None:
        lines.append("  Kelly             " + ("no bet: the averages do not justify one" if k <= 0 else
                     f"{k:.0%} of capital at risk per trade in theory; use half or less ({k / 2:.0%}), "
                     "and only once the verdict says real"))
    return lines


def report(trades, days, open_count, mode="live", capital=None, n_trials=None) -> str:
    groups = OrderedDict()
    for t in sorted(trades, key=lambda t: (t["date"], t["time"])):
        groups.setdefault(t["type"], []).append(t)
    if n_trials is None:
        n_trials = max(1, len(groups))
    head = [f"== Edge check: {MODE_NAMES.get(mode, mode)} trades ==",
            f"Days {days[0]} to {days[-1]} ({len(days)} with {MODE_NAMES.get(mode, mode)} orders)" if days else
            "No orders of this mode found.",
            f"Closed trades {len(trades)}" + (f", still open (not counted) {open_count}" if open_count else ""),
            f"Ideas counted {n_trials} (--trials; the order types traded unless you set it)",
            f"Charges       estimated: Rs {BROKERAGE_PER_ORDER:g}/order, STT {STT_SELL:.2%} on sells, exchange, SEBI, "
            "GST, stamp (edit the table in tools/edge_check.py)"]
    if not trades:
        return "\n".join(head + ["", "Nothing to check yet."])
    out = head + [""]
    ordered = sorted(trades, key=lambda t: (t["date"], t["time"]))
    out += group_lines("All trades", ordered, n_trials, capital)
    rows = daily(trades, days)
    out.append("")
    out.append(f"-- Per day: {len(rows)} days --")
    nets = [d["net"] for d in rows]
    up = sum(1 for x in nets if x > 0)
    out.append(f"  Net P&L           {_rs(sum(nets))}; {up} up days, {len(nets) - up} flat / down; best "
               f"{_rs(max(nets))}, worst {_rs(min(nets))}")
    out.append(f"  Worst run         {_rs(drawdown_rs(nets))} down from the best point")
    res = per_day_check(rows, capital, n_trials)
    if not capital:
        out.append("  Daily statistics  add --capital (your trading capital in Rs) for Sharpe, drawdown %, VaR")
    elif res is None:
        out.append(f"  Daily statistics  need {MIN_TRADES}+ days")
    else:
        out.append(f"  Verdict           {verdict_text(res)}")
        out.append(f"  Return / vol      {res['ann_return']:.1%} / {res['ann_vol']:.1%} a year on Rs {capital:,.0f}; "
                   f"Sharpe {res['sharpe']:.2f}")
        out.append(f"  Max drawdown      {res['max_drawdown']:.1%} of capital; 1 day in 20 loses more than "
                   f"{res['var_historical']:.1%}")
        out.append("  Why:")
        out += [f"    - {r}" for r in res["reasons"]]
    if len(groups) > 1:
        out.append("")
        out.append("By order type (each judged against the same number of ideas):")
        for name, ts in sorted(groups.items(), key=lambda kv: -len(kv[1])):
            out.append("")
            out += group_lines(name, ts, n_trials, capital)
    out += ["", "A statistical check, not proof: it cannot see a change in the market, fills you could not repeat,",
            "or ideas tried and dropped (count those in --trials)."]
    return "\n".join(out)


TRADE_COLUMNS = ["date", "time", "exit_time", "index", "option", "type", "mode", "product", "carried", "units",
                 "entry", "avg_exit", "points", "premium", "gross", "charges", "net", "exit_reason"]


def write_csvs(out_dir, trades, days, capital=None):
    os.makedirs(out_dir, exist_ok=True)
    tp = os.path.join(out_dir, "edge_trades.csv")
    with open(tp, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=TRADE_COLUMNS)
        w.writeheader()
        for t in sorted(trades, key=lambda t: (t["date"], t["time"])):
            w.writerow({k: t[k] for k in TRADE_COLUMNS})
    dp = os.path.join(out_dir, "edge_daily.csv")
    with open(dp, "w", newline="", encoding="utf-8") as f:
        cols = ["date", "trades", "gross", "charges", "net"] + (["ret"] if capital else [])   # ret last:
        # qtmath-check reads the last numeric column
        w = csv.DictWriter(f, fieldnames=cols)
        w.writeheader()
        for d in daily(trades, days):
            row = dict(d)
            if capital:
                row["ret"] = round(d["net"] / capital, 8)
            w.writerow(row)
    return tp, dp


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="edge_check", description="Does my trading have a real edge? "
                                 "Reads the orders_YYYY-MM-DD.csv files (read only).")
    ap.add_argument("paths", nargs="*", default=["."], help="orders files or folders (default: current folder)")
    ap.add_argument("--mode", choices=MODES + ("all",), default="live", help="order mode to check (default live)")
    ap.add_argument("--capital", type=float, help="trading capital in Rs, for daily returns, drawdown %%, VaR")
    ap.add_argument("--trials", type=int, help="strategy ideas / versions tried (default: order types traded)")
    ap.add_argument("--from", dest="date_from", help="first day, YYYY-MM-DD")
    ap.add_argument("--to", dest="date_to", help="last day, YYYY-MM-DD")
    ap.add_argument("--out", default=".", help="folder for edge_trades.csv and edge_daily.csv (default: here)")
    a = ap.parse_args(argv)
    if a.capital is not None and a.capital <= 0:
        ap.error("--capital must be above 0")
    trades, days, open_count = load(a.paths, a.mode, a.date_from, a.date_to)
    if not find_files(a.paths):
        print("No orders_YYYY-MM-DD.csv files found in: " + ", ".join(a.paths))
        return 1
    print(report(trades, days, open_count, a.mode, a.capital, a.trials))
    if trades:
        tp, dp = write_csvs(a.out, trades, days, a.capital)
        print(f"\nWrote {tp} and {dp}" + (f"  (next: qtmath-check {dp} --trials N)" if a.capital else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
