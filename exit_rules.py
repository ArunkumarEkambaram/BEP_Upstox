"""
exit_rules.py - SL / Target rules for an order, evaluated on Upstox 1-minute candles.

A rule is a dict:
    {"kind": "sl" | "tgt", "type": "LTP" | "POINT" | "CANDLE", "value": float, "tf": 1 | 3 | 5 (CANDLE only),
     "set_at": "HH:MM:SS" (rule is active for candles after this minute; "" = from entry),
     "custom": bool (set per order in the app), "trail": {"trigger", "gap", "step"} (common SL only)}

  LTP    : the level is that price.            SL hit when a 1-min low <= level, exit at the level.
  POINT  : the level is entry -/+ value.       Target hit when a 1-min high >= level, exit at the level.
  CANDLE : the level is that price, checked only when a candle of `tf` minutes CLOSES (candles aligned to 09:15):
           SL exits when that close is BELOW the level, Target when it is ABOVE; exit at that close.
           (A brief touch of the level inside the candle does not exit.)
  Trailing SL (common SL only): once the highest price reaches entry + trigger, the SL level becomes
           highest - gap in steps of `step`, never moving down.

Per 1-minute candle, the order of checks is: end of day (if enabled) -> price SLs -> candle SLs -> price
targets -> candle targets -> raise the trailing SL. So when an SL and a target are hit in the same minute,
the SL wins (cautious).
"""
import json
from datetime import datetime, time as dtime, timedelta

import market_utils

IST = market_utils.IST
EXIT_TIME = dtime(15, 15)              # dry-run trades still open are closed at the 15:15 candle's open
SESSION_START = dtime(9, 15)
TYPES = ("LTP", "POINT", "CANDLE")
NONE = "NONE"           # PR #48: Target "None" = this order has no target (exits by SL / trailing SL / manual / 15:15)
TIMEFRAMES = (1, 3, 5)
TOUCH = "TOUCH"         # decision 104: Target = ANOTHER strike's live price touches the level (app-watched, Target only)


# decision 116: how a touch rule / entry decides: the live price touches (above / below) or a candle CLOSES past it
TOUCH_DIRS = {"above": "At or above", "below": "At or below", "close_above": "Close above",
              "close_below": "Close below"}


def norm_dir(direction) -> str:
    d = str(direction or "above").lower()
    return d if d in TOUCH_DIRS else "above"


def is_close_dir(direction) -> bool:
    return norm_dir(direction).startswith("close")


def touch_text(direction, tf=None) -> str:
    """Short text before the level: "\u2265 " / "\u2264 " for a touch, "5m close above " / "5m close below "."""
    d = norm_dir(direction)
    if d.startswith("close"):
        return f"{int(tf or 5)}m close {d[6:]} "
    return "\u2264 " if d == "below" else "\u2265 "


def candle_hit(direction, level, close) -> bool:
    """Decision 116: a candle of the other strike CLOSED above / below the level (strictly past it)."""
    d = norm_dir(direction)
    if close is None or not d.startswith("close"):
        return False
    return float(close) < float(level) if d == "close_below" else float(close) > float(level)


def pull_level(direction, level, pull) -> float:
    """Decision 120: where the watched price must come back to after a LATE close: level + pull for Close above,
    level - pull for Close below."""
    return round(float(level) + float(pull or 0), 2) if norm_dir(direction) == "close_above" \
        else round(float(level) - float(pull or 0), 2)


def is_late(direction, level, close, late) -> bool:
    """A close that is `late` points or more beyond the level (late 0 / empty = the rule is off)."""
    try:
        late = float(late or 0)
    except (TypeError, ValueError):
        return False
    if late <= 0 or close is None:
        return False
    d = norm_dir(direction)
    if d == "close_above":
        return float(close) - float(level) >= late
    return d == "close_below" and float(level) - float(close) >= late


def pull_hit(direction, level, pull, price) -> bool:
    """The watched live price is back at the pull level: at or below it (Close above), at or above it (Close below)."""
    if price is None:
        return False
    to = pull_level(direction, level, pull)
    return float(price) <= to if norm_dir(direction) == "close_above" else float(price) >= to


