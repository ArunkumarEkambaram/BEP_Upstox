"""
common_near.py - "Near common price" (user, 9 Dec 2026, decision 73): at every 5-minute candle close (09:20 ...
15:30) the engine works out the common prices of ATM +/- 5 (common_price.py, the same math as Black-Scholes ›
Common price) and lists every CE / PE leg whose 5-minute close is within +/- COMMON_NEAR_PTS of its strike's common
price. The frozen value (Common price page › Freeze, today, same expiry) is used when there is one. Pure functions
here; the engine runs the check (Engine.common_near_tick), common_float.py shows the floating panel.
"""
from datetime import datetime, timedelta
from math import exp

import bs_calc as bs
import common_price as cp
import config
import market_utils

FIRST = "09:20"                 # the first 5-minute close of the day
LAST = "15:30"                  # the last one
LATE_SEC = 120                  # a slot not checked within this many seconds (app busy / restarted) is skipped


def slot_of(now, every=300):
    """The 5-minute close `now` belongs to (09:25:03 -> 09:25), when it is a check slot of a trading day within
    LATE_SEC of it; else None."""
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
    done = (now - midnight).total_seconds()
    slot = midnight + timedelta(seconds=int(done // every) * every)
    hm = slot.strftime("%H:%M")
    if not market_utils.is_trading_day(now) or not (FIRST <= hm <= LAST) or (now - slot).total_seconds() > LATE_SEC:
        return None
    return slot


def _trading_day(d):
    return market_utils.is_trading_day(datetime.combine(d, bs.EXPIRY_TIME))


def build_rows(snap, expiry, now, n=5):
    """common_price.table rows for ATM +/- n from a bs_market.snapshot, with the Black-Scholes settings (Model, Time,
    rate; before 09:15 India VIX for every strike), as on the Common price page. [] without a spot / expiry."""
    S = (snap or {}).get("spot")
    if not S or not expiry:
        return []
    try:
        Tc = bs.years_to_expiry(now, expiry)
        T = bs.trading_years(now, expiry, _trading_day) if config.BS_TIME == "trade" else Tc
    except ValueError:
        return []
    if not T or T <= 0:
        return []
    r = config.BS_RISK_FREE_PCT / 100.0
    chain = snap.get("rows") or {}
    Sm = S
    if config.BS_MODEL == "b76":
        F = bs.implied_forward(chain, S, Tc, r, config.BS_FORWARD_STRIKES) or S * exp(r * Tc)
        Sm = bs.spot_equiv(F, T, r)
    vix = snap.get("vix")
    sigma = vix if market_utils.is_pre_open(now) and vix else None
    return cp.table(chain, S, Sm, T, r, market_utils.nearest_strike(S), config.STRIKE_INTERVAL, n, sigma=sigma)


def near_legs(rows, frozen=None, closes=None, pts=None):
    """Legs whose close is within +/- pts of their strike's common price (frozen value first), closest first:
    [{"strike", "opt", "close", "src" ("close" from the feed / "LTP"), "common", "diff", "frozen"}]."""
    pts = config.COMMON_NEAR_PTS if pts is None else pts
    out = []
    for r in rows or []:
        K = r["strike"]
        f = ((frozen or {}).get("rows") or {}).get(K)
        common = (f or {}).get("common") or r.get("common")
        if not common:
            continue
        for o in ("CE", "PE"):
            c, src = (closes or {}).get((K, o)), "close"
            if c is None:
                c, src = r.get(o.lower()), "LTP"
            if c is None:
                continue
            d = float(c) - float(common)
            if abs(d) <= pts:
                out.append({"strike": K, "opt": o, "close": float(c), "src": src, "common": float(common),
                            "diff": d, "frozen": bool(f and f.get("common"))})
    out.sort(key=lambda x: abs(x["diff"]))
    return out


def ends_match(rows, frozen=None):
    """The two end strikes of the table (ATM - n and ATM + n): their common prices and whether the whole-number
    parts are the same (112.71 and 112.95 match, 112.71 and 114.96 don't). Friend's check (user, 28 Dec 2026);
    display only. {"lo", "hi", "lo_price", "hi_price", "match"} or None without both prices."""
    rows = sorted((rows or []), key=lambda r: r["strike"])
    if len(rows) < 2:
        return None
    vals = []
    for r in (rows[0], rows[-1]):
        f = ((frozen or {}).get("rows") or {}).get(r["strike"])
        c = (f or {}).get("common") or r.get("common")
        if not c:
            return None
        vals.append((r["strike"], float(c)))
    (lo, a), (hi, b) = vals
    return {"lo": lo, "hi": hi, "lo_price": a, "hi_price": b, "match": int(a) == int(b)}


def atm_row(rows, frozen=None):
    """The ATM strike of the table with its CE / PE LTP and its common price (frozen value first, as for the legs):
    {"strike", "ce", "pe", "common"} or None without an ATM row / common price (decision 93)."""
    for r in rows or []:
        if r.get("atm"):
            f = ((frozen or {}).get("rows") or {}).get(r["strike"])
            c = (f or {}).get("common") or r.get("common")
            if not c:
                return None
            return {"strike": r["strike"], "ce": r.get("ce"), "pe": r.get("pe"), "common": float(c)}
    return None


def short(leg):
    """'26000CE 189.50 vs 192.00 (-2.50)'."""
    return f"{leg['strike']}{leg['opt']} {leg['close']:.2f} vs {leg['common']:.2f} ({leg['diff']:+.2f})"
