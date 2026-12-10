"""
bep_monitor.py — watches the strikes near ATM against each strike's BEP, for ONE index.
"""
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta, time as dtime, datetime

import config
import market_utils
import support_logic
import bep
import pair_cross

CANDLE_MINUTES = 5
CANDLE = timedelta(minutes=CANDLE_MINUTES)
SESSION_FIRST_CANDLE = dtime(9, 15)
SESSION_LAST_CANDLE = dtime(15, 25)
MAX_CATCHUP_CANDLES = 12
MAX_BACKFILL_CANDLES = 80
FETCH_WORKERS = 8
NOTIFY_MAX_AGE = timedelta(minutes=6)
TICK = 0.05
SESSION_END = dtime(15, 30)


def support_tf_at(end) -> int:
    """The Support board timeframe (1 / 3 / 5 min) in charge for a candle that closes at `end` (decision 59):
    today's switch log (config.SUPPORT_TF_LOG, saved) says from when each one applies; a candle belongs to the
    timeframe chosen before its close. Another day / no log: config.SUPPORT_TF."""
    log = config.SUPPORT_TF_LOG if isinstance(config.SUPPORT_TF_LOG, dict) else {}
    cur = int(config.SUPPORT_TF or CANDLE_MINUTES)
    entries = log.get("log") or []
    if log.get("date") != end.strftime("%Y-%m-%d") or not entries:
        return cur
    t = end.strftime("%H:%M:%S")
    cur = int(entries[0][1])
    for hms, tf in entries:
        if hms < t:
            cur = int(tf)
    return cur


def support_tfs_today(day) -> set:
    """Every timeframe used on `day` (YYYY-MM-DD) by the switch log, plus the current one."""
    log = config.SUPPORT_TF_LOG if isinstance(config.SUPPORT_TF_LOG, dict) else {}
    out = {int(config.SUPPORT_TF or CANDLE_MINUTES)}
    if log.get("date") == day:
        out |= {int(tf) for _t, tf in log.get("log") or []}
    return out


class Lane:
    """The Support board's candles of ONE timeframe (decision 59): the buckets still to process, each
    candle's strike window / ATM / NIFTY close, and each leg's candle history. The 5-min lane always runs
    (BEP Pair cross reads its windows and candles); a 1 / 3-min lane runs on the days it is chosen."""
    def __init__(self, tf: int):
        self.tf = int(tf)
        self.candle = timedelta(minutes=self.tf)
        self.buckets, self.last_bucket = {}, None
        self.windows, self.atm, self.closes, self.leg_states = {}, {}, {}, {}

    def last_start(self, day):
        """The day's last candle start of this timeframe (15:30 − tf)."""
        end = day.replace(hour=SESSION_END.hour, minute=SESSION_END.minute, second=0, microsecond=0)
        return end - self.candle


