"""
support_logic.py - the BEP Support rules for ONE option leg, used by the live monitor and Replay
(bep_monitor.py).

BEP Support = a test of BEP FROM ABOVE (user, 6 Dec; tightened 7 Dec): the price was clearly above BEP,
comes back down to it and cannot close below it. A cross up from below is a breakout, not a support, and its
candles get no row until the price pulls back to BEP again from above.

Per candle of one leg (5 min by default; 1 / 3 / 5 min chosen on the Support board, decision 59) (one strike, CE or PE), a SUPPORT candle has low <= BEP + 0.05 and close > BEP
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

  after a breakout (decision 86, switch OFF by default): the candle right after a breakout candle (opened at /
                             below BEP, closed above it) that dips back to BEP also counts, rule 2.

  FAIL  a LATER candle (of the row's own timeframe) whose close is below the row's fail level turns the row
        red, but only within FAIL_WINDOW minutes after the support candle (config.SUPPORT_FAIL_WINDOW_CANDLES 5-min
        candles = 15 minutes on every timeframe: 3 candles on 5m, 5 on 3m, 15 on 1m; user, 7 Dec).
        Once that window has passed the row stays green for good.

The leg keeps its last two candles; a missing candle (a gap in the candle sequence) means the history is
unknown, so no support until two consecutive candles are seen again.
"""
from datetime import timedelta

import config

TOL = 0.05
CANDLE_MINUTES = 5
CANDLE = timedelta(minutes=CANDLE_MINUTES)


def fail_window_minutes() -> int:
    """The fail window in minutes, the same on every timeframe (0 = no limit)."""
    return CANDLE_MINUTES * int(getattr(config, "SUPPORT_FAIL_WINDOW_CANDLES", 0) or 0)


def _within_fail_window(row_start, start) -> bool:
    """True if candle `start` is inside the failure window of a row triggered at `row_start`."""
    n = fail_window_minutes()
    if not n:                       # 0 / None = no limit
        return True
    try:
        return start <= row_start + timedelta(minutes=n)
    except TypeError:               # start times are not datetimes: cannot limit
        return True


def new_leg_state() -> dict:
    """The leg's last two candles: {"start", "o", "l", "c"} each (None = not seen)."""
    return {"prev": None, "prev2": None}


def _before(a, b, candle=CANDLE) -> bool:
    """Candle a is the candle just before b (candle = the timeframe's length)."""
    try:
        return a is not None and b is not None and a["start"] + candle == b["start"]
    except TypeError:
        return False


def _clear_above(cdl, level) -> bool:
    """The whole candle stayed above BEP: it did not touch it (user, 7 Dec)."""
    return cdl["l"] > level + TOL


def _from_above(cdl, level, first_start) -> bool:
    """`cdl` is the day's first candle and opened above BEP (nothing before it to check)."""
    return cdl["start"] == first_start and cdl["o"] > level


def qualifies(st, level, o, l, c, start, first_start, candle=CANDLE):
    """(rule, fail_low) when this candle is a BEP Support from above, else None. Does not change `st`."""
    if not (l <= level + TOL and c > level):
        return None
    cur = {"start": start, "o": o, "l": l, "c": c}
    if start == first_start:
        return (2, l) if o > level else None          # 09:15: only when it opened above BEP
    prev = st.get("prev")
    if not _before(prev, cur, candle):
        return None                                   # history unknown (missing candle / leg just started)
    if prev["c"] > level:
        # pullback touch: only when the previous candle stayed clear of BEP (a candle that broke out from
        # below or touched BEP itself is not "from above")
        if _clear_above(prev, level):
            return 2, l
        # decision 86 (switch, default OFF): the first retest right after a breakout candle (it opened at / below BEP
        # and closed above it) counts as a support
        if getattr(config, "SUPPORT_AFTER_BREAKOUT", False) and prev["o"] <= level:
            return 2, l
        return None
    # one candle closed at / below BEP: a failed breakdown if the price was clear above BEP before it
    prev2 = st.get("prev2")
    if (_before(prev2, prev, candle) and _clear_above(prev2, level)) or _from_above(prev, level, first_start):
        return 1, min(prev["l"], l)
    return None                                       # longer below / never clear above: a breakout


def remember(st, o, l, c, start):
    """Adds this candle to the leg's history (call after qualifies)."""
    st["prev2"], st["prev"] = st.get("prev"), {"start": start, "o": o, "l": l, "c": c}


def check_failures(rows: list, strike, start, close, label, tf=None) -> bool:
    """Turns every green, unresolved row of this strike red if a LATER candle, inside the failure
    window, closes below its fail level. tf = only rows of that timeframe (the candle's own; rows without
    a "tf" are 5 min). Returns True if any row changed."""
    changed = False
    for row in rows:
        if row["strike"] == strike and row["state"] == "green" and not row["resolved"] \
                and (tf is None or row.get("tf", 5) == tf) \
                and row["start"] < start and _within_fail_window(row["start"], start) \
                and close < row["active_flush_low"]:
            row["state"] = "red"
            row["fail_time"] = label
            row["fail_close"] = close
            row["resolved"] = True
            changed = True
    return changed


def process_candle(st, rows, strike, opt, level, o, l, c, start, label, first_start, add_row,
                   allow_row=True, candle=CANDLE, tf=None) -> bool:
    """Support check for one candle of one leg, then the candle goes into the leg's history.
    `add_row(strike, opt, start, label, level, close, fail_low, rule)` creates and stores a new green row
    (only with allow_row: strikes outside the board's window keep their history but get no row).
    Returns True if a row was added."""
    q = qualifies(st, level, o, l, c, start, first_start, candle)
    remember(st, o, l, c, start)
    if not q or not allow_row or any(r["strike"] == strike and r["time"] == label
                                     and (tf is None or r.get("tf", 5) == tf) for r in rows):
        return False
    add_row(strike, opt, start, label, level, c, q[1], q[0])
    return True
