"""
bs_market.py - market data for the Black-Scholes pages, read through the app's Upstox client (read-only: no orders,
no static IP needed). One snapshot = one option-chain call (all strikes of an expiry, with Upstox's own IV / Greeks)
+ one LTP call for NIFTY and India VIX. Called only while a Black-Scholes page is open.
"""
import time

import config

VIX_KEY = "NSE_INDEX|India VIX"
EXPIRY_CACHE_SECONDS = 600
_expiry_cache = {"t": 0.0, "list": None}
HV_DAYS = (10, 20, 30)
_hv_cache = {"day": None, "data": None}


def _num(v):
    try:
        f = float(v)
        return f if f == f else None                      # NaN -> None
    except (TypeError, ValueError):
        return None


def expiries(client, force=False):
    """(['YYYY-MM-DD', ...] ascending, None) or (None, error). Cached for 10 min."""
    now = time.time()
    if not force and _expiry_cache["list"] and now - _expiry_cache["t"] < EXPIRY_CACHE_SECONDS:
        return _expiry_cache["list"], None
    lst, err = client.fetch_option_expiries(config.NIFTY_OPTION_UNDERLYING_KEY)
    if lst:
        _expiry_cache.update(t=now, list=lst)
    return lst, err


def _side(d):
    """One leg of an option-chain row -> {ltp, iv (decimal), delta, gamma, theta, vega, pop (decimal), oi}."""
    d = d or {}
    md, g = d.get("market_data") or {}, d.get("option_greeks") or {}
    iv, pop = _num(g.get("iv")), _num(g.get("pop"))
    return {"ltp": _num(md.get("ltp")), "oi": _num(md.get("oi")),
            "iv": iv / 100.0 if iv else None,            # Upstox gives IV in percent
            "delta": _num(g.get("delta")), "gamma": _num(g.get("gamma")),
            "theta": _num(g.get("theta")), "vega": _num(g.get("vega")),
            "pop": pop / 100.0 if pop is not None else None}


def parse_chain(chain):
    """Upstox option-chain rows -> (spot or None, {strike: {"CE": side, "PE": side}})."""
    spot, rows = None, {}
    for row in chain or []:
        k = _num(row.get("strike_price"))
        if k is None:
            continue
        spot = spot or _num(row.get("underlying_spot_price"))
        rows[int(k)] = {"CE": _side(row.get("call_options")), "PE": _side(row.get("put_options"))}
    return spot, rows


def snapshot(client, expiry):
    """{"spot", "vix" (decimal), "rows", "time", "errors": [...]} for one expiry. Spot = NIFTY LTP, else the
    option chain's underlying price."""
    errors = []
    chain, err = client.fetch_option_chain(config.NIFTY_OPTION_UNDERLYING_KEY, expiry)
    if err:
        errors.append(f"option chain: {err}")
    chain_spot, rows = parse_chain(chain)
    ltps, err = client.fetch_ltp([config.NIFTY_INDEX_KEY, VIX_KEY])
    if err:
        errors.append(f"NIFTY / India VIX: {err}")
    ltps = ltps or {}

    def pick(key, word):                                   # Upstox may answer with '|' or ':' in the key
        for k, v in ltps.items():
            if k == key or word in k.upper().replace(" ", ""):
                return _num(v)
        return None
    spot = pick(config.NIFTY_INDEX_KEY, "NIFTY50") or chain_spot
    vix = pick(VIX_KEY, "INDIAVIX")
    return {"spot": spot, "vix": vix / 100.0 if vix else None, "rows": rows,
            "time": time.time(), "errors": errors}


def hist_vols(client, today: str, force=False):
    """{"hv": {10: sigma, 20: ..., 30: ...}, "last": 'YYYY-MM-DD' of the last close used, "err": None} from NIFTY's
    completed daily closes (one Upstox call; cached for the day: the closes only change after the close)."""
    if not force and _hv_cache["day"] == today and _hv_cache["data"]:
        return _hv_cache["data"]
    import bs_calc
    rows, err = client.fetch_daily_closes(config.NIFTY_INDEX_KEY)
    if err or not rows:
        return {"hv": {}, "last": None, "err": err or "no daily candles"}
    closes = [_num(c) for _, c in rows]
    data = {"hv": {n: bs_calc.hist_vol(closes, n) for n in HV_DAYS}, "last": rows[-1][0], "err": None}
    _hv_cache.update(day=today, data=data)
    return data
