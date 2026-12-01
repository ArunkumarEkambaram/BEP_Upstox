"""
near_bep.py - BEP Support > Near BEP (user, 1 Dec 2026): no inputs; from the live NIFTY LTP, the ATM +- 2 strikes'
CE and PE are compared with their BEPs and four options are shown:
  CE closest ABOVE its BEP, CE closest BELOW its BEP, PE closest ABOVE, PE closest BELOW
(smallest |LTP - BEP| on each side), with the last closed 5-min candle and the one forming, so a signal can be
checked against the candle before placing. Pure helpers; the engine fills the data (Engine.refresh_near_bep).
"""
from datetime import datetime, timedelta

import config

NEAR_PTS = 10            # |LTP - BEP| within this -> highlighted
CANDLE_MIN = 5
SLOTS = (("CE", "above"), ("CE", "below"), ("PE", "above"), ("PE", "below"))


def each_side():
    """Strikes on each side of ATM from config.NEAR_BEP_STRIKES (5 / 7 / 9 / 11 -> 2 .. 5)."""
    n = config.NEAR_BEP_STRIKES if config.NEAR_BEP_STRIKES in config.NEAR_BEP_CHOICES else 5
    return (n - 1) // 2


def atm_strikes(nifty, step, n=None):
    """[ATM - n*step ... ATM + n*step], ATM = the strike nearest NIFTY (n = each_side() by default)."""
    n = each_side() if n is None else n
    atm = int(round(float(nifty) / step) * step)
    return atm, [atm + i * step for i in range(-n, n + 1)]


def pick(legs):
    """legs: [{"strike", "opt", "ltp", "bep"}] -> {(opt, side): leg + "diff"} for the four slots (missing = None).
    above = LTP >= BEP (smallest LTP - BEP), below = LTP < BEP (smallest BEP - LTP)."""
    out = {s: None for s in SLOTS}
    for g in legs:
        if g.get("ltp") is None or g.get("bep") is None:
            continue
        d = round(float(g["ltp"]) - float(g["bep"]), 2)
        slot = (g["opt"], "above" if d >= 0 else "below")
        cur = out[slot]
        if cur is None or abs(d) < abs(cur["diff"]) or (abs(d) == abs(cur["diff"]) and g["strike"] < cur["strike"]):
            out[slot] = {**g, "diff": d}
    return out


def candle_parts(candles, now, minutes=CANDLE_MIN):
    """Upstox intraday candles [[ts, o, h, l, c, ...]] -> (last closed, forming), each
    {"start": datetime, "end": datetime, "o", "h", "l", "c"} or None. `now` and the timestamps in IST."""
    last = forming = None
    for c in candles or []:
        try:
            start = datetime.fromisoformat(str(c[0])[:19])
        except ValueError:
            continue
        if now.tzinfo is not None:
            start = start.replace(tzinfo=now.tzinfo)
        end = start + timedelta(minutes=minutes)
        d = {"start": start, "end": end, "o": float(c[1]), "h": float(c[2]), "l": float(c[3]), "c": float(c[4])}
        if end <= now:
            if last is None or start > last["start"]:
                last = d
        elif start <= now:
            forming = d
    return last, forming


def with_ltp(forming, ltp):
    """The forming candle with the live LTP folded in (the REST candle can be up to NEAR_CANDLE_TTL s old, so
    a fast move can put the LTP outside its high / low)."""
    if not forming or ltp is None:
        return forming
    return {**forming, "h": max(forming["h"], ltp), "l": min(forming["l"], ltp), "c": ltp}


def boundary(now, minutes=CANDLE_MIN):
    """The latest 5-min boundary at or before now (candles start at 09:15, so on the 5-minute grid)."""
    return now.replace(second=0, microsecond=0) - timedelta(minutes=now.minute % minutes)
