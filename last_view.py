"""
last_view.py - Near BEP / Sniper Levels keep their last values across a restart (user, 31 Dec 2026).
Option prices are only read in market hours, so after a restart outside them the two tables had nothing to show.
The engine saves their rows here while the market is open (last_view.json next to the app, git-ignored) and loads
them at start; they stay until the next market-hours refresh replaces them. Only what the tables draw is kept
(strike, option, level, LTP, diff, side); the candle detail of the Near BEP page is not. Display only.
"""
import json
import os
from datetime import datetime

FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "last_view.json")
ROW_KEYS = ("opt", "side", "strike", "ltp", "bep", "src", "diff")


def _pack(states: dict) -> dict:
    out = {}
    for name, st in (states or {}).items():
        rows = [{k: r[k] for k in ROW_KEYS if k in r} for r in st.get("rows", [])]
        if not any(r.get("diff") is not None for r in rows) or st.get("at") is None:
            continue                                   # nothing worth keeping
        out[name] = {"rows": rows, "atm": st.get("atm"), "nifty": st.get("nifty"),
                     "strikes": list(st.get("strikes") or []), "at": st["at"].isoformat()}
    return out


def save(near: dict, sniper: dict, path: str = FILE) -> bool:
    """Writes both states (atomic). False when there is nothing to keep or the write failed."""
    data = {"near": _pack(near), "sniper": _pack(sniper)}
    if not data["near"] and not data["sniper"]:
        return False
    try:
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f)
        os.replace(tmp, path)
        return True
    except OSError:
        return False


def _unpack(states: dict) -> dict:
    out = {}
    for name, st in (states or {}).items():
        try:
            out[name] = {"rows": list(st["rows"]), "atm": st.get("atm"), "nifty": st.get("nifty"),
                         "strikes": list(st.get("strikes") or []), "at": datetime.fromisoformat(st["at"])}
        except (KeyError, TypeError, ValueError):
            continue
    return out


def load(path: str = FILE):
    """(near, sniper) as the engine holds them; ({}, {}) when the file is missing or unreadable."""
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        return _unpack(data.get("near")), _unpack(data.get("sniper"))
    except (OSError, ValueError, AttributeError):
        return {}, {}
