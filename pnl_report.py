"""
pnl_report.py - P&L report between two dates (decision 84). No UI here.

Reads the app's own orders files (orders_YYYY-MM-DD.csv) through tools/edge_check.py (the same closed-trade P&L and
estimated charges as the edge check, decision 80), for one order mode (Live by default, or "all"), From date to To
date, both included. Read only: nothing is sent anywhere.
"""
from __future__ import annotations

import io
import csv
from datetime import datetime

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


def build_upstox(client, date_from: str, date_to: str) -> dict:
    """Same shape as build(), but from Upstox's own Trade P&L report, F&O only (decision 85). Upstox gives gross
    amounts per trade and total charges for a range, so charges are fetched per traded day and shown per day;
    per-trade charges / net are left blank. Raises RuntimeError with Upstox's message on an error."""
    if date_from and date_to and date_from > date_to:
        date_from, date_to = date_to, date_from
    rows, err = client.fetch_trade_pnl(date_from, date_to, "FO")
    if err:
        raise RuntimeError(err)
    trades = []
    for r in rows:
        buy, sell = _iso(r.get("buy_date")), _iso(r.get("sell_date"))
        day = max(buy, sell)
        if not day or not (date_from <= day <= date_to):
            continue
        qty = _f(r.get("quantity"))
        trades.append({"date": day, "time": "", "exit_time": "", "index": "", "option": r.get("scrip_name") or "",
                       "type": r.get("trade_type") or "", "mode": "Live", "product": "", "units": qty,
                       "entry": _f(r.get("buy_average")), "avg_exit": _f(r.get("sell_average")),
                       "points": round(_f(r.get("sell_average")) - _f(r.get("buy_average")), 2),
                       "gross": round(_f(r.get("sell_amount")) - _f(r.get("buy_amount")), 2),
                       "charges": "", "net": "", "exit_reason": ""})
    trades.sort(key=lambda t: (t["date"], t["option"]))
    by = {}
    for t in trades:
        d = by.setdefault(t["date"], {"date": t["date"], "trades": 0, "gross": 0.0, "charges": 0.0, "net": 0.0})
        d["trades"] += 1
        d["gross"] += t["gross"]
    notes = []
    for d in by.values():
        c, cerr = client.fetch_trade_charges(d["date"], d["date"], "FO")
        if cerr:
            notes.append(f"Charges for {d['date']}: {cerr}")
            c = 0.0
        d["gross"] = round(d["gross"], 2)
        d["charges"] = round(c, 2)
        d["net"] = round(d["gross"] - d["charges"], 2)
    days = [by[k] for k in sorted(by)]
    wins = sum(1 for t in trades if t["gross"] > 0)
    summary = {
        "from": date_from, "to": date_to, "mode": "live", "source": "upstox", "trades": len(trades), "open": 0,
        "gross": round(sum(d["gross"] for d in days), 2), "charges": round(sum(d["charges"] for d in days), 2),
        "net": round(sum(d["net"] for d in days), 2), "wins": wins,
        "win_rate": wins / len(trades) if trades else 0.0, "days": len(days),
        "best_day": max(days, key=lambda d: d["net"]) if days else None,
        "worst_day": min(days, key=lambda d: d["net"]) if days else None,
    }
    return {"trades": trades, "days": days, "open": 0, "summary": summary, "notes": notes}


def _f(v) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return 0.0


def _iso(dmy) -> str:
    """'14-09-2021' -> '2021-09-14' ('' when missing or not a date)."""
    try:
        return datetime.strptime(str(dmy), "%d-%m-%Y").strftime("%Y-%m-%d")
    except ValueError:
        return ""


def to_csv(rows: list, columns: list) -> bytes:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow([label for _, label in columns])
    for r in rows:
        w.writerow([r.get(k, "") for k, _ in columns])
    return buf.getvalue().encode("utf-8")
