"""
trade_tracker.py - Entry / Exit / LTP / Captured Points / P&L for the orders table.

Every SENT / DRY RUN order is a broker position ("bk", see positions.py): Entry / Exit / quantity come from the
position (the broker's fills, or the paper broker in Dry run). Only its CANDLE SL / Target rules are checked here
(custom_hit -> the engine asks the position to exit); LTP / POINT rules and the trail are the position's.
FAILED / BLOCKED rows never entered a trade; all these columns stay "--".
"""
import json
from datetime import datetime

import config
import exit_rules
import positions
import market_utils


TRACKED = ("SENT", "DRY RUN")


def _f(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _instrument_key(client, row, expiry_by_index):
    """Instrument key of the row's option. Stored on the row once found."""
    if row.get("ik"):
        return row["ik"]
    idx = row.get("index")
    expiry = row.get("expiry") or expiry_by_index.get(idx)
    if not idx or idx not in config.INDEXES or not expiry:
        return None
    mapping, _ = market_utils.option_instrument_keys(client, expiry, config.INDEXES[idx]["underlying_key"])
    try:
        ik = (mapping or {}).get(int(float(row["strike"])), {}).get(row["opt"])
    except (KeyError, TypeError, ValueError):
        ik = None
    if ik:
        row["ik"] = ik
    return ik


def ref_candles(client, row, rules, expiry_by_index) -> dict:
    """1-minute candles of the OTHER strikes the order's SL rules watch (decision 95): {(strike, opt): candles}.
    A strike with no instrument / no data is left out (the rule then simply cannot fire)."""
    out = {}
    for rule in rules or []:
        ref = exit_rules.ref_of(rule)
        if not ref or ref in out:
            continue
        tmp = {"index": row.get("index"), "strike": ref[0], "opt": ref[1], "expiry": row.get("expiry")}
        ik = _instrument_key(client, tmp, expiry_by_index)
        if ik:
            cs, _err = client.fetch_intraday_candles(ik, 1)
            if cs:
                out[ref] = cs
    return out


def _bk(r):
    """The row's broker position state (BEP Upstox PR 3), or None."""
    v = r.get("_bk")
    if v:
        return v
    try:
        v = json.loads(r.get("bk") or "null")
    except (TypeError, ValueError):
        return None
    return v if isinstance(v, dict) else None


def _opt_key(r):
    try:
        return r.get("index"), int(float(r.get("strike"))), r.get("opt")
    except (TypeError, ValueError):
        return None


def compute(client, rows, expiry_by_index, now=None, known=None, live_ids=None):
    """
    Works out the live columns for every tracked row. Returns ({row_id: fields}, error_or_None).
    `known` = {(index, strike, opt): LTP} the engine already fetched (2 s batch); only the rest is fetched here.
    `live_ids` = ids of the orders that still need a live LTP (placed and open, or an entry still waiting;
    user, 1 Dec: no LTP for closed / failed orders, to save Upstox requests); None = every tracked row.
    Runs on a worker thread: it only reads `rows` (plus caching "ik") and returns the new values.
    """
    tracked = [r for r in rows if r.get("status") in TRACKED]
    if not tracked:
        return {}, None

    iks = {}
    for r in tracked:
        ik = _instrument_key(client, r, expiry_by_index)
        if ik:
            iks[r["id"]] = ik

    known = known or {}
    def live(r):
        return live_ids is None or r["id"] in live_ids
    missing = sorted({iks[r["id"]] for r in tracked
                      if r["id"] in iks and live(r) and known.get(_opt_key(r)) is None})
    ltp_map, err = client.fetch_ltp(missing) if missing else ({}, None)
    ltp_map = ltp_map or {}

    out = {}
    for r in tracked:
        ik = iks.get(r["id"])
        if not live(r):                               # closed: no LTP (nothing fetched, the column is cleared)
            ltp, fields = None, {"ltp_live": ""}
        else:
            ltp = known.get(_opt_key(r))
            if ltp is None and ik:
                ltp = ltp_map.get(ik)
            if ltp is None and ik:                    # key may come back as NSE_FO:xxx instead of NSE_FO|xxx
                ltp = ltp_map.get(ik.replace("|", ":"))
            fields = {"ltp_live": round(ltp, 2) if ltp is not None else r.get("ltp_live", "")}

        b = _bk(r)
        if not b:                                     # no position (should not happen): keep what the row has
            fields.update(_points(_f(r.get("entry")), _f(r.get("exit")), ltp, _f(r.get("filled_qty"))))
            out[r["id"]] = fields
            continue
        entry, exit_ = _f(b.get("fill")), _f(positions.avg_exit(b))   # avg over partial exits + the final one
        qty_units = _f(b.get("fill_qty")) or _f(b.get("units"))
        rules = [x for x in custom_rules(r) if x.get("type") == "CANDLE"]   # LTP / POINT: the position does it
        if rules and exit_ is None and entry is not None and not r.get("c_done") and ik \
                and not b.get("exit_req"):
            candles, _cerr = client.fetch_intraday_candles(ik, 1)
            hit = exit_rules.evaluate(entry, (b.get("fill_time") or r.get("time", ""))[:8], candles or [],
                                      rules, now or datetime.now(market_utils.IST), eod=False,
                                      ref_candles=ref_candles(client, r, rules, expiry_by_index))
            if hit:
                fields["custom_hit"] = hit
        fields["filled_qty"] = int(b["fill_qty"]) if b.get("fill_qty") else ""
        fields.update(_points(entry, exit_, ltp, qty_units))
        if b.get("parts") and b.get("exit") is not None and entry is not None:   # exact, not via the avg price
            fields["pnl"] = round(positions.parts_pnl(b) + (float(b["exit"]) - entry) * positions.held(b), 2)
        out[r["id"]] = fields
    return out, err


def _params(row) -> dict:
    """Target / SL / trail settings that were sent with this order (its saved JSON); current settings as fallback.
    Display only (Order Details / cards: "as sent")."""
    try:
        p = json.loads(row.get("payload") or "{}")
    except ValueError:
        p = {}
    cfg = config.AUTO_ORDER.get(row.get("index"), {})
    return {
        "tgt_type": p.get("tgt_type", cfg.get("tgt_type", "POINT")), "tgt": _f(p.get("tgt_value", cfg.get("tgt"))),
        "sl_type": p.get("sl_type", cfg.get("sl_type", "POINT")), "sl": _f(p.get("sl_value", cfg.get("sl"))),
        "trail": bool(p.get("is_trail_set", cfg.get("trail", False))),
        "trigger": _f(p.get("trail_trigger", cfg.get("trail_trigger"))),
        "gap": _f(p.get("trail_gap", cfg.get("trail_gap"))), "step": _f(p.get("trail_point", cfg.get("trail_point"))) or 1,
        "is_sl": bool(p.get("is_sl", True)), "is_tgt": bool(p.get("is_tgt", True)),
    }



def custom_rules(row) -> list:
    """Per-order SL / Target set in the app (Order Management before placing, Order Details after)."""
    return [r for r in (exit_rules.parse(row.get("c_sl")), exit_rules.parse(row.get("c_tgt")))
            if r and not exit_rules.is_none(r)]







def _points(entry, exit_, ltp, qty_units):
    if entry is None:
        return {"entry": "--", "exit": "--", "points": "--", "pnl": "--"}
    pts = round(exit_ - entry, 2) if exit_ is not None else None      # Captured Points only once exited
    pnl = round(pts * qty_units, 2) if pts is not None and qty_units else None
    return {"entry": round(entry, 2), "exit": round(exit_, 2) if exit_ is not None else "--",
            "points": pts if pts is not None else "--", "pnl": pnl if pnl is not None else "--"}
