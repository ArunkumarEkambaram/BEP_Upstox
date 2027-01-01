"""
meeting.py - CE / PE meeting point (user, 30 Dec 2026): the price at which the CE and PE of one strike become equal,
measured from the real 1-minute closes (Common price is the Black-Scholes forecast of it; this is what happened).

On every 1-minute close, Gap = CE - PE. When the gap changes sign, the two prices have met:
    meeting price = CE0 + (CE1 - CE0) x Gap0 / (Gap0 - Gap1)      (0 = minute before, 1 = minute after)
A gap of exactly zero is a meeting at that price. A missing minute (one leg has no candle) is skipped: the nearest
minutes that both legs have are used. After a meeting, CE above the meeting price = NIFTY moving up, PE above = down.
Several crossings close together = sideways. Pure helpers; the engine fetches the candles (Engine.refresh_meeting).
Display only: no alerts, no orders.
"""
from datetime import datetime, timedelta

SIDEWAYS_N = 3            # defaults: this many crossings ...
SIDEWAYS_MIN = 15         # ... within this many minutes = "sideways?"


def _sign(g):
    return (g > 0) - (g < 0)


def closes(candles, now=None):
    """{"HH:MM": close} of the CLOSED 1-minute candles (the forming one is left out). Candle = [ts, o, h, l, c, ...]."""
    out = {}
    for c in candles or []:
        try:
            ts = str(c[0])
            start = datetime.fromisoformat(ts[:19])
            if now is not None and start + timedelta(minutes=1) > now.replace(tzinfo=None):
                continue
            out[ts[11:16]] = float(c[4])
        except (TypeError, ValueError, IndexError):
            continue
    return out


def meeting_price(ce0, ce1, gap0, gap1):
    """CE0 + (CE1 - CE0) x Gap0 / (Gap0 - Gap1); None when the gaps do not change sign."""
    if gap0 == gap1 or _sign(gap0) == _sign(gap1) and gap0 != 0:
        return None
    return round(ce0 + (ce1 - ce0) * gap0 / (gap0 - gap1), 2)


def crossings(ce, pe):
    """ce, pe: {"HH:MM": close}. Meetings in time order: {"time", "price", "from", "to", "exact"} where from / to is
    the leg that was above before / after ("CE" or "PE"; to = None at an exact zero that has not moved on yet)."""
    out = []
    last_sign = 0           # sign of the last non-zero gap
    last = None             # (minute, ce, gap) of the previous common minute
    zero_open = False       # an exact-zero meeting was recorded and the gap has not left zero yet
    for m in sorted(set(ce) & set(pe)):
        g = round(ce[m] - pe[m], 4)
        s = _sign(g)
        if s == 0:
            if not zero_open:
                out.append({"time": m, "price": round(ce[m], 2), "from": _name(last_sign), "to": None, "exact": True})
            zero_open = True
        else:
            if zero_open:
                out[-1]["to"] = _name(s)                      # the zero met: the side it went on to
                if last_sign and s == last_sign:
                    out[-1]["to"] = _name(s)                  # touched and went back: still one meeting
            elif last_sign and s != last_sign and last:
                p = meeting_price(last[1], ce[m], last[2], g)
                if p is not None:
                    out.append({"time": m, "price": p, "from": _name(last_sign), "to": _name(s), "exact": False})
            last_sign = s
            zero_open = False
        last = (m, ce[m], g)
    return out


def _name(s):
    return "CE" if s > 0 else "PE" if s < 0 else None


def sideways(times, n=SIDEWAYS_N, minutes=SIDEWAYS_MIN):
    """True when n crossings fall within `minutes` of each other (times = "HH:MM" strings)."""
    mins = sorted(int(t[:2]) * 60 + int(t[3:5]) for t in times)
    n = max(2, int(n))
    return any(mins[i + n - 1] - mins[i] <= minutes for i in range(len(mins) - n + 1))


def trend(meet_price, ce_ltp, pe_ltp):
    """"up" when the CE is above the meeting price (and the PE is not), "down" for the PE; with both or neither
    above, the bigger of the two decides; None when it cannot be told."""
    if meet_price is None or ce_ltp is None or pe_ltp is None:
        return None
    c, p = ce_ltp > meet_price, pe_ltp > meet_price
    if c and not p:
        return "up"
    if p and not c:
        return "down"
    if ce_ltp == pe_ltp:
        return None
    return "up" if ce_ltp > pe_ltp else "down"


