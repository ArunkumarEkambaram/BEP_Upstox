"""
support_logic.py - the BEP Support rules for ONE option leg, used by the live monitor and Replay
(bep_monitor.py).

BEP Support = a test of BEP FROM ABOVE (user, 6 Dec; tightened 7 Dec): the price was clearly above BEP,
comes back down to it and cannot close below it. A cross up from below is a breakout, not a support, and its
candles get no row until the price pulls back to BEP again from above.

Per 5-minute candle of one leg (one strike, CE or PE), a SUPPORT candle has low <= BEP + 0.05 and close > BEP
(red or green), and the price came from above:

  rule 2 "touch and go"      the previous candle did NOT touch BEP (its low > BEP + 0.05: clear above it, user
                             7 Dec), i.e. the first touch after the price stayed away from BEP. A candle that
                             crossed up from below or touched BEP itself is not "above" (25750CE 7 Dec: 09:30
                             broke out, 09:35 touched -> no row; 25750PE: 09:55 broke out, 10:00-10:20 stayed
                             clear, 10:25 touched -> support).
                             The day's first candle (09:15) counts when it OPENED above BEP.
                             fail level = the support candle's own low
  rule 1 "failed breakdown"  the previous candle closed at / below BEP (one candle only), and the candle
                             before it was clear of BEP (low > BEP + 0.05), or the dip was the 09:15 candle
                             and it opened above BEP.
                             fail level = the lowest low of the dip candle and the support candle

  FAIL  a LATER candle whose close is below the row's fail level turns the row red, but only within
        config.SUPPORT_FAIL_WINDOW_CANDLES candles after the support candle (default 3 = 15 minutes).
        Once that window has passed the row stays green for good.

The leg keeps its last two candles; a missing candle (a gap in the 5-minute sequence) means the history is
unknown, so no support until two consecutive candles are seen again.
"""
from datetime import timedelta

import config

TOL = 0.05
CANDLE_MINUTES = 5
CANDLE = timedelta(minutes=CANDLE_MINUTES)


def _within_fail_window(row_start, start) -> bool:
    """True if candle `start` is inside the failure window of a row triggered at `row_start`."""
    n = getattr(config, "SUPPORT_FAIL_WINDOW_CANDLES", 0)
    if not n:                       # 0 / None = no limit
        return True
    try:
        return start <= row_start + timedelta(minutes=CANDLE_MINUTES * n)
    except TypeError:               # start times are not datetimes: cannot limit
        return True


def new_leg_state() -> dict:
    """The leg's last two candles: {"start", "o", "l", "c"} each (None = not seen)."""
    return {"prev": None, "prev2": None}


def _before(a, b) -> bool:
    """Candle a is the 5-minute candle just before b."""
    try:
        return a is not None and b is not None and a["start"] + CANDLE == b["start"]
    except TypeError:
        return False


def _clear_above(cdl, level) -> bool:
    """The whole candle stayed above BEP: it did not touch it (user, 7 Dec)."""
    return cdl["l"] > level + TOL


def _from_above(cdl, level, first_start) -> bool:
    """`cdl` is the day's first candle and opened above BEP (nothing before it to check)."""
    return cdl["start"] == first_start and cdl["o"] > level


def qualifies(st, level, o, l, c, start, first_start):
    """(rule, fail_low) when this candle is a BEP Support from above, else None. Does not change `st`."""
    if not (l <= level + TOL and c > level):
        return None
    cur = {"start": start, "o": o, "l": l, "c": c}
    if start == first_start:
        return (2, l) if o > level else None          # 09:15: only when it opened above BEP
    prev = st.get("prev")
    if not _before(prev, cur):
        return None                                   # history unknown (missing candle / leg just started)
    if prev["c"] > level:
        # pullback touch: only when the previous candle stayed clear of BEP (a candle that broke out from
        # below or touched BEP itself is not "from above")
        return (2, l) if _clear_above(prev, level) else None
    # one candle closed at / below BEP: a failed breakdown if the price was clear above BEP before it
    prev2 = st.get("prev2")
    if (_before(prev2, prev) and _clear_above(prev2, level)) or _from_above(prev, level, first_start):
        return 1, min(prev["l"], l)
    return None                                       # longer below / never clear above: a breakout


def remember(st, o, l, c, start):
    """Adds this candle to the leg's history (call after qualifies)."""
    st["prev2"], st["prev"] = st.get("prev"), {"start": start, "o": o, "l": l, "c": c}


def check_failures(rows: list, strike, start, close, label) -> bool:
    """Turns every green, unresolved row of this strike red if a LATER candle, inside the failure
    window, closes below its fail level. Returns True if any row changed."""
    changed = False
    for row in rows:
        if row["strike"] == strike and row["state"] == "green" and not row["resolved"] \
                and row["start"] < start and _within_fail_window(row["start"], start) \
                and close < row["active_flush_low"]:
            row["state"] = "red"
            row["fail_time"] = label
            row["fail_close"] = close
            row["resolved"] = True
            changed = True
    return changed


def process_candle(st, rows, strike, opt, level, o, l, c, start, label, first_start, add_row,
                   allow_row=True) -> bool:
    """Support check for one candle of one leg, then the candle goes into the leg's history.
    `add_row(strike, opt, start, label, level, close, fail_low, rule)` creates and stores a new green row
    (only with allow_row: strikes outside the board's window keep their history but get no row).
    Returns True if a row was added."""
    q = qualifies(st, level, o, l, c, start, first_start)
    remember(st, o, l, c, start)
    if not q or not allow_row or any(r["strike"] == strike and r["time"] == label for r in rows):
        return False
    add_row(strike, opt, start, label, level, c, q[1], q[0])
    return True
