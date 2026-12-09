"""
common_price.py - the "common price" of a strike (user, 9 Dec 2026): the price at which its CE and PE trade equal.

Put-call parity: CE - PE = (forward - strike) x e^(-rT), so CE = PE exactly when NIFTY's forward is at the strike.
At that moment both are worth (Black-76 with F = K, the same as Black-Scholes with the spot at K x e^(-rT)):

    common price = K x e^(-rT) x (2 N(sigma sqrt(T) / 2) - 1)   ~ 0.4 x K x sigma x sqrt(T)

It needs only the strike, the volatility and the time to expiry, so it is known before NIFTY gets there (this is
how a common price such as "26000 CE / PE 192" can be called in advance). Each strike uses its own implied
volatility, from the LTP of its out-of-the-money leg (the cleaner price; the other leg if that one can't be
solved). Before 09:15 the option LTPs are the last session's closes, so the page passes India VIX for every
strike instead (decision 68). Pure math, no Upstox calls; the page is in common_pages.py.
"""
from math import exp

import bs_calc as bs

TICK = 0.05


def meeting_price(K, T, r, sigma):
    """Price of the strike's CE (= its PE) when the forward is at K, with T years left at volatility sigma."""
    if not K or not T or T <= 0 or not sigma or sigma <= 0:
        return None
    return bs.price(K * exp(-r * T), K, T, r, sigma, bs.CE)


def nifty_needed(K, T, r, basis=0.0):
    """NIFTY spot at which the strike's CE = PE: the model spot K x e^(-rT), less the Black-76 gap
    (basis = model spot - NIFTY spot; 0 for Black-Scholes)."""
    return K * exp(-r * T) - basis


def otm_leg(K, S_model, T, r):
    """The out-of-the-money leg: CE when the strike is at / above the forward, else PE."""
    return bs.CE if K >= S_model * exp(r * T) else bs.PE


def strike_iv(K, ltps, S_model, T, r):
    """(iv, leg) from the OTM leg's LTP, else the other leg's; (None, None) when neither can be solved."""
    first = otm_leg(K, S_model, T, r)
    for o in (first, bs.PE if first == bs.CE else bs.CE):
        ltp = (ltps or {}).get(o)
        if not ltp or ltp <= 0:
            continue
        iv = bs.implied_vol(ltp, S_model, K, T, r, o)
        if iv:
            return iv, o
    return None, None


def tick(price):
    """Rounded to the exchange tick (0.05)."""
    return round(round(price / TICK) * TICK, 2)


VIX = "VIX"                                # iv_leg when one volatility (India VIX) is used for every strike


def table(chain_rows, S, S_model, T, r, atm, step, n=5, sigma=None):
    """Rows for ATM +/- n: strike, CE / PE LTP, simple average, own IV (+ the leg it came from), common price,
    NIFTY needed for CE = PE and its distance from NIFTY now (+ = NIFTY must rise). With `sigma` (pre-open: India
    VIX) every strike uses that volatility instead of its own IV (iv_leg "VIX")."""
    out = []
    basis = S_model - S
    for i in range(-n, n + 1):
        K = atm + i * step
        legs = (chain_rows or {}).get(K) or {}
        ltps = {o: (legs.get(o) or {}).get("ltp") for o in (bs.CE, bs.PE)}
        ce, pe = ltps["CE"], ltps["PE"]
        iv, leg = (sigma, VIX) if sigma else strike_iv(K, ltps, S_model, T, r)
        need = nifty_needed(K, T, r, basis)
        out.append({"strike": K, "atm": K == atm, "ce": ce, "pe": pe,
                    "avg": (ce + pe) / 2 if ce is not None and pe is not None else None,
                    "iv": iv, "iv_leg": leg, "common": meeting_price(K, T, r, iv) if iv else None,
                    "needed": need, "dist": need - S})
    return out


def freeze(rows, when, expiry, nifty):
    """A snapshot of the table, kept to compare with later prices."""
    return {"time": when.strftime("%H:%M:%S"), "date": when.strftime("%Y-%m-%d"), "expiry": expiry,
            "nifty": nifty, "rows": {r["strike"]: {k: r[k] for k in ("common", "ce", "pe", "needed", "iv")}
                                     for r in rows}}


def frozen_for(snap, today, expiry):
    """The frozen snapshot if it is from today and the same expiry, else None."""
    if snap and snap.get("date") == today and snap.get("expiry") == expiry and snap.get("rows"):
        return snap
    return None
