"""
market_utils.py — index LTP -> nearest strike -> strike window helpers (Nifty and Sensex).
"""
from datetime import datetime
import pytz

import config

IST = pytz.timezone("Asia/Kolkata")


def _parse_hhmm(text: str):
    hh, mm = text.split(":")
    return int(hh), int(mm)


def is_market_open(now=None) -> bool:
    """True on a weekday (not in config.MARKET_HOLIDAYS) between config.MARKET_OPEN
    (inclusive) and config.MARKET_CLOSE (exclusive), IST. `now` defaults to the current
    IST time; a naive datetime is treated as IST."""
    now = now or datetime.now(IST)
    if now.tzinfo is not None:
        now = now.astimezone(IST)
    if now.weekday() >= 5 or now.strftime("%Y-%m-%d") in config.MARKET_HOLIDAYS:
        return False
    minutes = now.hour * 60 + now.minute
    open_h, open_m = _parse_hhmm(config.MARKET_OPEN)
    close_h, close_m = _parse_hhmm(config.MARKET_CLOSE)
    return open_h * 60 + open_m <= minutes < close_h * 60 + close_m


def is_trading_day(now=None) -> bool:
    """Weekday and not in config.MARKET_HOLIDAYS (IST)."""
    now = now or datetime.now(IST)
    if now.tzinfo is not None:
        now = now.astimezone(IST)
    return now.weekday() < 5 and now.strftime("%Y-%m-%d") not in config.MARKET_HOLIDAYS


def is_pre_open(now=None) -> bool:
    """A trading day before config.MARKET_OPEN (IST): NIFTY options have not traded yet today, so their LTPs
    are the last session's closes."""
    now = now or datetime.now(IST)
    if now.tzinfo is not None:
        now = now.astimezone(IST)
    h, m = _parse_hhmm(config.MARKET_OPEN)
    return is_trading_day(now) and now.hour * 60 + now.minute < h * 60 + m


def in_window(start: str, now=None) -> bool:
    """A trading day from `start` (HH:MM, inclusive) until config.MARKET_CLOSE (exclusive), IST."""
    now = now or datetime.now(IST)
    if now.tzinfo is not None:
        now = now.astimezone(IST)
    sh, sm = _parse_hhmm(start)
    ch, cm = _parse_hhmm(config.MARKET_CLOSE)
    minutes = now.hour * 60 + now.minute
    return is_trading_day(now) and sh * 60 + sm <= minutes < ch * 60 + cm


def nearest_strike(ltp: float, interval: int = config.STRIKE_INTERVAL) -> int:
    """Rounds Nifty LTP to the nearest tradable strike."""
    return int(round(ltp / interval) * interval)


def build_strike_window(ltp: float, interval: int = None) -> list:
    """
    Returns the list of strikes to watch: nearest strike +/- N
    (N = STRIKES_EACH_SIDE). `interval` is the index's strike spacing (default: Nifty's).
    e.g. ltp=24408 -> nearest=24400 -> [24300, 24350, 24400, 24450, 24500]
    """
    interval = interval or config.STRIKE_INTERVAL
    center = nearest_strike(ltp, interval)
    n = config.STRIKES_EACH_SIDE
    return [center + (i * interval) for i in range(-n, n + 1)]


def current_weekly_expiry(client, underlying_key: str = None):
    """
    Fetches the nearest expiry date for the index's options (default: Nifty).
    Returns a date string (e.g. '2026-07-10') or None on failure.
    """
    expiries, err = client.fetch_option_expiries(underlying_key or config.NIFTY_OPTION_UNDERLYING_KEY)
    if err or not expiries:
        return None
    return expiries[0]  # ascending order -> nearest expiry first


# (underlying, expiry) -> {strike: {"CE": instrument_key, "PE": instrument_key}}
_option_key_cache: dict = {}
# (underlying, expiry) -> lot size of those contracts (Upstox "lot_size"), when Upstox sends it
_option_lot_cache: dict = {}


def option_instrument_keys(client, expiry: str, underlying_key: str = None):
    """
    CE/PE instrument keys for every strike of the given expiry, fetched once and
    cached per index. Returns ({strike: {"CE": key, "PE": key}}, None) or (None, error).
    `underlying_key` defaults to Nifty.
    """
    underlying_key = underlying_key or config.NIFTY_OPTION_UNDERLYING_KEY
    cache_key = (underlying_key, expiry)
    if cache_key in _option_key_cache:
        return _option_key_cache[cache_key], None
    contracts, err = client.fetch_option_contracts(underlying_key, expiry)
    if contracts is None:
        return None, err
    mapping: dict = {}
    for c in contracts:
        try:
            lot = int(float(c.get("lot_size") or 0))
        except (TypeError, ValueError):
            lot = 0
        if lot > 0:
            _option_lot_cache.setdefault(cache_key, lot)
        strike, opt, ik = c.get("strike_price"), c.get("instrument_type"), c.get("instrument_key")
        if strike is None or opt not in ("CE", "PE") or not ik:
            continue
        mapping.setdefault(int(strike), {})[opt] = ik
    _option_key_cache[cache_key] = mapping
    return mapping, None


def option_lot_size(underlying_key: str, expiry: str):
    """Lot size of an index's option contracts for that expiry (read with option_instrument_keys), or None."""
    return _option_lot_cache.get((underlying_key, expiry))


def option_symbol(index, expiry, strike, opt) -> str:
    """Short option name for the screens, e.g. NIFTY26NOV2625400CE (index + expiry + strike + CE/PE)."""
    try:
        code = datetime.strptime(str(expiry), "%Y-%m-%d").strftime("%d%b%y").upper()
    except ValueError:
        code = ""
    return f"{index}{code}{int(strike)}{opt}"