def make_rule(kind: str, rtype: str, value: float, tf=None, set_at: str = "", custom: bool = True, ref=None,
              direction: str = "above") -> dict:
    """ref (decision 96, SL only): {"strike": 25500, "opt": "PE"} = a CANDLE SL that watches ANOTHER strike: exit when
    that option's `tf` candle CLOSES ABOVE `value` (the trade's own price does not decide)."""
    rtype = rtype.upper()
    if kind == "tgt" and rtype == TOUCH:
        if not ref:
            raise ValueError("Enter the other strike (and CE / PE).")
        d = norm_dir(direction)
        return {"kind": kind, "type": TOUCH, "value": float(value), "tf": (int(tf or 5) if d.startswith("close") else None),
                "set_at": set_at, "custom": custom, "dir": d,
                "ref": {"strike": int(ref["strike"]), "opt": str(ref["opt"]).upper()}}
    if kind == "tgt" and rtype == NONE:
        return {"kind": kind, "type": NONE, "value": 0.0, "tf": None, "set_at": set_at, "custom": custom}
    if kind not in ("sl", "tgt") or rtype not in TYPES:
        raise ValueError(f"bad rule {kind} {rtype}")
    rule = {"kind": kind, "type": rtype, "value": float(value),
            "tf": int(tf) if rtype == "CANDLE" else None, "set_at": set_at, "custom": custom}
    if ref:
        if kind != "sl" or rtype != "CANDLE":
            raise ValueError("Another strike can only be the SL's candle close.")
        rule["ref"] = {"strike": int(ref["strike"]), "opt": str(ref["opt"]).upper()}
    return rule


def ref_of(rule):
    """(strike, opt) of the other strike an SL rule watches, else None."""
    r = (rule or {}).get("ref")
    try:
        return (int(r["strike"]), str(r["opt"]).upper()) if r else None
    except (KeyError, TypeError, ValueError):
        return None


def is_touch(rule) -> bool:
    """Decision 104: a Target on ANOTHER strike's live price (has `ref` and `dir`)."""
    return bool(rule) and rule.get("type") == TOUCH


def touch_hit(rule, ltp) -> bool:
    """The other strike's price has touched the level: at or above (dir above) / at or below (dir below)."""
    if not is_touch(rule) or ltp is None or is_close_dir(rule.get("dir")):
        return False                                   # a close rule is decided by candle_hit, not the live price
    return float(ltp) <= float(rule["value"]) if rule.get("dir") == "below" else float(ltp) >= float(rule["value"])


def parse(value):
    """Rule from a dict or the JSON text stored in the orders file; None if empty / invalid."""
    if not value:
        return None
    if isinstance(value, dict):
        return value
    try:
        rule = json.loads(value)
        return rule if isinstance(rule, dict) and rule.get("type") in TYPES + (NONE, TOUCH) else None
    except (TypeError, ValueError):
        return None


def describe(rule) -> str:
    if not rule:
        return ""
    if is_none(rule):
        return "None (trail / SL only)"
    v = f"{rule['value']:g}"
    if is_touch(rule):
        k, o = ref_of(rule)
        if is_close_dir(rule.get("dir")):
            return f"{k}{o} {int(rule.get('tf') or 5)}m candle {touch_text(rule.get('dir'), rule.get('tf'))[3:]}{v}"
        return f"{k}{o} touches {v} ({'at or below' if rule.get('dir') == 'below' else 'at or above'})"
    if rule["type"] == "CANDLE":
        if ref_of(rule):
            k, o = ref_of(rule)
            return f"{k}{o} {rule['tf']}m candle close above {v}"
        side = "below" if rule["kind"] == "sl" else "above"
        return f"{v} on {rule['tf']}m candle close {side}"
    return f"{v} pts" if rule["type"] == "POINT" else f"{v} (LTP)"