def follow_atm(atm, price, step, buffer):
    """The ATM strike for a NIFTY price (decision 115): the strike nearest it; an ATM already set moves only once the price
    is `buffer` points past the midpoint."""
    near = int(round(float(price) / step) * step)
    if atm is not None and abs(float(price) - atm) <= step / 2 + buffer:
        return atm
    return near


def atms_today(candles, step, buffer):
    """{ATM strike: "HH:MM" it was first the ATM} of the day so far, in the order they came, from NIFTY's 1-minute candles
    (decision 119: after a restart the strikes tracked earlier today are known again). Time = the candle's close."""
    out, atm = {}, None
    for c in sorted(candles or [], key=lambda x: str(x[0])):
        for price in ([c[1]] if atm is None else []) + [c[4]]:
            atm = follow_atm(atm, price, step, buffer)
            if atm not in out:
                t = datetime.fromisoformat(str(c[0])[:19]) + timedelta(minutes=1 if out else 0)
                out[atm] = t.strftime("%H:%M")
    return out


def in_range_since(atms, strike, step, n_side):
    """"HH:MM" a strike first came within n_side strikes of the ATM; "" when it was in range from the day's first ATM."""
    times = [t for a, t in atms.items() if abs(a - strike) <= n_side * step]
    if not times or min(times) == min(atms.values()):
        return ""
    return min(times)


def recent(log, now, minutes):
    """Meetings of `log` (rows of build(): "time" = start of the 1-minute candle that showed it, so the meeting is
    known when that candle closed) whose close was at most `minutes` ago; now = naive IST datetime.
    -> [(row, whole minutes ago)], newest first."""
    out = []
    for r in log or []:
        try:
            closed = datetime.combine(now.date(), datetime.strptime(r["time"], "%H:%M").time()) + timedelta(minutes=1)
        except (KeyError, TypeError, ValueError):
            continue
        age = (now - closed).total_seconds()
        if 0 <= age <= minutes * 60:
            out.append((r, int(age // 60)))
    out.sort(key=lambda x: (x[0]["time"], x[0]["strike"]), reverse=True)
    return out


def build(strikes_data, ltps, n=SIDEWAYS_N, minutes=SIDEWAYS_MIN):
    """strikes_data: {strike: (ce_closes, pe_closes)}; ltps: {(strike, opt): ltp}.
    -> (summary rows per strike, every meeting newest first)."""
    summary, log = [], []
    for k in sorted(strikes_data):
        ce, pe = strikes_data[k]
        cr = crossings(ce, pe)
        for i, c in enumerate(cr, 1):
            log.append({**c, "strike": k, "nth": i, "latest": i == len(cr)})
        last = cr[-1] if cr else None
        summary.append({"strike": k, "count": len(cr), "last": last,
                        "trend": trend(last["price"], ltps.get((k, "CE")), ltps.get((k, "PE"))) if last else None,
                        "sideways": sideways([c["time"] for c in cr], n, minutes) if cr else False,
                        "ce": ltps.get((k, "CE")), "pe": ltps.get((k, "PE"))})
    log.sort(key=lambda r: (r["time"], r["strike"]), reverse=True)
    return summary, log


def group(log, tol=3.0, pct=2.5):
    """Meetings of one strike at nearly the same price = one row (display only, user 31 Dec: "increment the count and
    update the latest time"). A meeting joins a strike's group when its price is within max(tol points, pct % of the
    price) of the group's latest price. log = rows of build() (any order).
    -> rows {"strike", "price" (latest), "lo", "hi", "count", "first", "last", "from", "to"}, newest last-time first."""
    groups = []
    for r in sorted(log or [], key=lambda r: (r["time"], r["strike"])):
        for g in reversed(groups):
            if g["strike"] == r["strike"] and abs(r["price"] - g["price"]) <= max(tol, abs(g["price"]) * pct / 100.0):
                g.update(price=r["price"], lo=min(g["lo"], r["price"]), hi=max(g["hi"], r["price"]),
                         count=g["count"] + 1, last=r["time"], to=r["to"], **{"from": r["from"]})
                break
        else:
            groups.append({"strike": r["strike"], "price": r["price"], "lo": r["price"], "hi": r["price"], "count": 1,
                           "first": r["time"], "last": r["time"], "from": r["from"], "to": r["to"]})
    groups.sort(key=lambda g: (g["last"], g["strike"]), reverse=True)
    return groups
