"""
levels.py - Black-Scholes › Levels: "Level → CE / PE" (user, 11 Dec 2026, decision 81).

The method behind the friend's calls (docs/history.md, 11 Dec note): pick a NIFTY level (a chart level such as the
previous day's low or a swing high), price the CE and the PE of a strike near it *as if NIFTY were exactly at that
level*, with rate 0, India VIX (or a typed IV) and calendar days to expiry. Those two prices are the call:

    "650 ce buy @187, Sl 185, opponent should not close above 137"  =  25650 CE / PE at NIFTY 25,700, IV 14.56 %

The CE price is the entry for a long CE when NIFTY gets back above the level, the PE price is the opponent (it
closes above its price when NIFTY closes below the level), and the other way round for a long PE. Check: strike +
CE − PE = the level (put-call parity with rate 0). SL = a 5-minute close below entry − LEVEL_SL_PTS (default 2).

Pure math, no Upstox calls; the page is level_pages.py, the levels are saved in settings.json ("levels").
"""
import bs_calc as bs
import market_utils

TICK = 0.05
MAX_LEVELS = 12


def tick(price):
    """Rounded to the exchange tick (0.05)."""
    return round(round(price / TICK) * TICK, 2)


def parse_levels(text):
    """'25,938.7 / 25780 25700' -> ([25938.7, 25780.0, 25700.0], []): numbers split on spaces, '/', ';' or
    newlines (a comma inside a number is a thousands separator). Returns (levels, bad words)."""
    out, bad = [], []
    for word in str(text or "").replace("/", " ").replace(";", " ").replace("\n", " ").split():
        w = word.replace(",", "").strip()
        try:
            v = round(float(w), 2)
        except ValueError:
            bad.append(word)
            continue
        if 1000 <= v <= 200000:
            out.append(v)
        else:
            bad.append(word)
    return out, bad


def add_levels(saved, new):
    """The saved list with the new levels added (no duplicates, highest first, at most MAX_LEVELS)."""
    lv = {round(float(x), 2) for x in (saved or [])}
    lv.update(round(float(x), 2) for x in new)
    return sorted(lv, reverse=True)[:MAX_LEVELS]


def strikes_near(level, step, each_side=2):
    """The strikes from the level - each_side x step to + each_side x step, around the strike nearest the level."""
    mid = market_utils.nearest_strike(level, step)
    return [mid + i * step for i in range(-each_side, each_side + 1)]


def leg_prices(level, K, T, r, sigma):
    """(CE, PE) of strike K with NIFTY at `level` (Black-Scholes on the spot), rounded to the tick; (None, None)
    without a time or a volatility."""
    if not level or not K or not T or T <= 0 or not sigma or sigma <= 0:
        return None, None
    return tick(bs.price(level, K, T, r, sigma, bs.CE)), tick(bs.price(level, K, T, r, sigma, bs.PE))


def rows(level, T, r, sigma, step, each_side=2, chain=None, sl_pts=2.0):
    """One row per strike near the level: CE / PE at the level, the SL of each leg (entry − sl_pts), the parity check
    (strike + CE − PE, = the level when r = 0) and the live CE / PE LTPs from the option chain (None if missing)."""
    out = []
    mid = market_utils.nearest_strike(level, step)
    for K in strikes_near(level, step, each_side):
        ce, pe = leg_prices(level, K, T, r, sigma)
        legs = (chain or {}).get(K) or {}
        ltp = {o: (legs.get(o) or {}).get("ltp") for o in (bs.CE, bs.PE)}
        out.append({"strike": K, "mid": K == mid, "ce": ce, "pe": pe,
                    "ce_sl": tick(ce - sl_pts) if ce is not None and ce - sl_pts > 0 else None,
                    "pe_sl": tick(pe - sl_pts) if pe is not None and pe - sl_pts > 0 else None,
                    "check": round(K + ce - pe, 2) if ce is not None else None,
                    "ce_ltp": ltp[bs.CE], "pe_ltp": ltp[bs.PE]})
    return out


def side_text(level, spot):
    """Where NIFTY is now against the level: ('above', +pts) / ('below', -pts) / ('at', 0)."""
    if not spot:
        return "", None
    d = round(spot - level, 2)
    return ("above" if d > 0.5 else "below" if d < -0.5 else "at"), d