class BepMonitor:
    def __init__(self, name: str = "NIFTY"):
        self.name = name
        self.cfg = config.INDEXES[name]
        self.strikes = None
        self.last_recalc = None
        self.expiry = None
        self.lanes = {CANDLE_MINUTES: Lane(CANDLE_MINUTES)}   # Support timeframes (decision 59); 5 min always
        self.tf_fixed = None         # Replay: the one timeframe of that day (else the Support board's choice)

        self.support = {"CE": [], "PE": []}
        self._support_seq = 0
        self.quotes = {}
        
        self.first_start = None
        self.first_found = {"CE": None, "PE": None}
        self.first_found_start = {"CE": None, "PE": None}
        self.first_view = {}
        
        self.latest_view = {}
        self._latest_sig = None

        self.new_support = []
        self._notified = set()
        
        self.replay = False          # True = a past day rebuilt from historical candles: no alerts, no quotes
        self.bep_fn = None
        self.scan_all_csv = None     # None = config.SUPPORT_SCAN_ALL_CSV_STRIKES
        self.cross = pair_cross.PairCross(name, self.cfg["strike_interval"])   # BEP Pair cross table
        self.new_cross = []          # live pair-cross signals waiting for the engine (alert + Pair row)
        self._step_cache = {}
        self._client = None          # the client of the last step (live or replay), for explain_cross

    # the 5-min lane's state under its old names (BEP Pair cross, tests, the engine)
    @property
    def _l5(self):
        return self.lanes[CANDLE_MINUTES]

    @property
    def buckets(self):
        return self._l5.buckets

    @buckets.setter
    def buckets(self, v):
        self._l5.buckets = v

    @property
    def last_bucket(self):
        return self._l5.last_bucket

    @last_bucket.setter
    def last_bucket(self, v):
        self._l5.last_bucket = v

    @property
    def candle_windows(self):          # candle start -> the strike window (5-min candles)
        return self._l5.windows

    @property
    def candle_atm(self):              # candle start -> ATM strike (nearest to NIFTY's close of that candle)
        return self._l5.atm

    @property
    def nifty_close(self):             # candle start -> NIFTY close
        return self._l5.closes

    @property
    def leg_states(self):
        return self._l5.leg_states

    def tf_at(self, end) -> int:
        """The Support timeframe for a candle closing at `end`."""
        return int(self.tf_fixed) if self.tf_fixed else support_tf_at(end)

    def _lane(self, tf) -> Lane:
        tf = int(tf)
        if tf not in self.lanes:
            self.lanes[tf] = Lane(tf)
        return self.lanes[tf]

    def _run_lanes(self, now) -> list:
        """The lanes this step runs: 5 min always, the one in charge now, and every one used today (so a
        restart rebuilds the same board)."""
        tfs = {CANDLE_MINUTES, self.tf_at(now)} | ({int(self.tf_fixed)} if self.tf_fixed
                                                   else support_tfs_today(now.strftime("%Y-%m-%d")))
        return [self._lane(tf) for tf in sorted(tfs, reverse=True) if tf in config.SUPPORT_TF_CHOICES]

    def _scan_all(self) -> bool:
        return config.SUPPORT_SCAN_ALL_CSV_STRIKES if self.scan_all_csv is None else self.scan_all_csv

    def get_bep(self, client, strike):
        """BEP of a strike: the uploaded CSV, else calculated. Replay mode swaps in its own lookup (bep_fn)."""
        if self.bep_fn:
            return self.bep_fn(client, strike)
        return bep.get_bep(client, self.expiry, strike, self.name)

    def _reset_leg_state(self, strike, opt, lane=None):
        (lane or self._l5).leg_states[(strike, opt)] = support_logic.new_leg_state()

    def reset_backfill(self):
        for ln in self.lanes.values():
            ln.buckets, ln.last_bucket = {}, None
        self._reset_support()

    def _reset_support(self):
        self.support = {"CE": [], "PE": []}
        self.cross.reset()
        for ln in self.lanes.values():
            ln.leg_states, ln.windows, ln.atm, ln.closes = {}, {}, {}, {}
        self.latest_view = {}
        self._latest_sig = None
        
        self.first_start = None
        self.first_found = {"CE": None, "PE": None}
        self.first_found_start = {"CE": None, "PE": None}
        self.first_view = {}

    def force_recalc(self):
        self.strikes = None
        self.last_recalc = None

    def ensure_expiry(self, client, now, log_fn) -> bool:
        """The nearest weekly expiry (rolls over once it has passed: the always-on server, decision 66). Also used
        alone for a Manual-Entry-only index (SENSEX, decision 75), which has no scan. False when unknown."""
        if self.expiry and str(self.expiry) < now.strftime("%Y-%m-%d"):
            log_fn(f"BEP monitor {self.name}: expiry {self.expiry} has passed - reading the next one.")
            self.expiry = None                       # the always-on server keeps running past an expiry day
        if not self.expiry:
            self.expiry = market_utils.current_weekly_expiry(client, self.cfg["underlying_key"])
        if not self.expiry:
            log_fn(f"BEP monitor {self.name}: could not determine weekly expiry.")
            return False
        return True

    def step(self, client, index_ltp: float, expiry_hint, now) -> dict:
        self._client = client
        logs = []
        log_fn = logs.append
        result = {"board_changed": False, "recalculated": False, "first_updated": False,
                  "latest_updated": False, "logs": logs}
        if expiry_hint:
            self.expiry = expiry_hint
        if not self.ensure_expiry(client, now, log_fn):
            return result

        if self.strikes is None or (now - self.last_recalc).total_seconds() >= config.RECALC_INTERVAL_SECONDS:
            self.strikes = market_utils.build_strike_window(index_ltp, self.cfg["strike_interval"])
            self.last_recalc = now
            self._refresh_quotes(client, log_fn)
            result["recalculated"] = True

        self._schedule(client, now, log_fn)
        if self._process(client, now, log_fn):
            result["board_changed"] = True
        try:
            result["cross_changed"] = self._cross_step(client, now, log_fn)
        except Exception as ex:
            result["cross_changed"] = False
            log_fn(f"BEP {self.name} pair cross error: {ex}")
            
        try:
            result["first_updated"] = self._update_first(client, result["recalculated"] or result["board_changed"], log_fn)
        except Exception as ex:
            log_fn(f"BEP {self.name} first cards error: {ex}")
            
        try:
            result["latest_updated"] = self._update_latest(
                client, result["recalculated"] or result["board_changed"], log_fn)
        except Exception as ex:
            log_fn(f"BEP {self.name} latest-support cards error: {ex}")
        return result

    def _refresh_quotes(self, client, log_fn):
        strikes = sorted(set(self.strikes or []) | self._card_strikes())
        quotes, err = client.fetch_ce_pe_ltp_for_strikes(
            self.cfg["underlying_key"], self.expiry, strikes
        )
        if quotes is None:
            log_fn(f"BEP monitor {self.name}: option chain fetch failed: {err}")
            return
        self.quotes = quotes

    def _nifty_closes(self, client, log_fn, minutes=CANDLE_MINUTES) -> dict:
        candles, err = client.fetch_intraday_candles(self.cfg["index_key"], minutes)
        if not candles:
            log_fn(f"BEP monitor {self.name}: {self.name} {minutes}-min candles unavailable ({err}); using live window.")
            return {}
        return {c[0][:16]: float(c[4]) for c in candles}

    def _latest_closed(self, now, lane=None):
        lane = lane or self._l5
        t = now - timedelta(seconds=config.TRACK_FINALIZE_DELAY_SECONDS)
        cur_start = t.replace(minute=t.minute - t.minute % lane.tf, second=0, microsecond=0)
        latest = cur_start - lane.candle
        if latest.date() != now.date():
            return None
        latest = min(latest, lane.last_start(latest))
        first = latest.replace(hour=SESSION_FIRST_CANDLE.hour, minute=SESSION_FIRST_CANDLE.minute)
        return latest if latest >= first else None

    def _pending_rows(self, tf, s) -> bool:
        """A green row of timeframe `tf` whose fail window still covers candle `s` (its lane keeps checking it
        after a switch to another timeframe)."""
        mins = support_logic.fail_window_minutes()
        return any(r.get("tf", CANDLE_MINUTES) == tf and r["state"] == "green" and not r["resolved"]
                   and r["start"] < s and (not mins or s <= r["start"] + timedelta(minutes=mins))
                   for opt in ("CE", "PE") for r in self.support[opt])

    def _schedule(self, client, now, log_fn):
        if any(ln.last_bucket is not None and ln.last_bucket.date() != now.date() for ln in self.lanes.values()):
            for ln in self.lanes.values():
                ln.buckets, ln.last_bucket = {}, None
            self.expiry = None
            self._reset_support()
        for lane in self._run_lanes(now):
            self._schedule_lane(client, now, log_fn, lane)

    def _schedule_lane(self, client, now, log_fn, lane):
        latest = self._latest_closed(now, lane)
        if latest is None:
            return
        first_of_day = latest.replace(hour=SESSION_FIRST_CANDLE.hour, minute=SESSION_FIRST_CANDLE.minute)

        backfill = lane.last_bucket is None
        starts, s = [], (first_of_day if backfill else lane.last_bucket + lane.candle)
        limit = (MAX_BACKFILL_CANDLES if backfill else MAX_CATCHUP_CANDLES) * CANDLE_MINUTES // lane.tf
        while s <= latest and len(starts) < limit:
            starts.append(s)
            s += lane.candle
        if not starts:
            return

        closes = self._nifty_closes(client, log_fn, lane.tf)

        for s in starts:
            nifty_close = closes.get(s.strftime("%Y-%m-%dT%H:%M"))

            window_strikes = market_utils.build_strike_window(nifty_close, self.cfg["strike_interval"]) if nifty_close else list(self.strikes)
            lane.windows[s] = set(window_strikes)
            lane.atm[s] = window_strikes[len(window_strikes) // 2]
            if nifty_close:
                lane.closes[s] = nifty_close

            if s == first_of_day:
                self.first_start = s
            lane.last_bucket = s
            # a candle of a timeframe not in charge gets no rows: its lane only keeps checking that timeframe's
            # rows still inside their fail window (the 5-min lane keeps its windows for BEP Pair cross)
            active = self.tf_at(s + lane.candle) == lane.tf
            if not active and not self._pending_rows(lane.tf, s):
                continue

            strikes_to_scan = window_strikes
            if self._scan_all() or (self.scan_all_csv is None and (self.first_found["CE"] is None
                                                                   or self.first_found["PE"] is None)):
                csv_strikes = bep.csv_strikes(self.name)
                if csv_strikes:
                    strikes_to_scan = sorted(set(window_strikes) | csv_strikes)

            lane.buckets[s] = {"strikes": strikes_to_scan, "expiry": self.expiry, "done": set(), "active": active}

    def _prefetch(self, client, cache, lane=None):
        lane = lane or self._l5
        iks = set()
        for b in lane.buckets.values():
            mapping, _ = market_utils.option_instrument_keys(client, b["expiry"], self.cfg["underlying_key"])
            mapping = mapping or {}
            for strike in b["strikes"]:
                for opt in ("CE", "PE"):
                    ik = mapping.get(strike, {}).get(opt)
                    if ik and (strike, opt) not in b["done"]:
                        iks.add(ik)
        if not iks:
            return

        def fetch(ik):
            candles, _ = client.fetch_intraday_candles(ik, lane.tf)
            return ik, candles or []

        with ThreadPoolExecutor(max_workers=FETCH_WORKERS) as ex:
            for ik, candles in ex.map(fetch, sorted(iks)):
                cache[ik] = candles

    def _process(self, client, now, log_fn) -> bool:
        changed = False
        for lane in sorted(self.lanes.values(), key=lambda ln: -ln.tf):
            cache = {}
            self._prefetch(client, cache, lane)
            if lane.tf == CANDLE_MINUTES:
                self._step_cache = cache           # BEP Pair cross reuses the 5-min candles
            if self._process_lane(client, now, lane, cache):
                changed = True
        return changed

    def _process_lane(self, client, now, lane, cache) -> bool:
        changed = False
        give_up = timedelta(seconds=config.TRACK_GIVE_UP_SECONDS)
        for start in sorted(lane.buckets):
            b = lane.buckets[start]
            end = start + lane.candle
            label = start.strftime("%H:%M")
            mapping, _ = market_utils.option_instrument_keys(client, b["expiry"], self.cfg["underlying_key"])
            mapping = mapping or {}
            
            for strike in b["strikes"]:
                for opt in ("CE", "PE"):
                    leg = (strike, opt)
                    if leg in b["done"]:
                        continue
                    ik = mapping.get(strike, {}).get(opt)
                    if not ik:
                        b["done"].add(leg)
                        continue
                    
                    res = self._evaluate_leg(client, strike, opt, ik, start, label, cache, now, lane,
                                             b.get("active", True))
                    if res:
                        b["done"].add(leg)
                        if res == "changed":
                            changed = True
            
            if len(b["done"]) >= 2 * len(b["strikes"]) or now >= end + give_up:
                for strike in b["strikes"]:                 # legs given up on: their sequence is broken
                    for opt in ("CE", "PE"):
                        if (strike, opt) not in b["done"] and (strike, opt) in lane.leg_states:
                            self._reset_leg_state(strike, opt, lane)
                if start in lane.buckets:
                    del lane.buckets[start]
        return changed

    def _evaluate_leg(self, client, strike, opt, ik, start, label, cache, now, lane=None, active=True):
        lane = lane or self._l5
        start_key = start.strftime("%Y-%m-%dT%H:%M")
        candles = cache.get(ik, [])
        candle = next((c for c in candles if c[0][:16] == start_key), None)

        if candle is None:
            if any(c[0][:16] > start_key for c in candles):
                self._reset_leg_state(strike, opt, lane)  # a missing candle breaks the candle history
                return True
            return False

        level, _src = self.get_bep(client, strike)
        if level is None:
            self._reset_leg_state(strike, opt, lane)
            return True

        o, l, c = float(candle[1]), float(candle[3]), float(candle[4])

        window = lane.windows.get(start)
        if window is None:
            window = set(self.strikes or [])

        if (strike, opt) not in lane.leg_states:
            self._reset_leg_state(strike, opt, lane)
        st = lane.leg_states[(strike, opt)]
        self._seed_history(st, candles, start, lane.candle)

        if active and (not window or strike in window) \
                and support_logic.qualifies(st, level, o, l, c, start, self.first_start, lane.candle):
            cur, atm = self.first_found[opt], lane.atm.get(start)
            if cur is None or (self.first_found_start[opt] == start and atm is not None
                               and abs(strike - atm) < abs(cur - atm)):
                self.first_found[opt] = strike          # first support inside the ATM window; tie -> nearest ATM
                self.first_found_start[opt] = start
                self.first_view = {}

        changed = support_logic.check_failures(self.support[opt], strike, start, c, label, lane.tf)
        # strikes outside the window keep their candle history (support needs the candles before it,
        # user 6 / 7 Dec: only a test of BEP from above counts) but get no row; a timeframe not in charge
        # (decision 59) only checks its rows' fail window
        in_window = self._scan_all() or not window or strike in window
        if support_logic.process_candle(
                st, self.support[opt], strike, opt, level, o, l, c, start, label, self.first_start,
                lambda s, p, a, lb, lv, cl, fl, rule: self._add_support(s, p, a, lb, lv, cl, fl, rule, now, lane),
                allow_row=in_window and active, candle=lane.candle, tf=lane.tf):
            changed = True
        return "changed" if changed else True

    @staticmethod
    def _seed_history(st, candles, start, candle=CANDLE):
        """The leg's two candles before `start` from the day's fetched candles, when its history has a gap
        (a strike that just entered the window, or a restart): support needs them (user, 6 Dec)."""
        prev = st.get("prev")
        if prev is not None and prev["start"] + candle == start:
            return
        by_key = {c[0][:16]: c for c in candles}
        seq = []
        for k in (2, 1):
            s = start - k * candle
            c = by_key.get(s.strftime("%Y-%m-%dT%H:%M"))
            seq.append({"start": s, "o": float(c[1]), "l": float(c[3]), "c": float(c[4])} if c else None)
        st["prev2"], st["prev"] = seq

    def _add_support(self, strike, opt, start, label, level, close, fail_low, rule, now, lane=None):
        lane = lane or self._l5
        self._support_seq += 1
        # alert (and a \u2b50 row) for the first support of a strike, and again once every earlier row on it failed
        is_first = not any(r["strike"] == strike and r["state"] == "green" for r in self.support[opt])
        nth = 1 + sum(1 for r in self.support[opt] if r["strike"] == strike)      # its support number today
        row = {
            "id": self._support_seq, "strike": strike, "opt": opt, "bep": level,
            "time": label, "start": start, "fail_time": None, "state": "green", "ltp": close,
            "resolved": False, "active_flush_low": fail_low, "rule": rule, "close": close, "star": is_first,
            "tf": lane.tf,
        }
        self.support[opt].append(row)
        # only a strike's 1st and 2nd support of the day alert (and reach Order Management); the 3rd and later
        # don't (user, 30 Nov). The board's star mark is unchanged.
        if nth <= 2:
            self._queue_support_alert(row, start, now, nth, lane)

    def star_window(self, start, lane=None) -> set:
        """Strikes whose first support gets a ⭐ Order Management card: that candle's ATM +- the Setup
        "⭐ cards: strikes each side of ATM" (star_window, 4), wider than the board's own window (user, 30 Nov).
        Without the candle's ATM: the board's window."""
        lane = lane or self._l5
        atm = lane.atm.get(start)
        if atm is None:
            return lane.windows.get(start) or set(self.strikes or [])
        n = int(config.AUTO_ORDER.get(self.name, {}).get("star_window", 4) or 0)
        step = self.cfg["strike_interval"]
        return {atm + i * step for i in range(-n, n + 1)}

    def _queue_support_alert(self, row, start, now, nth=1, lane=None):
        if self.replay:
            return
        lane = lane or self._l5
        try:
            key = (start.strftime("%Y-%m-%d"), row["strike"], row["opt"], row["time"], lane.tf)
            age = now - (start + lane.candle)
            if not (timedelta(seconds=-30) <= age <= NOTIFY_MAX_AGE):
                return
            if not market_utils.is_market_open(now):
                return
            if key not in self._notified:
                self._notified.add(key)
                window = self.star_window(start, lane)
                self.new_support.append({"tf": lane.tf,
                    "index": self.name, "strike": row["strike"], "opt": row["opt"], "bep": row["bep"], "close": row["ltp"],
                    "time": row["time"], "rule": row["rule"], "day": start.strftime("%Y-%m-%d"),
                    "in_window": row["strike"] in window, "nth": nth,
                })
        except Exception:
            pass

    # ------------------------------------------------------------------ BEP Pair cross (pair_cross.py)
    def _cross_step(self, client, now, log_fn) -> bool:
        """Runs the pair-cross check on every closed candle not yet processed (in time order). Candles come
        from this step's board cache; a leg missing from it is fetched once. Returns True if the table changed."""
        latest = self._latest_closed(now)
        if latest is None:
            return False
        first = latest.replace(hour=SESSION_FIRST_CANDLE.hour, minute=SESSION_FIRST_CANDLE.minute)
        s = first if self.cross.last_start is None else self.cross.last_start + CANDLE
        if s > latest:
            return False
        mapping, _ = market_utils.option_instrument_keys(client, self.expiry, self.cfg["underlying_key"])
        mapping = mapping or {}
        cache = self._step_cache
        give_up = timedelta(seconds=config.TRACK_GIVE_UP_SECONDS)
        changed = False
        while s <= latest:
            if s not in self.candle_windows:            # NIFTY close / window of this candle not scheduled yet
                break
            atm = self.candle_atm.get(s)
            legs = self.cross.needed_legs(atm)
            iks = {leg: mapping.get(leg[0], {}).get(leg[1]) for leg in legs}
            missing = [ik for ik in iks.values() if ik and ik not in cache]
            if missing:
                def fetch(ik):
                    candles, _ = client.fetch_intraday_candles(ik, CANDLE_MINUTES)
                    return ik, candles or []
                with ThreadPoolExecutor(max_workers=FETCH_WORKERS) as ex:
                    for ik, candles in ex.map(fetch, missing):
                        cache[ik] = candles
            key = s.strftime("%Y-%m-%dT%H:%M")
            waiting = any(ik and not any(c[0][:16] >= key for c in cache.get(ik, [])) for ik in iks.values())
            if waiting and now < s + CANDLE + give_up:
                break                                   # a needed candle has not arrived yet: try next scan

            def candle_of(strike, opt, start, mapping=mapping, cache=cache):
                ik = mapping.get(strike, {}).get(opt)
                k = start.strftime("%Y-%m-%dT%H:%M")
                c = next((c for c in cache.get(ik, []) if c[0][:16] == k), None) if ik else None
                if c is None and ik and ik not in cache:
                    candles, _ = client.fetch_intraday_candles(ik, CANDLE_MINUTES)
                    cache[ik] = candles or []
                    c = next((c for c in cache[ik] if c[0][:16] == k), None)
                return (float(c[1]), float(c[2]), float(c[3]), float(c[4])) if c else None

            def bep_of(strike):
                return self.get_bep(client, strike)[0]

            before = [(r["id"], r["status"], r["n"]) for r in self.cross.rows]
            new = self.cross.process(s, atm, self.nifty_close.get(s), candle_of, bep_of)
            if new or before != [(r["id"], r["status"], r["n"]) for r in self.cross.rows]:
                changed = True
            for r in new:
                age = now - (s + CANDLE)
                if not self.replay and timedelta(seconds=-30) <= age <= NOTIFY_MAX_AGE \
                        and market_utils.is_market_open(now):
                    self.new_cross.append(dict(r))
            s += CANDLE
        return changed

    def explain_cross(self, ce_strike: int, pe_strike: int, hhmm: str) -> list:
        """BEP Pair cross "Why no row?": checks one CE / PE pair on one candle (start time HH:MM) of the day
        this monitor shows (today, or the replayed day). Returns [(ok, text)] (see PairCross.explain)."""
        client = self._client
        if client is None or not self.candle_windows:
            return [(False, "No candles scanned yet (not connected, market not open yet, or no replay).")]
        try:
            h, m = (int(x) for x in hhmm.strip().split(":"))
        except (ValueError, AttributeError):
            return [(False, "Enter the candle time as HH:MM, e.g. 09:40.")]
        if m % CANDLE_MINUTES or not (SESSION_FIRST_CANDLE <= dtime(h, m) <= SESSION_LAST_CANDLE):
            return [(False, f"Use a 5-min candle start between 09:15 and 15:25 (e.g. 09:40), not {hhmm}.")]
        start = min(self.candle_windows).replace(hour=h, minute=m)
        if start not in self.candle_windows:
            return [(False, f"The {hhmm} candle has not been scanned yet.")]
        mapping, _ = market_utils.option_instrument_keys(client, self.expiry, self.cfg["underlying_key"])
        mapping, cache = mapping or {}, {}

        def candle_of(strike, opt, st):
            ik = mapping.get(strike, {}).get(opt)
            if not ik:
                return None
            if ik not in cache:
                cache[ik] = self._step_cache.get(ik) or client.fetch_intraday_candles(ik, CANDLE_MINUTES)[0] or []
            k = st.strftime("%Y-%m-%dT%H:%M")
            c = next((c for c in cache[ik] if c[0][:16] == k), None)
            return (float(c[1]), float(c[2]), float(c[3]), float(c[4])) if c else None

        return self.cross.explain(int(ce_strike), int(pe_strike), start, self.candle_atm.get(start),
                                  self.nifty_close.get(start), candle_of, lambda k: self.get_bep(client, k)[0])

    def pop_cross_signals(self) -> list:
        out, self.new_cross = self.new_cross, []
        return out

    def pop_support_alerts(self) -> list:
        out, self.new_support = self.new_support, []
        return out

    def board_view(self) -> dict:
        out = {}
        for opt in ("CE", "PE"):
            evs = self.support[opt]
            evs = sorted(
                evs, 
                key=lambda e: (
                    -datetime.strptime(e["time"], "%H:%M").time().hour * 60 - datetime.strptime(e["time"], "%H:%M").time().minute,
                    e["strike"]
                ) if e.get("time") else 0
            )
            first_id = {}
            for e in self.support[opt]:
                cur = first_id.get(e["strike"])
                if cur is None or (e["start"], e["id"]) < cur[0]:
                    first_id[e["strike"]] = ((e["start"], e["id"]), e["id"])
            out[opt] = [{
                "id": str(e["id"]), "strike": str(e["strike"]),
                "first": e.get("star", first_id[e["strike"]][1] == e["id"]), "ltp": f"{e['ltp']:.2f}" if e.get("ltp") else "--",
                "bep": f"{e['bep']:.2f}",
                "time": f"{e['time']} → {e['fail_time']}" if e['state'] == 'red' and e.get('fail_time') else e['time'],
                "kind": e["state"], "tf": f"{e.get('tf', CANDLE_MINUTES)}m",
            } for e in evs]
        return out

    def export_rows(self) -> list:
        first = {}
        for opt in ("CE", "PE"):
            for e in self.support[opt]:
                k = (opt, e["strike"])
                if k not in first or (e["start"], e["id"]) < first[k]:
                    first[k] = (e["start"], e["id"])
        rows = []
        for opt in ("CE", "PE"):
            for e in self.support[opt]:
                failed = e["state"] == "red"
                rows.append({
                    "_sort": (e["start"], 0 if opt == "CE" else 1, e["strike"]),
                    "index": self.name, "opt": opt, "strike": e["strike"],
                    "first": "Yes" if e.get("star", first[(opt, e["strike"])] == (e["start"], e["id"])) else "",
                    "bep": round(e["bep"], 2), "time": e["time"], "tf": f"{e.get('tf', CANDLE_MINUTES)}m",
                    "setup": "Failed breakdown" if e.get("rule") == 1 else "Touch and go",
                    "fail_level": round(e["active_flush_low"], 2) if e.get("active_flush_low") is not None else "",
                    "status": "Failed" if failed else "Held",
                    "fail_time": e.get("fail_time") or "" if failed else "",
                    "fail_close": round(e["fail_close"], 2) if failed and e.get("fail_close") is not None else "",
                    "ltp": round(e["ltp"], 2) if e.get("ltp") else "",
                })
        rows.sort(key=lambda r: r["_sort"])
        for r in rows:
            del r["_sort"]
        return rows

    def _card_strikes(self) -> set:
        s = set()
        for found in self.first_found.values():
            if found:
                s.add(found)
        s |= {v["strike"] for v in self.latest_view.values() if v}
        return s

    def _update_first(self, client, refresh, log_fn) -> bool:
        if not refresh and self.first_view:
            return False
            
        mapping, _ = market_utils.option_instrument_keys(client, self.expiry, self.cfg["underlying_key"])
        mapping = mapping or {}
        view = {}
        for opt in ("CE", "PE"):
            found = self.first_found[opt]
            if not found:
                view[opt] = None
                continue

            strike = found
            level, _ = self.get_bep(client, strike)
            ltp = (self.quotes.get(strike) or {}).get(opt)
            if ltp is None:
                ik = mapping.get(strike, {}).get(opt)
                if ik:
                    ltp_map, _ = client.fetch_ltp([ik])
                    ltp = (ltp_map or {}).get(ik)
            view[opt] = {"strike": strike, "bep": level, "ltp": ltp}
        
        self.first_view = view
        return True

    def _latest_event(self, opt):
        evs = self.support[opt]
        if not evs:
            return None
        newest_time_str = max(e["time"] for e in evs)
        newest_events = [e for e in evs if e["time"] == newest_time_str]
        return min(newest_events, key=lambda e: e["strike"])

    def _update_latest(self, client, refresh, log_fn) -> bool:
        events = {opt: self._latest_event(opt) for opt in ("CE", "PE")}
        sig = {opt: (e["id"], e["state"]) if e else None for opt, e in events.items()}
        if sig == self._latest_sig and not refresh and self.latest_view:
            return False
        mapping, _ = market_utils.option_instrument_keys(client, self.expiry, self.cfg["underlying_key"])
        mapping = mapping or {}
        view = {}
        for opt, e in events.items():
            if e is None:
                view[opt] = None
                continue
            ltp = (self.quotes.get(e["strike"]) or {}).get(opt)
            if ltp is None:
                ik = mapping.get(e["strike"], {}).get(opt)
                if ik:
                    ltp_map, _ = client.fetch_ltp([ik])
                    ltp = (ltp_map or {}).get(ik)
            view[opt] = {"strike": e["strike"], "bep": e["bep"], "ltp": ltp, "state": e["state"]}
        self.latest_view = view
        self._latest_sig = sig
        return True