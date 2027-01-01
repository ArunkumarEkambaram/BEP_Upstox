"""
settings_store.py - keeps the "once a day" settings in settings.json next to the app, so a restart does
not ask for them again: strike count, scan interval, max orders/day and each index's order defaults
(target / SL / trail, quantity, per-type targets, the 09:15 Pair Auto order max, max SL for candle-SL cards) and the Black-Scholes
risk-free rate ("bs_rate", %), model ("bs_model") and time ("bs_time"), and the last GIFT - NIFTY gap seen in
market hours ("gift_gap", for the GIFT -> NIFTY page before the open), and the Black-Scholes › Levels list, SL points
and rate-0 switch ("levels", "level_sl_pts", "level_rate_zero"; decision 81).

The Upstox token is saved separately in upstox_token.json with today's date and is only reused on that same
date (Upstox tokens expire daily). Deliberately NOT saved: the order mode chosen on the toggle (the app starts
in "Start in", saved as "broker_start"; decision 69), Pause alerts and Pause algo trade. settings.json and upstox_token.json are in .gitignore.
The uploaded BEP CSV is kept as bep_upload_<index>.csv + bep_upload.json (date, file name, time) and reloaded at a
restart on the same day only (git-ignored too).
Broker orders (PR 2): Market protection and Algo name are saved in settings.json ("broker"); the broker mode is not
(the app starts in "broker_start", default Dry run). The 30-day Upstox sandbox token is kept in sandbox_token.json (also git-ignored).
"""
import json
import os

import config

PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "settings.json")
TOKEN_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "upstox_token.json")
SANDBOX_TOKEN_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "sandbox_token.json")
_BROKER_KEYS = ("market_protection", "algo_name")
_AUTO_KEYS = ("tgt", "sl", "tgt_type", "sl_type", "qty", "trail", "candle_max_sl", "candle_safety",
              "trail_type", "trail_trigger", "trail_point", "trail_gap",
              "tgt_pair", "tgt_star", "tgt_manual",
              "warn_above_bep", "pair_open_max", "max_loss_day", "star_window", "expire_min")


