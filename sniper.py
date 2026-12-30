"""
sniper.py - Sniper Levels (user, 30 Dec 2026): like Near BEP, but the level of a strike K is
    Sniper(K) = (PDC of the CE `OFFSET` strikes above K + PDC of the PE `OFFSET` strikes below K) / 2
(PDC = previous day close; K = 25300, OFFSET 2, step 50 -> (25400 CE + 25200 PE) / 2). Every strike Near BEP covers
(ATM +- each_side) gets a level; its own CE and PE live prices are compared with it and the rows are picked exactly
as Near BEP does (CE / PE closest above and below). Pure helpers + a cached PDC lookup; the engine fills the data
(Engine.refresh_sniper). No alerts, display only.
"""
import time
from datetime import datetime

import market_utils
from market_utils import IST

OFFSET_STRIKES = 2       # strikes above (CE) / below (PE) the compared strike, 2 = 100 points on NIFTY
NEAR_PTS = 10            # |LTP - Sniper| within this -> highlighted
RETRY_SECONDS = 60       # a failed PDC lookup is tried again after this long

_pdc_cache = {}          # (index, expiry, strike, opt, day) -> close
_pdc_fail = {}           # same key -> time.monotonic() of the failure


def level(ce_pdc, pe_pdc):
    """(CE PDC + PE PDC) / 2, rounded to 2 decimals; None if either is missing."""
    if ce_pdc is None or pe_pdc is None:
        return None
    return round((float(ce_pdc) + float(pe_pdc)) / 2, 2)


def legs_for(strike, step, offset=None):
    """(CE strike, PE strike) used for the level of `strike`."""
    n = OFFSET_STRIKES if offset is None else offset
    return int(strike) + n * step, int(strike) - n * step


def get_pdc(client, expiry, strike, opt, index="NIFTY", underlying=None):
    """Previous day close of one option (cached for the day; None when Upstox has none yet)."""
    day = datetime.now(IST).strftime("%Y-%m-%d")
    key = (index, expiry, int(strike), opt, day)
    if key in _pdc_cache:
        return _pdc_cache[key]
    if time.monotonic() - _pdc_fail.get(key, -1e9) < RETRY_SECONDS:
        return None
    mapping, _ = market_utils.option_instrument_keys(client, expiry, underlying)
    ik = ((mapping or {}).get(int(strike)) or {}).get(opt)
    close = None
    if ik:
        close, _err = client.fetch_previous_day_close(ik)
    if close is None:
        _pdc_fail[key] = time.monotonic()
        return None
    _pdc_cache[key] = float(close)
    return _pdc_cache[key]


def get_level(client, expiry, strike, step, index="NIFTY", underlying=None, offset=None):
    """Sniper Level of one strike, or None while a PDC is missing."""
    ce_k, pe_k = legs_for(strike, step, offset)
    return level(get_pdc(client, expiry, ce_k, "CE", index, underlying),
                 get_pdc(client, expiry, pe_k, "PE", index, underlying))