# Manual Entry form (user, 8 Dec): SL / Target picked on the form. Choice codes of its type select.
_FORM_BASE = {"DEFAULT": "Default", "LTP": "LTP", "POINT": "POINT", "CANDLE1": "CANDLE 1m", "CANDLE3": "CANDLE 3m",
              "CANDLE5": "CANDLE 5m"}
FORM_TGT = {**_FORM_BASE, "OTHERTOUCH": "OTHER STRIKE touch", NONE: "None"}
# decision 96: SL = exit when ANOTHER strike's 3 / 5 min candle closes above the value (SL only)
FORM_SL = {**_FORM_BASE, "OTHER3": "OTHER STRIKE 3m", "OTHER5": "OTHER STRIKE 5m"}


def form_rule(kind: str, choice: str, value, ref=None, direction: str = "above", tf=None):
    """Rule from the Manual Entry form's type + value: None = Default (Setup). Raises ValueError with the text
    to show when a type needs a value above 0."""
    choice = (choice or "DEFAULT").upper()
    if choice == "DEFAULT":
        return None
    if choice == NONE:
        if kind != "tgt":
            raise ValueError("SL can't be None.")
        return make_rule(kind, NONE, 0)
    what = "SL" if kind == "sl" else "Target"
    try:
        v = float(value)
    except (TypeError, ValueError):
        raise ValueError(f"Enter the {what} value (or choose Default).")
    if v <= 0:
        raise ValueError(f"{what} value must be above 0.")
    if choice == "OTHERTOUCH":                          # decision 104
        if kind != "tgt":
            raise ValueError("Other strike touch is for the Target only.")
        try:
            strike = int(ref["strike"])
            opt = str(ref["opt"]).upper()
        except (TypeError, KeyError, ValueError):
            raise ValueError("Enter the other strike (and CE / PE).")
        if strike <= 0 or opt not in ("CE", "PE"):
            raise ValueError("Enter the other strike (and CE / PE).")
        return make_rule(kind, TOUCH, v, tf=tf, ref={"strike": strike, "opt": opt}, direction=direction)
    if choice.startswith("OTHER"):
        if kind != "sl":
            raise ValueError("Other strike is for the SL only.")
        try:
            strike = int(ref["strike"])
            opt = str(ref["opt"]).upper()
        except (TypeError, KeyError, ValueError):
            raise ValueError("Enter the other strike (and CE / PE).")
        if strike <= 0 or opt not in ("CE", "PE"):
            raise ValueError("Enter the other strike (and CE / PE).")
        return make_rule(kind, "CANDLE", v, int(choice[5:] or 5), ref={"strike": strike, "opt": opt})
    if choice.startswith("CANDLE"):
        return make_rule(kind, "CANDLE", v, int(choice[6:] or 5))
    return make_rule(kind, choice, v)


def is_none(rule) -> bool:
    """Target "None": no target at all (not the same as no rule = the default target)."""
    return bool(rule) and rule.get("type") == NONE


def _minute(day: datetime, hhmmss: str):
    try:
        hh, mm, *_ = (int(x) for x in hhmmss.split(":"))
    except (ValueError, AttributeError):
        return None
    return day.replace(hour=hh, minute=mm, second=0, microsecond=0)


def _level(rule, entry):
    if rule["type"] == "POINT":
        return entry - rule["value"] if rule["kind"] == "sl" else entry + rule["value"]
    return rule["value"]


def _reason(rule, trailed=False):
    if rule["type"] == "CANDLE" and ref_of(rule):
        base = f"SL on {ref_of(rule)[0]}{ref_of(rule)[1]} ({rule['tf']}m)"
    elif rule["type"] == "CANDLE":
        base = f"{'Candle SL' if rule['kind'] == 'sl' else 'Candle target'} ({rule['tf']}m)"
    elif rule["kind"] == "sl":
        base = "Trailing SL" if trailed else "SL"
    else:
        base = "Target"
    if not rule.get("custom"):
        return base
    return "Custom " + (base if base.startswith("SL") else base[0].lower() + base[1:])