def load() -> str:
    """Applies settings.json to config. Returns a short status text."""
    try:
        with open(PATH, encoding="utf-8") as f:
            data = json.load(f)
    except FileNotFoundError:
        return "No saved settings yet (defaults in use)."
    except (OSError, ValueError) as ex:
        return f"Could not read settings.json ({ex}); defaults in use."
    if isinstance(data.get("strikes_each_side"), int):
        config.STRIKES_EACH_SIDE = max(0, data["strikes_each_side"])
    if isinstance(data.get("scan_interval"), int) and data["scan_interval"] >= 1:
        config.SCAN_INTERVAL_SECONDS = data["scan_interval"]
    if isinstance(data.get("daily_limit"), int) and data["daily_limit"] >= 1:
        config.AUTO_ORDER_DAILY_LIMIT = data["daily_limit"]
    for name, saved in (data.get("auto_order") or {}).items():
        if name in config.AUTO_ORDER and isinstance(saved, dict):
            config.AUTO_ORDER[name].update({k: v for k, v in saved.items() if k in _AUTO_KEYS})
    rate = data.get("bs_rate")
    if isinstance(rate, (int, float)) and 0 <= rate <= 25:
        config.BS_RISK_FREE_PCT = float(rate)
    if data.get("bs_model") in ("bs", "b76"):
        config.BS_MODEL = data["bs_model"]
    if data.get("bs_time") in ("cal", "trade"):
        config.BS_TIME = data["bs_time"]
    if data.get("near_strikes") in config.NEAR_BEP_CHOICES:
        config.NEAR_BEP_STRIKES = data["near_strikes"]
    for key, attr, hi in (("meeting_sideways_n", "MEETING_SIDEWAYS_N", 20), ("meeting_sideways_min", "MEETING_SIDEWAYS_MIN", 120),
                         ("meeting_recent_min", "MEETING_RECENT_MIN", 60)):
        v = data.get(key)
        if isinstance(v, int) and not isinstance(v, bool) and 2 <= v <= hi:
            setattr(config, attr, v)
    v = data.get("sr_zone_pct")
    if isinstance(v, (int, float)) and not isinstance(v, bool) and 0 <= v <= 10:
        config.SR_TOL_PCT = float(v)
    v = data.get("sr_tol")
    if isinstance(v, (int, float)) and not isinstance(v, bool) and 0.5 <= v <= 20:
        config.SR_TOL = float(v)
    for key, attr, hi in (("sr_touch_n", "SR_MIN_TOUCHES", 10), ("sr_gap_min", "SR_GAP_MIN", 120)):
        v = data.get(key)
        if isinstance(v, int) and not isinstance(v, bool) and 1 <= v <= hi:
            setattr(config, attr, v)
    v = data.get("meeting_strikes")
    if isinstance(v, int) and not isinstance(v, bool) and 0 <= v <= config.MEETING_STRIKES_MAX:
        config.MEETING_STRIKES = v
    if data.get("support_tf") in config.SUPPORT_TF_CHOICES:
        config.SUPPORT_TF = data["support_tf"]
    tl = data.get("support_tf_log")
    if isinstance(tl, dict) and isinstance(tl.get("log"), list):
        config.SUPPORT_TF_LOG = {"date": str(tl.get("date") or ""),
                                 "log": [[str(t), int(v)] for t, v in tl["log"]
                                         if int(v) in config.SUPPORT_TF_CHOICES]}
    if isinstance(data.get("support_after_breakout"), bool):
        config.SUPPORT_AFTER_BREAKOUT = data["support_after_breakout"]
    if isinstance(data.get("add_star_cards"), bool):
        config.STAR_ADD_CARDS = data["add_star_cards"]
    if isinstance(data.get("add_cross_cards"), bool):
        config.BEP_CROSS_ADD_PAIR = data["add_cross_cards"]
    for key, attr in (("alerts_support", "SUPPORT_ALERTS"), ("alerts_cross", "CROSS_ALERTS"),
                      ("alerts_pair", "PAIR_ALERTS"), ("alerts_cnear", "COMMON_NEAR_ALERTS")):
        if isinstance(data.get(key), bool):
            setattr(config, attr, data[key])
    ti = data.get("ticker")
    if isinstance(ti, list):
        config.TICKER_ITEMS = [{"key": str(t["key"]), "label": str(t.get("label") or t["key"])}
                               for t in ti if isinstance(t, dict) and t.get("key")][:config.TICKER_MAX]
    gg = data.get("gift_gap")
    if isinstance(gg, dict) and isinstance(gg.get("gap"), (int, float)):
        config.GIFT_LAST_GAP = gg
    cn = data.get("common_near_pts")
    if isinstance(cn, (int, float)) and 0 < cn <= 500:
        config.COMMON_NEAR_PTS = float(cn)
    lv = data.get("levels")
    if isinstance(lv, list):
        config.LEVELS = [round(float(x), 2) for x in lv if isinstance(x, (int, float)) and 1000 <= x <= 200000]
    sp = data.get("level_sl_pts")
    if isinstance(sp, (int, float)) and 0 <= sp <= 100:
        config.LEVEL_SL_PTS = float(sp)
    if isinstance(data.get("level_rate_zero"), bool):
        config.LEVEL_RATE_ZERO = data["level_rate_zero"]
    ex = data.get("eod_exit")
    if isinstance(ex, str) and len(ex) == 5 and ex[2] == ":" and "09:30" <= ex <= "15:24":
        config.EOD_EXIT_TIME = ex
    if data.get("broker_start") in ("dry", "sandbox", "live"):
        config.BROKER_START_MODE = data["broker_start"]
    saved_broker = data.get("broker") or {}
    if isinstance(saved_broker, dict):
        config.BROKER.update({k: v for k, v in saved_broker.items() if k in _BROKER_KEYS})
    return "Saved settings loaded."


