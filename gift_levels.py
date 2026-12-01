"""
gift_levels.py - GIFT NIFTY level <-> NIFTY level (user, 1 Dec 2026). Pure math; the page is gift_pages.py.

GIFT NIFTY is a NIFTY future, so it trades a fairly steady gap above NIFTY. A level converts by holding that gap:
    NIFTY at a GIFT level = GIFT level - gap        GIFT at a NIFTY level = NIFTY level + gap
e.g. GIFT 26,000, NIFTY 25,930 -> gap +70; GIFT 25,935 -> NIFTY ~25,865.

Which gap ("Auto"):
  - market hours, GIFT updating: the live gap (GIFT LTP - NIFTY LTP);
  - otherwise the last gap recorded in market hours (saved in settings.json as "gift_gap"), because before 09:15 the
    NIFTY LTP is yesterday's close and "GIFT - NIFTY" then also holds GIFT's overnight move;
  - nothing saved yet: the fair carry gap = NIFTY x (e^(r x days / 365) - 1) to the GIFT contract's expiry
    (approximate: last GIFT_EXPIRY_WEEKDAY of the month, dividends ignored).
"""
import re
from datetime import datetime, timedelta
from math import exp

import config

GAP_MODES = {"auto": "Auto", "live": "Live", "last": "Last session", "fair": "Fair carry", "manual": "Manual"}
_NUM = re.compile(r"\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?")


def parse_levels(text, low=1000.0, high=200000.0) -> list:
    """'25935, 26080 25,900' -> [25935.0, 26080.0, 25900.0]. Indian / western thousand separators are read as one
    number; values outside low..high (typos) are dropped; duplicates removed, order kept."""
    out = []
    for m in _NUM.findall(str(text or "")):
        try:
            v = float(m.replace(",", ""))
        except ValueError:
            continue
        if low <= v <= high and v not in out:
            out.append(v)
    return out


def nifty_at(gift_level, gap):
    return round(float(gift_level) - float(gap), 2)


def gift_at(nifty_level, gap):
    return round(float(nifty_level) + float(gap), 2)


def gift_expiry(day) -> datetime:
    """The GIFT NIFTY near-month expiry (approximate): the last GIFT_EXPIRY_WEEKDAY of the month at 15:30;
    the next month's once that has passed. `day` = a datetime (naive IST)."""
    def last_wd(y, m):
        nxt = datetime(y + (m == 12), m % 12 + 1, 1)
        d = nxt - timedelta(days=1)
        while d.weekday() != config.GIFT_EXPIRY_WEEKDAY:
            d -= timedelta(days=1)
        return d.replace(hour=15, minute=30)
    e = last_wd(day.year, day.month)
    if day > e:
        e = last_wd(day.year + (day.month == 12), day.month % 12 + 1)
    return e


def fair_gap(nifty, now, rate_pct=None):
    """(gap points, expiry, days) of the cost of carry to the GIFT expiry, or (None, expiry, days)."""
    e = gift_expiry(now)
    days = max((e - now).total_seconds() / 86400.0, 0.0)
    if not nifty:
        return None, e, days
    r = (config.BS_RISK_FREE_PCT if rate_pct is None else rate_pct) / 100.0
    return round(float(nifty) * (exp(r * days / 365.0) - 1.0), 2), e, days


def choose_gap(mode, live_gap=None, live_ok=False, last=None, fair=None, manual=None):
    """(gap, source key) for the chosen mode; (None, key) when that gap is not known.
    `last` = the saved dict {"gap", "date", "time"} or None; `live_ok` = market open and GIFT updating."""
    last_gap = (last or {}).get("gap")
    if mode == "live":
        return live_gap, "live"
    if mode == "last":
        return last_gap, "last"
    if mode == "fair":
        return fair, "fair"
    if mode == "manual":
        return manual, "manual"
    if live_ok and live_gap is not None:
        return live_gap, "live"
    if last_gap is not None:
        return last_gap, "last"
    return fair, "fair"