def _ref_closes(ref_candles) -> dict:
    """{(strike, opt): {minute start: close}} from {(strike, opt): 1-minute candles}."""
    out = {}
    for key, cs in (ref_candles or {}).items():
        d = out.setdefault((int(key[0]), str(key[1]).upper()), {})
        for c in cs or []:
            try:
                t = datetime.fromisoformat(c[0])
                t = t.astimezone(IST) if t.tzinfo else IST.localize(t)
                d[t] = float(c[4])
            except (TypeError, ValueError, IndexError):
                continue
    return out


def evaluate(entry: float, entry_time: str, candles: list, rules: list, now, eod: bool = True, ref_candles=None):
    """First exit of `rules` on 1-minute `candles` after the entry minute. Returns (price, "HH:MM", reason) or None.
    ref_candles = {(strike, opt): 1-minute candles} of the OTHER strikes the rules watch (decision 96); an SL with
    a ref exits (at the trade's own close) when that strike's candle of `tf` minutes closes ABOVE the value."""
    now = now.astimezone(IST) if now.tzinfo else IST.localize(now)
    entry_min = _minute(now, entry_time)
    if entry_min is None or entry is None:
        return None
    active = []
    for r in rules or []:
        if not r or r.get("value") is None or is_none(r) or is_touch(r):
            continue
        start = _minute(now, r.get("set_at") or "") or entry_min
        active.append({**r, "start": max(start, entry_min), "level": _level(r, entry), "trailed": False})
    if not active and not eod:
        return None
    refs = _ref_closes(ref_candles)
    high = entry
    session0 = now.replace(hour=SESSION_START.hour, minute=SESSION_START.minute, second=0, microsecond=0)
    seq = sorted(candles or [], key=lambda c: c[0])
    for c in seq:
        start = datetime.fromisoformat(c[0])
        start = start.astimezone(IST) if start.tzinfo else IST.localize(start)
        if start.date() != entry_min.date() or start <= entry_min:
            continue
        o, h, l, cl = float(c[1]), float(c[2]), float(c[3]), float(c[4])
        end = start + timedelta(minutes=1)
        label_now = start.strftime("%H:%M")
        if eod and start.time() >= EXIT_TIME:
            return round(o, 2), label_now, "End of day 15:15"
        live = [r for r in active if start > r["start"]]
        bucket_live = [r for r in active if r["type"] == "CANDLE" and end > r["start"]
                       and int((end - session0).total_seconds() // 60) % r["tf"] == 0]
        hits = [r for r in live if r["kind"] == "sl" and r["type"] != "CANDLE" and l <= r["level"]]
        if hits:
            r = max(hits, key=lambda x: x["level"])
            return round(r["level"], 2), label_now, _reason(r, r["trailed"])
        hits = [r for r in bucket_live if r["kind"] == "sl" and not ref_of(r) and cl < r["level"]]
        if hits:
            return round(cl, 2), end.strftime("%H:%M"), _reason(hits[0])
        hits = [r for r in bucket_live if r["kind"] == "sl" and ref_of(r)
                and (refs.get(ref_of(r), {}).get(start) or 0) > r["level"]]
        if hits:
            return round(cl, 2), end.strftime("%H:%M"), _reason(hits[0])
        hits = [r for r in live if r["kind"] == "tgt" and r["type"] != "CANDLE" and h >= r["level"]]
        if hits:
            r = min(hits, key=lambda x: x["level"])
            return round(r["level"], 2), label_now, _reason(r)
        hits = [r for r in bucket_live if r["kind"] == "tgt" and cl > r["level"]]
        if hits:
            return round(cl, 2), end.strftime("%H:%M"), _reason(hits[0])
        high = max(high, h)
        for r in active:
            t = r.get("trail")
            if r["kind"] == "sl" and t and r["type"] != "CANDLE" and high >= entry + t["trigger"]:
                new = entry + int((high - t["gap"] - entry) // (t.get("step") or 1)) * (t.get("step") or 1)
                if new > r["level"]:
                    r["level"], r["trailed"] = new, True
    if eod and now.time() >= EXIT_TIME and now.date() == entry_min.date() and seq:
        return round(float(seq[-1][4]), 2), now.strftime("%H:%M"), "End of day 15:15"
    return None