def save() -> str:
    data = {
        "strikes_each_side": config.STRIKES_EACH_SIDE,
        "scan_interval": config.SCAN_INTERVAL_SECONDS,
        "daily_limit": config.AUTO_ORDER_DAILY_LIMIT,
        "auto_order": {n: {k: v for k, v in cfg.items() if k in _AUTO_KEYS} for n, cfg in config.AUTO_ORDER.items()},
        "broker": {k: v for k, v in config.BROKER.items() if k in _BROKER_KEYS},
        "broker_start": config.BROKER_START_MODE,
        "eod_exit": config.EOD_EXIT_TIME,
        "common_near_pts": config.COMMON_NEAR_PTS,
        "levels": config.LEVELS,
        "level_sl_pts": config.LEVEL_SL_PTS,
        "level_rate_zero": config.LEVEL_RATE_ZERO,
        "bs_rate": config.BS_RISK_FREE_PCT,
        "bs_model": config.BS_MODEL,
        "bs_time": config.BS_TIME,
        "gift_gap": config.GIFT_LAST_GAP,
        "near_strikes": config.NEAR_BEP_STRIKES,
        "meeting_sideways_n": config.MEETING_SIDEWAYS_N,
        "meeting_sideways_min": config.MEETING_SIDEWAYS_MIN,
        "meeting_recent_min": config.MEETING_RECENT_MIN,
        "meeting_strikes": config.MEETING_STRIKES,
        "sr_tol": config.SR_TOL,
        "sr_zone_pct": config.SR_TOL_PCT,
        "sr_touch_n": config.SR_MIN_TOUCHES,
        "sr_gap_min": config.SR_GAP_MIN,
        "ticker": config.TICKER_ITEMS,
        "support_tf": config.SUPPORT_TF,
        "support_tf_log": config.SUPPORT_TF_LOG,
        "support_after_breakout": config.SUPPORT_AFTER_BREAKOUT,
        "add_star_cards": config.STAR_ADD_CARDS,
        "add_cross_cards": config.BEP_CROSS_ADD_PAIR,
        "alerts_support": config.SUPPORT_ALERTS,
        "alerts_cross": config.CROSS_ALERTS,
        "alerts_pair": config.PAIR_ALERTS,
        "alerts_cnear": config.COMMON_NEAR_ALERTS,
    }
    try:
        tmp = PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
        os.replace(tmp, PATH)
        return "Settings saved."
    except OSError as ex:
        return f"Could not save settings ({ex})."


def save_token(token: str, day: str):
    """Keeps today's Upstox token on this computer so a restart the same day reconnects without asking."""
    try:
        with open(TOKEN_PATH, "w", encoding="utf-8") as f:
            json.dump({"date": day, "token": token}, f)
        try:
            os.chmod(TOKEN_PATH, 0o600)               # readable by this user only (where the OS supports it)
        except OSError:
            pass
    except OSError:
        pass


def load_token(day: str):
    """Today's saved Upstox token, or None (missing, unreadable, or saved on another date)."""
    try:
        with open(TOKEN_PATH, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return None
    return data.get("token") if data.get("date") == day and data.get("token") else None


BEP_UPLOAD_INFO = os.path.join(os.path.dirname(os.path.abspath(__file__)), "bep_upload.json")


def _bep_upload_path(index: str) -> str:
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), f"bep_upload_{index}.csv")


def save_bep_upload(index: str, data: bytes, filename: str, day: str, time_text: str):
    """Keeps the uploaded BEP CSV (bytes as uploaded) with its date, so a restart the same day reloads it."""
    try:
        with open(_bep_upload_path(index), "wb") as f:
            f.write(data)
        try:
            with open(BEP_UPLOAD_INFO, encoding="utf-8") as f:
                info = json.load(f)
        except (OSError, ValueError):
            info = {}
        info[index] = {"date": day, "filename": filename, "time": time_text}
        with open(BEP_UPLOAD_INFO, "w", encoding="utf-8") as f:
            json.dump(info, f)
    except OSError:
        pass


def load_bep_upload(index: str, day: str):
    """(bytes, filename, time 'HH:MM') of the BEP CSV uploaded on `day`, or None (none / another date / unreadable)."""
    try:
        with open(BEP_UPLOAD_INFO, encoding="utf-8") as f:
            meta = (json.load(f) or {}).get(index) or {}
        if meta.get("date") != day:
            return None
        with open(_bep_upload_path(index), "rb") as f:
            return f.read(), meta.get("filename", ""), meta.get("time", "")
    except (OSError, ValueError, AttributeError):
        return None


def save_sandbox_token(token: str, day: str):
    """The Upstox sandbox token lasts 30 days, so it is kept (with the day it was saved) until it is replaced."""
    try:
        with open(SANDBOX_TOKEN_PATH, "w", encoding="utf-8") as f:
            json.dump({"saved": day, "token": token}, f)
        try:
            os.chmod(SANDBOX_TOKEN_PATH, 0o600)
        except OSError:
            pass
        return True
    except OSError:
        return False


def load_sandbox_token():
    """(token, saved_day) or (None, None)."""
    try:
        with open(SANDBOX_TOKEN_PATH, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return None, None
    return (data.get("token") or None), data.get("saved")


def forget_sandbox_token():
    try:
        os.remove(SANDBOX_TOKEN_PATH)
    except OSError:
        pass


def forget_token():
    try:
        os.remove(TOKEN_PATH)
    except OSError:
        pass
