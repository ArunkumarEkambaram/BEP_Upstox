"""
pnl_report.py - P&L report between two dates (decision 84). No UI here.

Reads the app's own orders files (orders_YYYY-MM-DD.csv) through tools/edge_check.py (the same closed-trade P&L and
estimated charges as the edge check, decision 80), for one order mode (Live by default, or "all"), From date to To
date, both included. Read only: nothing is sent anywhere.
"""
from __future__ import annotations

import io
import csv

from tools import edge_check as ec

MODES = {"live": "Live", "sandbox": "Sandbox", "dry": "Dry run", "all": "All modes"}

TRADE_COLUMNS = [("date", "Date"), ("time", "Entry time"), ("exit_time", "Exit time"), ("index", "Index"),
                 ("option", "Option"), ("type", "Type"), ("mode", "Mode"), ("product", "Product"),
                 ("units", "Units"), ("entry", "Entry"), ("avg_exit", "Avg exit"), ("points", "Points"),
                 ("gross", "Gross ₹"), ("charges", "Charges ₹ (est.)"), ("net", "Net ₹ (est.)"),
                 ("exit_reason", "Exit reason")]
DAY_COLUMNS = [("date", "Date"), ("trades", "Trades"), ("gross", "Gross ₹"), ("charges", "Charges ₹ (est.)"),
               ("net", "Net ₹ (est.)")]


def build(folder: str, date_from: str, date_to: str, mode: str = "live") -> dict:
    """{trades, days, open, summary} for the closed trades of `mode` between the two dates (YYYY-MM-DD)."""
    if date_from and date_to and date_from > date_to:
        date_from, date_to = date_to, date_from
    mode = mode if mode in MODES else "live"
    trades, days, open_count = ec.load([folder], mode, date_from or None, date_to or None)
    trades = sorted(trades, key=lambda t: (t["date"], t["time"]))
    rows = ec.daily(trades, days)
    nets = [t["net"] for t in trades]
    wins = sum(1 for x in nets if x > 0)
    traded = [d for d in rows if d["trades"]]
    summary = {
        "from": date_from, "to": date_to, "mode": mode, "trades": len(trades), "open": open_count,
        "gross": round(sum(t["gross"] for t in trades), 2), "charges": round(sum(t["charges"] for t in trades), 2),
        "net": round(sum(nets), 2), "wins": wins, "win_rate": wins / len(nets) if nets else 0.0,
        "days": len(traded),
        "best_day": max(traded, key=lambda d: d["net"]) if traded else None,
        "worst_day": min(traded, key=lambda d: d["net"]) if traded else None,
    }
    return {"trades": trades, "days": rows, "open": open_count, "summary": summary}


def to_csv(rows: list, columns: list) -> bytes:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow([label for _, label in columns])
    for r in rows:
        w.writerow([r.get(k, "") for k, _ in columns])
    return buf.getvalue().encode("utf-8")
