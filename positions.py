"""
positions.py - broker-held positions (BEP Upstox PR 3).

One position = one entry order of the app (09:15 order, Same strike / Pair / BEP Support / Manual cards). Its
state is a plain dict ("bk", saved as JSON in the orders file), so it survives a restart. Every 2 s the engine
calls PositionManager.tick, which reads the broker's order book once and moves each position on:

  entry  MARKET BUY (tag BEP-...) -> filled (avg price, quantity)
  SL     right after the fill: an SL-M SELL at the exchange (CLAUDE.md BEP Upstox decision 1). Its trigger:
         LTP rule = the value, POINT rule = fill - points, CANDLE SL = a safety SL-M at level - points (Setup, 3 Dec).
         If placing it fails it is retried (SL_TRIES); after the first SL-M failure the next try is an SL limit
         (trigger, limit = trigger - gap). After SL_TRIES failures: alert "NO SL" (the user decides).
  trail  decision 4's rule (high >= entry + trigger -> SL = high - gap in steps of point, never down): the app
         MODIFIES the SL order's trigger, at most once per MODIFY_EVERY seconds.
  exit   target (LTP / POINT on the live LTP), a CANDLE rule (engine), the Pair opponent, a manual square-off or
         the exit time (Setup, 15:20; a Delivery position only on its expiry day, decision 77): the SL order is MODIFIED to MARKET (one sell order, no double sell / short). No SL order: a
         MARKET SELL. The SL order filling on its own = exit "SL" / "Trailing SL".
  partial  "Partial exit" (user, 26 Nov): sell X of the open units at MARKET. The exchange SL's quantity is
         lowered to what stays FIRST (so it can never sell more than is held), then the SELL goes out. Each
         filled part is kept in st["parts"]; held() = filled - sold in parts. Target / trail / SL / the final exit
         then act on held() only.

NO REPLY (user, 1 Dec, decision 40): an order whose reply timed out (OrderResult.uncertain) MAY be at the
exchange. Nothing is sent again for it: st["unsure"] remembers what it was, and each tick looks for an order with
the position's tag, the same side and an ID this position never had (st["ids"]) in the order book. Found -> the
position carries on with it; missing from UNSURE_MISSES readable books -> it was not placed (a BUY: the card
fails; an SL / SELL: tried again). No readable book for UNSURE_ALERT_SEC -> one alert.
Rejected / cancelled SL and exit orders count as tries (NO SL / EXIT FAILED alerts); a SELL (exit, SL or partial)
that filled in part before it was cancelled counts that part as sold. An exit that cancelled the SL and then had
its SELL refused puts the SL back at once and keeps trying (every EXIT_RETRY_EVERY s after EXIT_TRIES).

Brokers without an order book or status call (the Upstox sandbox) are "assumed": the entry counts as filled at
the LTP when sent, an exit as filled at the LTP once its modify / sell was accepted, and the SL as hit when the
LTP falls to its trigger. The paper broker (Dry run) is moved on with the LTP and loses its orders on a restart;
a lost entry counts as filled at its saved price and a lost SL order is placed again.

No NiceGUI here: the engine runs tick() on a worker thread and applies the returned events.
"""
import time

from brokers import base as bk

SL_TRIES = 3              # attempts to place the exchange SL after a fill, then "NO SL"
EXIT_TRIES = 3            # attempts to get an exit order accepted, then an alert (and slower retries)
EXIT_RETRY_EVERY = 10.0   # seconds between exit tries after EXIT_TRIES (it never gives up while the position is held)
UNSURE_MISSES = 2         # readable order books without the timed-out order before it counts as not placed
UNSURE_ALERT_SEC = 10.0   # no readable order book for this long while an order is unsure -> one alert
EXT_CHECK_SEC = 30.0      # Live: the account's net positions are read at least this often while positions are open
EXT_NEW_SEC = 60.0        # ... and every round for this long after a SELL that is not the app's shows in the book
EXT_REASON = "Closed in Upstox"   # exit reason of an order closed outside the app (decision 71)
APP_TAG = "BEP-"          # every order this app sends carries a tag starting with this
SL_MOD_ALERT = "SL MODIFY FAILED"   # chip / alert when the exchange keeps refusing an SL modify (user, 26 Nov)
MODIFY_EVERY = 2.0        # seconds between two trailing modifies of one SL order
DEFAULT_SL_GAP = 5.0      # SL limit = trigger - this (config.AUTO_ORDER_SL_LIMIT_GAP; the state keeps "sl_limit")


def new_state(mode: str, tag: str, ik: str, units: int, plan: dict, ref_price, kind: str = "",
              etype: str = bk.MARKET, eprice: float = 0.0, etrig: float = 0.0, product: str = bk.INTRADAY) -> dict:
    """plan = {"sl": {"type": "LTP"|"POINT", "value"} | None, "max_sl": points | None,
               "c_lvl": the CANDLE SL level (the exchange safety SL-M = c_lvl - max_sl, 3 Dec; c_gap unused),
               "c_safe": True once the plan uses the 3 Dec safety rule (older plans are moved down once),
               "tgt": {"type": "LTP"|"POINT", "value"} | None, "trail": {"trigger", "gap", "step"} | None}
    etype = the entry order: MARKET, LIMIT (eprice) or SL = stop-limit BUY (etrig -> limit eprice), PR 4."""
    return {"mode": mode, "tag": tag, "ik": ik, "units": int(units), "plan": plan, "ref": ref_price, "kind": kind,
            "product": product if product == bk.DELIVERY else bk.INTRADAY,
            "etype": etype, "eprice": float(eprice or 0), "etrig": float(etrig or 0), "triggered": False,
            "cancel_req": "", "cancel_sent": 0, "sl_qty": 0,
            "entry_id": "", "entry_st": "", "fill": None, "fill_qty": 0, "fill_time": "",
            "sl_id": "", "sl_st": "", "sl_trg": None, "sl_first": None, "sl_kind": bk.SLM, "sl_tries": 0,
            "sl_reset": False, "high": None, "trail_at": 0.0,
            "exit_req": "", "exit_req_time": "", "exit_id": "", "exit_how": "", "exit_tries": 0,
            "exit": None, "exit_time": "", "exit_reason": "", "closed": "", "alert": "",
            "parts": [], "out_qty": 0, "part_req": None, "part_id": "", "part_tries": 0, "sl_mod_fails": 0,
            "ids": [], "unsure": None, "exit_at": 0.0}


def product(st) -> str:
    """The position's Upstox product: INTRADAY (default, older states) or DELIVERY (decision 77). Every order of the
    position (entry, SL, exits, partial) goes with it, so Upstox closes the right position."""
    return bk.DELIVERY if (st or {}).get("product") == bk.DELIVERY else bk.INTRADAY


def eod_due(st, eod) -> bool:
    """The exit time closes this position: every Intraday one; a Delivery one only on its option's expiry day
    (st["exp_today"], set by the engine each round), otherwise it is held overnight (decision 77)."""
    return bool(eod) and (product(st) != bk.DELIVERY or bool(st.get("exp_today")))


def carry_reset(st) -> dict:
    """A Delivery position carried to a new day (decision 77): yesterday's exchange SL was a day order (gone at
    the close) and yesterday's order IDs are not in today's order book. The SL is placed again on the next round at
    the last level (sl_trg is kept, the rule never moves it down); no order is pending."""
    st.update(sl_id="", sl_st="", sl_tries=0, sl_kind=bk.SLM, sl_qty=0, sl_reset=False, sl_mod_fails=0, trail_at=0.0,
              exit_id="", exit_how="", exit_tries=0, exit_req="", exit_req_time="", exit_at=0.0,
              part_req=None, part_id="", part_tries=0, unsure=None, cancel_req="", cancel_sent=0, alert="")
    if st.get("entry_st") not in bk.FINAL:
        st["entry_st"] = bk.COMPLETE                      # the filled part is held; the rest expired at the close
    if st.get("fill_qty"):
        st["units"] = int(st["fill_qty"])
    return st


def known_ids(st) -> set:
    """Every order ID this position has had (saved in st["ids"]; older states: the IDs it still holds)."""
    ids = set(st.get("ids") or [])
    ids.update(x for x in (st.get("entry_id"), st.get("sl_id"), st.get("exit_id"), st.get("part_id")) if x)
    return ids


def _track(st, oid):
    if oid:
        ids = st.setdefault("ids", [])
        if oid not in ids:
            ids.append(oid)


def held(st) -> int:
    """Units still held: filled minus the units sold by partial exits."""
    if not st:
        return 0
    return max(0, int(st.get("fill_qty") or 0) - int(st.get("out_qty") or 0))


def parts_pnl(st) -> float:
    """Realized P&L of the partial exits (price - fill) x units."""
    fill = (st or {}).get("fill")
    if fill is None:
        return 0.0
    return round(sum((float(p["price"]) - fill) * int(p["qty"]) for p in st.get("parts") or []), 2)


def avg_exit(st):
    """Average exit price over the whole filled quantity (parts + the final exit); None until closed."""
    if not st or st.get("exit") is None or not st.get("fill_qty"):
        return None if not st else st.get("exit")
    sold = sum(float(p["price"]) * int(p["qty"]) for p in st.get("parts") or [])
    return round((sold + float(st["exit"]) * held(st)) / int(st["fill_qty"]), 2)


def sl_trigger(plan: dict, fill):
    """The exchange SL trigger for a fill (None = no SL order)."""
    if fill is None:
        return None
    sl = plan.get("sl")
    if sl and sl.get("value") is not None:
        v = float(sl["value"])
        trg = v if sl.get("type") == "LTP" else fill - v
    elif plan.get("c_lvl") is not None:
        # CANDLE SL in charge (user, 3 Dec): the app exits on the candle close; the exchange holds only a far
        # SAFETY SL-M at the level - max_sl (a crash inside the candle / the app down). An SL-M AT the level
        # (2 Dec) fired on the price before the close. No max_sl (Setup switch OFF) = no exchange SL.
        if not plan.get("max_sl"):
            return None
        trg = float(plan["c_lvl"]) - float(plan["max_sl"])
    elif plan.get("max_sl"):
        trg = fill - float(plan["max_sl"])
    elif plan.get("floor"):                               # trailing SL in charge: the SL it took over (user, 1 Dec)
        trg = float(plan["floor"])
    else:
        return None
    return bk.round_tick(trg) if trg > 0 else None


def sl_reason(st) -> str:
    """Exit reason when the exchange SL fills (user, 3 Dec: an SL raised by hand read "Trailing SL" with the trail
    OFF): "Trailing SL" only when the trail set the trigger, "Safety SL" for the CANDLE SL's safety SL-M, else "SL"."""
    by = st.get("sl_by")
    if by == "trail":
        return "Trailing SL"
    if by is None:                                        # older states: the trail moved it above the first SL
        plan = st.get("plan") or {}
        if plan.get("trail") and st.get("sl_first") is not None and (st.get("sl_trg") or 0) > st["sl_first"] + 1e-9:
            return "Trailing SL"
    plan = st.get("plan") or {}
    if by != "trail" and (plan.get("c_lvl") is not None or plan.get("c_ref")) and not plan.get("sl"):
        return "Safety SL"
    return "SL"


def target_level(plan: dict, fill):
    tgt = plan.get("tgt")
    if fill is None or not tgt or tgt.get("value") is None:
        return None
    v = float(tgt["value"])
    return round(v if tgt.get("type") == "LTP" else fill + v, 2)


def trail_level(trail: dict, entry, high):
    """Decision 4: None until the high reaches entry + trigger; then entry + whole steps of (high - gap - entry)."""
    if not trail or entry is None or high is None or high < entry + float(trail["trigger"]):
        return None
    step = float(trail.get("step") or 1)
    return bk.round_tick(entry + int((high - float(trail["gap"]) - entry) // step) * step)


def exit_due(st, ltp, paper=False) -> bool:
    """True when the live LTP alone already asks for an action of the next tick (user, 1 Dec: the live feed
    runs that tick at once instead of up to 2 s later): an app exit (target, trailing SL, SL through, as in step
    4 of _step), or in Dry run (paper) an exchange SL / Limit / Stop-limit order that this LTP fills."""
    if not st or st.get("closed") or ltp is None:
        return False
    ltp = float(ltp)
    if entry_open(st):
        if not paper or st.get("fill") is not None:
            return False
        et = st.get("etype", bk.MARKET)
        if et == bk.LIMIT:
            return ltp <= float(st.get("eprice") or 0)
        if et == bk.SL:
            return ltp >= float(st.get("etrig") or 0) if not st.get("triggered") else ltp <= float(st.get("eprice") or 0)
        return False
    if not is_open(st) or st.get("exit_req") or st.get("exit_id") or st.get("part_req") or st.get("part_id"):
        return False
    plan, fill = st.get("plan") or {}, st["fill"]
    tl = target_level(plan, fill)
    if tl is not None and ltp >= tl:
        return True
    lvl = trail_level(plan.get("trail"), fill, max(st.get("high") or fill, ltp))
    if lvl is not None and ltp <= lvl and (st.get("sl_trg") or 0) < lvl - 1e-9:
        return True
    trg = sl_trigger(plan, fill)
    if trg is not None and ltp <= trg and (not st.get("sl_id") or (st.get("sl_trg") or 0) < trg - 1e-9):
        return True
    if sl_limit_passed(st, ltp):
        return True
    return bool(paper and st.get("sl_id") and st.get("sl_trg") is not None and ltp <= st["sl_trg"])


def sl_limit_passed(st, ltp, gap: float = None) -> bool:
    """The exchange SL is an SL LIMIT (the fallback after an SL-M refusal) and the LTP is already below its limit
    price: it may never fill, so the app exits (user, 1 Dec)."""
    if not st or ltp is None or not st.get("sl_id") or st.get("sl_kind") != bk.SL or st.get("sl_trg") is None:
        return False
    lim = st.get("sl_limit")
    if lim is None:
        lim = bk.round_tick(st["sl_trg"] - (DEFAULT_SL_GAP if gap is None else gap))
    return float(ltp) < float(lim) - 1e-9


def entry_open(st) -> bool:
    """The entry order can still (partly) fill: sent, not complete / cancelled / rejected."""
    return bool(st) and bool(st.get("entry_id")) and not st.get("closed") and st.get("entry_st") not in bk.FINAL


def entry_view(st):
    """The Entry box of a card at every stage (user, 3 Dec: the typed limit price vanished between ⚡ and the
    fill): {"main": big text or None, "sub": small line, "waiting": bool, "filled": bool}. None without a state."""
    if not st:
        return None
    et = st.get("etype") or bk.MARKET
    ep, tg = float(st.get("eprice") or 0), float(st.get("etrig") or 0)
    asked = (f"stop {tg:.2f} \u2192 limit {ep:.2f}" if et == bk.SL and tg else
             f"limit {ep:.2f}" if et in (bk.LIMIT, bk.SL) and ep else "market")
    fill, fq, units = st.get("fill"), int(st.get("fill_qty") or 0), int(st.get("units") or 0)
    if fill is None:
        if et == bk.SL and tg:
            main = f"{tg:.2f} \u2192 {ep:.2f}"
        elif et == bk.LIMIT and ep:
            main = f"{ep:.2f}"
        else:
            main = None
        kind = {bk.SL: "Stop-limit", bk.LIMIT: "Limit"}.get(et, "Market")
        if entry_open(st):
            sub = (f"Stop-limit \u00b7 waiting for LTP \u2265 {tg:.2f}" if et == bk.SL and tg and not st.get("triggered")
                   else f"{kind} \u00b7 waiting for the fill")
            return {"main": main, "sub": sub, "waiting": True, "filled": False}
        return {"main": main, "sub": f"{kind} \u00b7 not filled", "waiting": False, "filled": False}
    if entry_open(st) and units and fq < units:
        sub = f"{fq} of {units} filled \u00b7 {asked}"
    else:
        sub = asked
    return {"main": f"{float(fill):.2f}", "sub": sub, "waiting": False, "filled": True}


def entry_text(st) -> str:
    """Chip text of an unfilled / partly filled Limit or Stop-limit entry ('' for a market entry)."""
    et = st.get("etype", bk.MARKET)
    if et == bk.MARKET or not entry_open(st):
        return ""
    if st.get("fill") is not None:
        return f"FILLED {st['fill_qty']} @ {st['fill']:.2f} · PARTIAL"
    if st.get("cancel_req"):
        return "CANCELLING"
    if et == bk.SL and not st.get("triggered"):
        return f"STOP @ {st['etrig']:.2f} → LIMIT {st['eprice']:.2f}"
    return f"LIMIT OPEN @ {st['eprice']:.2f}"


def is_open(st) -> bool:
    return bool(st) and st.get("fill") is not None and not st.get("closed")


def summary(st) -> str:
    """Short text for the card / Order Details, e.g. 'SL-M 135.00 at the exchange'."""
    if not st:
        return ""
    if st.get("closed"):
        return st.get("exit_reason") or st["closed"]
    if st.get("fill") is None:
        return "entry " + (st.get("entry_st") or "sending").lower().replace("_", " ")
    if st.get("exit_req"):
        return f"exiting · {st['exit_req']}"
    if st.get("part_req"):
        return f"partial exit · selling {st['part_req']['qty']}"
    if st.get("unsure"):
        return f"no reply for the {st['unsure']['what']} order: checking the order book"
    if st.get("alert"):
        return st["alert"]
    if st.get("sl_id") and st.get("sl_trg") is not None:
        return f"{st.get('sl_kind', bk.SLM)} {st['sl_trg']:.2f} at the exchange"
    return "no exchange SL"


class PositionManager:
    def __init__(self, broker, sl_limit_gap: float = 5.0, clock=time.time):
        self.broker = broker
        self.gap = float(sl_limit_gap)
        self.clock = clock
        caps = broker.capabilities
        self.assumed = bk.CAP_ORDER_BOOK not in caps and bk.CAP_STATUS not in caps
        self.paper = broker.mode == "dry"

    # ------------------------------------------------------------------ actions called by the engine
    def place_entry(self, st: dict, req: bk.OrderRequest, now_text: str) -> bk.OrderResult:
        res = self.broker.place(req)
        if res.ok and not res.order_id:                   # accepted without an order ID: treat as no reply
            res = bk.OrderResult(False, message="Upstox answered without an order ID", raw=res.raw, sent=res.sent,
                                 uncertain=True)
        if res.ok:
            st["entry_id"], st["entry_st"] = res.order_id, bk.SENT
            _track(st, res.order_id)
            if self.assumed and st.get("etype", bk.MARKET) == bk.MARKET:
                self._filled(st, req.ref_price, req.quantity, now_text, [])
        elif res.uncertain and not self.assumed:
            st["entry_st"] = "UNSURE"                     # may be at the exchange: look for it, never send again
            self._unsure(st, "entry", req)
        else:
            st["entry_st"], st["closed"] = bk.REJECTED, "entry not placed"
        return res

    def _unsure(self, st, what, req, **extra):
        st["unsure"] = {"what": what, "side": req.side, "otype": req.order_type, "qty": int(req.quantity),
                        "since": self.clock(), "misses": 0, "alerted": False, **extra}

    def _placed(self, st, res):
        """A place answer: ok with an ID, or (no reply) remembered as unsure. Returns "ok" / "unsure" / "failed"."""
        if res.ok and res.order_id:
            _track(st, res.order_id)
            return "ok"
        if (res.uncertain or res.ok) and not self.assumed:
            return "unsure"
        return "failed"

    @staticmethod
    def request_exit(st: dict, reason: str, now_text: str) -> bool:
        """Marks an exit (done on the next tick). Before a fill it cancels the entry instead."""
        if not st or st.get("closed") or st.get("exit_req"):
            return False
        st["exit_req"], st["exit_req_time"] = reason, now_text
        return True

    @staticmethod
    def request_partial(st: dict, units: int, now_text: str) -> str:
        """Asks to sell `units` of the open position now (next tick). Returns "" or why it can't."""
        units = int(units or 0)
        if not is_open(st):
            return "the position is not open"
        if st.get("exit_req"):
            return f"an exit is already running ({st['exit_req']})"
        if st.get("part_req") or st.get("part_id"):
            return "a partial exit is already running"
        if entry_open(st):
            return "the entry is still (partly) open at the exchange - cancel the rest first"
        if units <= 0 or units >= held(st):
            return f"choose fewer units than are held ({held(st)}); use Square off to close all"
        st.update(part_req={"qty": units, "time": now_text}, part_tries=0)
        return ""

    @staticmethod
    def request_cancel(st: dict, reason: str) -> bool:
        """Cancels the unfilled entry (or the unfilled rest of a partly filled limit); a filled part stays,
        protected by its exchange SL."""
        if not entry_open(st) or st.get("cancel_req"):
            return False
        st["cancel_req"] = reason
        return True

    @staticmethod
    def reset_sl(st: dict):
        """The SL rule was changed after placing: the next tick moves (or places) the exchange SL."""
        st["sl_reset"] = True

    # ------------------------------------------------------------------ the 2 s step
    def tick(self, items: list, now_text: str, eod: bool = False, ticks: dict = None, ext: dict = None,
             app_ids=None) -> list:
        """items = [(key, st, instrument_key, ltp)]. Returns events: {"key", "kind", ...} with kind
        fill / exit / failed / alert / log. ticks = {instrument_key: [(ltt ms, ltp)]}: Dry run only, every
        live-feed trade since the last round, played into the paper broker before the 2 s LTP (decision 38).
        ext = the engine's dict that keeps the closed-outside check's timers between rounds; app_ids = every
        order ID of today's app orders (decision 71)."""
        events = []
        self.ext = ext if ext is not None else {}
        self.items = items
        self._net, self._net_read = None, False
        self.app_ids = set(app_ids or ())
        for _k, _st, _ik, _l in items:
            self.app_ids |= known_ids(_st)
        if self.paper:
            done = set()
            for _k, _st, ik, ltp in items:
                if ik and ik not in done:
                    done.add(ik)
                    for ltt, p in (ticks or {}).get(ik, ()):
                        self.broker.on_ltp(ik, p, at_ms=ltt)
                if ik and ltp is not None:
                    self.broker.on_ltp(ik, ltp)
        book = self._book(items)
        self.book = book
        self._now_text = now_text
        if self._ext_on():
            try:
                if self._ext_due(book):
                    self._reconcile(book, now_text, events)
            except Exception as ex:                       # never stop the positions over this check
                events.append({"key": None, "kind": "log", "text": f"closed-outside check error: {ex}"})
        for key, st, ik, ltp in items:
            if st.get("closed"):
                continue
            try:
                self._step(key, st, ltp, book, now_text, eod, events)
            except Exception as ex:                       # one bad position must not stop the others
                events.append({"key": key, "kind": "log", "text": f"position error: {ex}"})
        return events

    def _book(self, items):
        self.full_book = False                            # True = the whole order book (finds unknown orders too)
        if self.assumed:
            return {}
        caps = self.broker.capabilities
        if bk.CAP_ORDER_BOOK in caps:
            rows = self.broker.order_book()
            if rows is not None:
                self.full_book = True
                return {s.order_id: s for s in rows}
        out = {}
        if bk.CAP_STATUS in caps:
            for _k, st, _ik, _l in items:
                for oid in (st.get("entry_id"), st.get("sl_id"), st.get("exit_id")):
                    if oid and oid not in out:
                        out[oid] = self.broker.status(oid)
        return out

    def _look(self, book, oid):
        """(OrderStatus or None, lost). lost = the paper broker forgot it (restart)."""
        if not oid:
            return None, False
        s = book.get(oid)
        if s is not None and s.status != bk.UNKNOWN:
            return s, False
        return None, self.paper

    @staticmethod
    def _ev(events, key, kind, **kw):
        events.append({"key": key, "kind": kind, **kw})

    def _filled(self, st, price, qty, now_text, events, key=None):
        st.update(fill=round(float(price), 2), fill_qty=int(qty), fill_time=now_text, entry_st=bk.COMPLETE,
                  high=round(float(price), 2))
        st["sl_trg"] = None
        self._ev(events, key, "fill", price=st["fill"], qty=st["fill_qty"], time=now_text)

    def _fill_update(self, st, price, qty, now_text, events, key):
        if st.get("fill") is None:
            status = st.get("entry_st")
            self._filled(st, price, qty, now_text, events, key)
            st["entry_st"] = status                       # a partly filled limit keeps watching for the rest
            return
        st.update(fill=round(float(price), 2), fill_qty=int(qty))
        self._ev(events, key, "fill", price=st["fill"], qty=st["fill_qty"], time=now_text)

    def _entry_req(self, st):
        et = st.get("etype", bk.MARKET)
        return bk.OrderRequest(self._ik(st), bk.BUY, int(st["units"]), et,
                               price=st.get("eprice") or 0.0, trigger_price=st.get("etrig") or 0.0, tag=st["tag"],
                               ref_price=None, product=product(st))

    def _assume_entry(self, st, ltp, now_text, events, key):
        """Sandbox (no order status): a Limit fills once LTP <= price; a Stop-limit triggers at LTP >= trigger,
        then fills once LTP <= the limit (like the exchange)."""
        et = st.get("etype", bk.MARKET)
        if et == bk.SL and not st.get("triggered"):
            if ltp < st["etrig"]:
                return
            st["triggered"] = True
        if et in (bk.LIMIT, bk.SL) and ltp <= st["eprice"]:
            self._filled(st, min(st["eprice"], ltp), st["units"], now_text, events, key)
            st["entry_st"] = bk.COMPLETE

    def _closed(self, st, price, reason, now_text, events, key):
        st.update(exit=round(float(price), 2) if price is not None else None, exit_time=now_text,
                  exit_reason=reason, closed=reason, alert="")
        self._ev(events, key, "exit", price=st["exit"], reason=reason, time=now_text, sl=st.get("sl_trg"))

    def _resolve_unsure(self, key, st, book, now_text, events) -> bool:
        """An order sent without a reply: find it in the order book. True = still unsure (stop this tick)."""
        u = st.get("unsure")
        if not u:
            return False
        if not getattr(self, "full_book", False):         # no readable order book: wait (one alert)
            if not u.get("alerted") and self.clock() - u["since"] >= UNSURE_ALERT_SEC:
                u["alerted"] = True
                self._ev(events, key, "alert", text=f"no reply for the {u['what']} order and the order book can't be "
                         "read - check the Upstox order book (nothing is sent again until it is found or missing)")
            return True
        ids, want_sl = known_ids(st), u["otype"] in (bk.SL, bk.SLM)
        found = [x for x in book.values() if x.tag == st.get("tag") and x.order_id not in ids
                 and (x.side or "").upper() == u["side"]
                 and ((x.order_type in (bk.SL, bk.SLM)) == want_sl)]
        if not found:
            u["misses"] = int(u.get("misses") or 0) + 1
            if u["misses"] < UNSURE_MISSES:
                return True
            st["unsure"] = None
            self._ev(events, key, "log", text=f"the {u['what']} order with no reply is not in the order book: "
                     "it was not placed")
            if u["what"] == "entry":
                st["entry_st"], st["closed"] = bk.REJECTED, "entry not placed"
                self._ev(events, key, "failed", text="entry not placed (no reply, not in the Upstox order book)")
            elif u["what"] == "sl":
                st["sl_tries"] += 1
            elif u["what"] == "exit":
                st["exit_tries"] += 1
            elif u["what"] == "part":
                st["part_tries"] = st.get("part_tries", 0) + 1
            return False
        s = found[0]
        _track(st, s.order_id)
        st["unsure"] = None
        self._ev(events, key, "log", text=f"the {u['what']} order with no reply IS at the exchange "
                 f"({s.order_id}, {s.status.lower()}): carrying on with it")
        if u["what"] == "entry":
            st["entry_id"], st["entry_st"] = s.order_id, bk.SENT
        elif u["what"] == "sl":
            st.update(sl_id=s.order_id, sl_st=bk.SENT, sl_trg=u["trigger"], sl_limit=u.get("limit"), sl_reset=False,
                      alert="", sl_qty=u["qty"])
            if st.get("sl_first") is None:
                st["sl_first"] = u["trigger"]
        elif u["what"] == "exit":
            st.update(exit_id=s.order_id, exit_how="sell")
        elif u["what"] == "part":
            st["part_id"] = s.order_id
        return False

    def _sold_part(self, key, st, s, now_text, events, why):
        """A SELL (exit / SL / partial) that filled in part, then was cancelled / rejected: that part is sold."""
        q = int(s.filled_qty or 0)
        if q <= 0 or st.get("fill") is None:
            return
        q = min(q, held(st))
        if q <= 0:
            return
        price = round(float(s.avg_price or st["fill"]), 2)
        st["parts"] = (st.get("parts") or []) + [{"qty": q, "price": price, "time": now_text}]
        st["out_qty"] = int(st.get("out_qty") or 0) + q
        self._ev(events, key, "partial", qty=q, price=price, left=held(st), time=now_text)
        self._ev(events, key, "log", text=f"{why}: {q} filled @ {price} before it was {s.status.lower()} - "
                 "counted as sold")

    def _step(self, key, st, ltp, book, now_text, eod, events):
        if st.get("ext_close"):                           # "Closed in Upstox" pressed (decision 71)
            req = st.pop("ext_close")
            self._close_outside(key, st, req.get("price"), now_text, events, "marked by you")
            return
        if self._resolve_unsure(key, st, book, now_text, events):
            return
        # 1 -- entry (a Limit / Stop-limit may fill in parts: keep watching it until it is complete)
        if entry_open(st):
            s, lost = self._look(book, st.get("entry_id"))
            if s:
                st["entry_st"] = s.status
                if s.status != bk.TRIGGER_PENDING and s.status not in (bk.SENT, bk.UNKNOWN):
                    st["triggered"] = True
                if s.filled_qty and s.filled_qty != st.get("fill_qty"):
                    self._fill_update(st, s.avg_price, s.filled_qty, now_text, events, key)
                    if (s.message or "").startswith("dry run: assumed"):
                        self._ev(events, key, "log", text=s.message)
                if s.status in (bk.REJECTED, bk.CANCELLED) and st.get("fill") is None:
                    st["closed"] = f"entry {s.status.lower()}"
                    kind = "cancelled" if s.status == bk.CANCELLED else "failed"
                    self._ev(events, key, kind, text=f"entry {s.status.lower()}"
                             + (f" ({st['cancel_req']})" if st.get("cancel_req") else f": {s.message}"))
                    return
            elif lost:
                if st.get("etype", bk.MARKET) == bk.MARKET or st.get("fill") is not None:
                    if st.get("fill") is None:
                        self._filled(st, st.get("ref") or ltp, st["units"], now_text, events, key)
                        self._ev(events, key, "log", text="dry run: entry assumed filled after a restart")
                    st["entry_st"] = bk.COMPLETE
                else:                                     # dry run after a restart: wait again at the same prices
                    res = self.broker.place(self._entry_req(st))
                    if res.ok:
                        st["entry_id"] = res.order_id
                        self._ev(events, key, "log", text=f"dry run: entry order placed again after a restart ({res.order_id})")
            elif self.assumed and st.get("fill") is None and ltp is not None:
                self._assume_entry(st, float(ltp), now_text, events, key)
        # cancel the unfilled entry / the unfilled rest: Cancel, 15:15, or an exit before / during the fill
        if entry_open(st) and (st.get("cancel_req") or eod or st.get("exit_req")):
            if self.clock() - (st.get("cancel_sent") or 0) >= MODIFY_EVERY:
                st["cancel_sent"] = self.clock()
                why = st.get("cancel_req") or (self._eod_label(eod) if eod else st.get("exit_req"))
                res = self.broker.cancel(st["entry_id"])
                self._ev(events, key, "log", text=f"entry {'rest ' if st.get('fill') is not None else ''}cancel "
                         f"({why}): {'sent' if res.ok else 'FAILED: ' + res.message}")
                if res.ok and (self.assumed or self.paper):
                    st["entry_st"] = bk.CANCELLED
                    if st.get("fill") is None:
                        st["closed"] = "entry cancelled"
                        self._ev(events, key, "cancelled", text=f"entry cancelled ({why})")
                        return
        if st.get("fill") is None:
            return
        if st.get("cancel_req") and not entry_open(st):
            st["cancel_req"] = ""                         # the rest is gone; the filled part stays protected

        fill = st["fill"]
        if ltp is not None:
            st["high"] = round(max(st.get("high") or fill, float(ltp)), 2)

        # 2 -- an exit already sent: wait for its fill
        if st.get("exit_id"):
            s, lost = self._look(book, st["exit_id"])
            if s and s.status == bk.COMPLETE:
                self._closed(st, s.avg_price, st.get("exit_req") or "Exit", now_text, events, key)
                return
            if s and s.status in (bk.REJECTED, bk.CANCELLED):
                self._sold_part(key, st, s, now_text, events, "exit order")
                if not held(st):
                    self._closed(st, s.avg_price or ltp or fill, st.get("exit_req") or "Exit", now_text, events, key)
                    return
                st["exit_tries"] += 1
                self._ev(events, key, "log", text=f"exit order {s.status.lower()}: {s.message} - trying again "
                         f"(try {st['exit_tries']})")
                if st["exit_id"] == st.get("sl_id"):
                    st["sl_id"] = ""
                st.update(exit_id="", exit_how="")
            elif self.assumed or lost:
                self._closed(st, ltp if ltp is not None else fill, st.get("exit_req") or "Exit", now_text, events, key)
                return
            else:
                return                                    # still working at the exchange

        # 3 -- the exchange SL filled on its own
        if st.get("sl_id"):
            s, lost = self._look(book, st["sl_id"])
            if s:
                st["sl_st"] = s.status
                if s.status == bk.COMPLETE:
                    self._closed(st, s.avg_price, sl_reason(st), now_text, events, key)
                    return
                if s.status in (bk.REJECTED, bk.CANCELLED):
                    self._sold_part(key, st, s, now_text, events, "exchange SL")
                    if not held(st):
                        self._closed(st, s.avg_price, "SL", now_text, events, key)
                        return
                    st["sl_tries"] += 1                    # counts: after SL_TRIES the NO SL alert (user, 1 Dec)
                    self._ev(events, key, "log", text=f"exchange SL {s.status.lower()}: {s.message} "
                             f"(try {st['sl_tries']}/{SL_TRIES})")
                    if s.status == bk.REJECTED and st.get("sl_kind") == bk.SLM:
                        st["sl_kind"] = bk.SL                  # fall back to an SL limit
                    st.update(sl_id="", sl_st="")
            elif lost:
                st.update(sl_id="", sl_st="")                 # dry run after a restart: place it again
            elif self.assumed and ltp is not None and st.get("sl_trg") is not None and ltp <= st["sl_trg"]:
                self._closed(st, ltp, sl_reason(st), now_text, events, key)
                return

        # 3b -- partial exit: wait for its SELL, or send it (SL quantity lowered first)
        if self._partial(key, st, ltp, book, now_text, events):
            return
        if not held(st):
            return

        plan = st.get("plan") or {}
        # 4 -- exits decided by the app
        if not st.get("exit_req"):
            reason = None
            if eod_due(st, eod):
                reason = self._eod_label(eod)
            else:
                tl = target_level(plan, fill)
                lvl = trail_level(plan.get("trail"), fill, st.get("high"))
                if tl is not None and ltp is not None and ltp >= tl:
                    reason = "Target"
                elif lvl is not None and ltp is not None and ltp <= lvl and (st.get("sl_trg") or 0) < lvl - 1e-9:
                    reason = "Trailing SL"                    # the exchange SL is lower / missing: exit now
                else:
                    trg = sl_trigger(plan, fill)
                    if (trg is not None and ltp is not None and ltp <= trg
                            and (not st.get("sl_id") or (st.get("sl_trg") or 0) < trg - 1e-9)):
                        # already through the SL: no exchange SL yet, or the SL was raised to / above the LTP
                        # (user, 26 Nov): a SELL stop with its trigger above the LTP is refused by the exchange,
                        # so exit now instead of moving it
                        reason = "SL"
                    elif sl_limit_passed(st, ltp, self.gap):
                        reason = "SL"                         # below the SL limit's price: it may never fill
            if reason:
                self.request_exit(st, reason, now_text)

        if st.get("exit_req"):
            self._send_exit(key, st, fill, now_text, events)
            return

        # 5 -- place / move the exchange SL
        if plan.get("c_lvl") is not None and not plan.get("c_safe"):
            plan["c_safe"] = True                         # a 2 Dec plan (SL-M AT the level): move it down once
            st["sl_reset"] = True
        want = sl_trigger(plan, fill)
        lvl = trail_level(plan.get("trail"), fill, st.get("high"))
        by = "rule"
        if lvl is not None and (want is None or lvl > want):
            want, by = lvl, "trail"
        if st.get("sl_id") and st.get("sl_qty") and st["sl_qty"] != held(st):
            res = self.broker.modify(st["sl_id"], order_type=st.get("sl_kind"), trigger_price=st["sl_trg"],
                                     price=bk.round_tick(st["sl_trg"] - self.gap) if st.get("sl_kind") == bk.SL else None,
                                     quantity=held(st))
            if res.ok:
                self._ev(events, key, "log", text=f"exchange SL quantity {st['sl_qty']} -> {held(st)}")
                st["sl_qty"] = held(st)
                self._mod_ok(st)
            else:
                self._ev(events, key, "log", text=f"SL quantity modify FAILED: {res.message}")
                self._mod_failed(key, st, res.message, events)
        if st.get("sl_trg") is not None and not st.get("sl_reset") and want is not None:
            want = max(want, st["sl_trg"])                    # never down (except a user change)
        if want is None:
            return
        if not st.get("sl_id"):
            if st["sl_tries"] >= SL_TRIES:
                if not st.get("alert"):
                    st["alert"] = "NO SL"
                    self._ev(events, key, "alert", text=f"NO SL at the exchange after {SL_TRIES} tries")
                return
            self._place_sl(key, st, want, events)
            if st.get("sl_id"):
                st["sl_by"] = by
        elif st.get("sl_reset") or want > (st.get("sl_trg") or 0) + 1e-9:
            if st.get("sl_reset") and st.get("sl_trg") is not None and abs(want - st["sl_trg"]) < 1e-9:
                st["sl_reset"] = False                    # the rule changed, the exchange trigger did not: nothing to send
                return
            if not st.get("sl_reset") and self.clock() - (st.get("trail_at") or 0) < MODIFY_EVERY:
                return
            price = bk.round_tick(want - self.gap) if st.get("sl_kind") == bk.SL else None
            res = self.broker.modify(st["sl_id"], order_type=st.get("sl_kind"), trigger_price=want, price=price)
            st["trail_at"] = self.clock()
            if res.ok:
                old = st.get("sl_trg")
                st["sl_trg"], st["sl_reset"] = want, False
                st["sl_by"] = by
                if price is not None:
                    st["sl_limit"] = price
                self._ev(events, key, "log", text=f"exchange SL moved {old} -> {want:.2f}")
                self._mod_ok(st)
            else:
                self._ev(events, key, "log", text=f"SL modify FAILED: {res.message}")
                self._mod_failed(key, st, res.message, events)

    @staticmethod
    def _eod_label(eod) -> str:
        """The exit reason of the exit time: the engine passes the time ("15:20"); True = "15:15" (older tests)."""
        return eod if isinstance(eod, str) and eod else "15:15"

    def _mod_failed(self, key, st, message, events):
        """The exchange refused an SL modify: after SL_TRIES in a row an alert (once) instead of silent retries."""
        st["sl_mod_fails"] = int(st.get("sl_mod_fails") or 0) + 1
        if st["sl_mod_fails"] >= SL_TRIES and st.get("alert") != SL_MOD_ALERT:
            st["alert"] = SL_MOD_ALERT
            self._ev(events, key, "alert", text=f"exchange SL modify refused {st['sl_mod_fails']} times ({message}): "
                     f"check the SL; it stays at {st.get('sl_trg')}")

    @staticmethod
    def _mod_ok(st):
        st["sl_mod_fails"] = 0
        if st.get("alert") == SL_MOD_ALERT:
            st["alert"] = ""

    def _place_sl(self, key, st, trigger, events):
        if not self._ext_guard(key, st, events):
            return
        kind = st.get("sl_kind") or bk.SLM
        limit = bk.round_tick(trigger - self.gap) if kind == bk.SL else 0.0
        if kind == bk.SL and limit <= 0:
            limit = bk.TICK
        req = bk.OrderRequest(self._ik(st), bk.SELL, int(held(st) or st["units"]), kind,
                              price=limit, trigger_price=trigger, tag=st["tag"], ref_price=None, product=product(st))
        res = self.broker.place(req)
        how = self._placed(st, res)
        if how == "ok":
            st.update(sl_id=res.order_id, sl_st=bk.SENT, sl_trg=trigger, sl_reset=False,
                      alert=st.get("alert") if st.get("alert") == "EXIT FAILED" else "",   # an exit still failing
                      sl_qty=int(held(st) or st["units"]), sl_limit=limit if kind == bk.SL else None)
            if st.get("sl_first") is None:
                st["sl_first"] = trigger
            self._ev(events, key, "sl", text=f"exchange SL placed: {kind} trigger {trigger:.2f}"
                     + (f" limit {limit:.2f}" if kind == bk.SL else ""), trigger=trigger)
        elif how == "unsure":
            self._unsure(st, "sl", req, trigger=trigger, limit=limit if kind == bk.SL else None)
            self._ev(events, key, "log", text=f"exchange SL: no reply ({res.message}) - looking for it in the "
                     "order book before placing another")
        else:
            st["sl_tries"] += 1
            if kind == bk.SLM:
                st["sl_kind"] = bk.SL                         # next try: SL limit
            self._ev(events, key, "log", text=f"exchange SL not placed (try {st['sl_tries']}/{SL_TRIES}): "
                     f"{res.message}")

    def _send_exit(self, key, st, fill, now_text, events):
        if st.get("exit_id"):
            return
        if entry_open(st):
            return                                        # cancel the unfilled rest first (sent above)
        if not self._ext_guard(key, st, events):
            return
        if st["exit_tries"] >= EXIT_TRIES:
            if st.get("alert") != "EXIT FAILED":
                st["alert"] = "EXIT FAILED"
                self._ev(events, key, "alert", text=f"exit ({st['exit_req']}) not accepted after {EXIT_TRIES} tries "
                         f"- still trying every {EXIT_RETRY_EVERY:g} s; close it in the Upstox app if it keeps failing")
            if self.clock() - (st.get("exit_at") or 0) < EXIT_RETRY_EVERY:
                return
        st["exit_at"] = self.clock()
        if st.get("sl_id") and st.get("sl_st") not in bk.FINAL:
            res = self.broker.modify(st["sl_id"], order_type=bk.MARKET,
                                     quantity=held(st) if st.get("sl_qty") != held(st) else None)
            if res.ok:
                st.update(exit_id=st["sl_id"], exit_how="modify")
                self._ev(events, key, "log", text=f"exit ({st['exit_req']}): exchange SL changed to MARKET")
                return
            st["exit_tries"] += 1
            self._ev(events, key, "log", text=f"exit modify FAILED: {res.message}")
            c = self.broker.cancel(st["sl_id"])
            if not c.ok:
                return                                    # keep the SL; try again next tick
            st.update(sl_id="", sl_st="")
            cancelled_sl = st.get("sl_trg")
        else:
            cancelled_sl = None
        req = bk.OrderRequest(self._ik(st), bk.SELL, int(held(st) or st["units"]), bk.MARKET,
                              tag=st["tag"], ref_price=None, product=product(st))
        res = self.broker.place(req)
        how = self._placed(st, res)
        if how == "ok":
            st.update(exit_id=res.order_id, exit_how="sell")
            self._ev(events, key, "log", text=f"exit ({st['exit_req']}): market SELL sent")
        elif how == "unsure":
            self._unsure(st, "exit", req)
            self._ev(events, key, "log", text=f"exit SELL: no reply ({res.message}) - looking for it in the order "
                     "book before sending another")
        else:
            st["exit_tries"] += 1
            self._ev(events, key, "log", text=f"exit SELL FAILED: {res.message}")
            if cancelled_sl is not None and held(st):     # never leave the position without an SL (user, 1 Dec)
                self._place_sl(key, st, cancelled_sl, events)
                if st.get("sl_id"):
                    self._ev(events, key, "log", text=f"the exchange SL is back at {cancelled_sl:.2f} while the exit "
                             "is tried again")

    def _partial(self, key, st, ltp, book, now_text, events) -> bool:
        """Partial exit. True = stop this tick here (waiting for the partial SELL)."""
        if st.get("part_id"):
            s, lost = self._look(book, st["part_id"])
            q = int((st.get("part_req") or {}).get("qty") or 0)
            done_price = None
            if s and s.status == bk.COMPLETE:
                done_price = s.avg_price
            elif s and s.status in (bk.REJECTED, bk.CANCELLED):
                sold = int(s.filled_qty or 0)
                self._sold_part(key, st, s, now_text, events, "partial exit SELL")
                self._ev(events, key, "alert", text=f"partial exit SELL {s.status.lower()}: {s.message} - "
                         + (f"only {sold} sold" if sold else "nothing was sold")
                         + "; the exchange SL is set back to what is held")
                st.update(part_id="", part_req=None)      # step 5 puts the SL quantity back to held()
                return False
            elif self.assumed or lost:
                done_price = ltp if ltp is not None else st["fill"]
            else:
                return True                               # still working at the exchange
            st["parts"] = (st.get("parts") or []) + [{"qty": q, "price": round(float(done_price), 2),
                                                      "time": now_text}]
            st["out_qty"] = int(st.get("out_qty") or 0) + q
            st.update(part_id="", part_req=None)
            self._ev(events, key, "partial", qty=q, price=round(float(done_price), 2), left=held(st), time=now_text)
            return False
        req = st.get("part_req")
        if not req or st.get("exit_req"):
            if req and st.get("exit_req"):
                st["part_req"] = None                     # a full exit came first: it closes everything held
            return False
        if not self._ext_guard(key, st, events):
            return True
        q, left = int(req["qty"]), held(st) - int(req["qty"])
        if left <= 0:
            st["part_req"] = None
            return False
        if st.get("part_tries", 0) >= EXIT_TRIES:
            st["part_req"] = None
            self._ev(events, key, "alert", text=f"partial exit not sent after {EXIT_TRIES} tries - nothing sold")
            return False
        if st.get("sl_id") and st.get("sl_st") not in bk.FINAL and st.get("sl_qty") != left:
            res = self.broker.modify(st["sl_id"], order_type=st.get("sl_kind"), trigger_price=st["sl_trg"],
                                     price=bk.round_tick(st["sl_trg"] - self.gap) if st.get("sl_kind") == bk.SL else None,
                                     quantity=left)
            if not res.ok:
                st["part_tries"] = st.get("part_tries", 0) + 1
                self._ev(events, key, "log", text=f"partial exit: SL quantity modify FAILED ({res.message}) - "
                         "the SELL is not sent until the SL is lowered")
                return True
            st["sl_qty"] = left
            self._ev(events, key, "log", text=f"partial exit: exchange SL quantity lowered to {left}")
        preq = bk.OrderRequest(self._ik(st), bk.SELL, q, bk.MARKET, tag=st["tag"], ref_price=None,
                               product=product(st))
        res = self.broker.place(preq)
        how = self._placed(st, res)
        if how == "unsure":
            self._unsure(st, "part", preq)
            self._ev(events, key, "log", text=f"partial exit SELL: no reply ({res.message}) - looking for it in "
                     "the order book before sending another")
            return True
        if how == "ok":
            st["part_id"] = res.order_id
            self._ev(events, key, "log", text=f"partial exit: market SELL {q} sent ({res.order_id}); {left} stay")
            if self.assumed:
                return self._partial(key, st, ltp, book, now_text, events) or True
            return True
        st["part_tries"] = st.get("part_tries", 0) + 1
        self._ev(events, key, "log", text=f"partial exit SELL FAILED: {res.message}"
                 + (" (check the Upstox order book)" if res.uncertain else ""))
        return True

    # ------------------------------------------------------------------ closed outside the app (decision 71)
    def _ext_on(self) -> bool:
        """Live only: the broker reads the account's positions and the whole order book was read this round."""
        return bk.CAP_POSITIONS in self.broker.capabilities and getattr(self, "full_book", False)

    def _now_ts(self):
        return self.clock()

    def _ext_sells(self, book, ik):
        """SELL orders on `ik` with something filled that this app did not send (no BEP- tag, not one of its
        IDs) and not yet counted: the user's sells in the Upstox app, or Upstox's own square-off."""
        claimed = set(self.ext.get("claimed") or ())
        out = []
        for s in book.values():
            raw = s.raw or {}
            if (s.side or "").upper() != bk.SELL or int(s.filled_qty or 0) <= 0:
                continue
            if (raw.get("instrument_token") or raw.get("instrument_key")) != ik:
                continue
            if s.order_id in self.app_ids or s.order_id in claimed or str(s.tag or "").startswith(APP_TAG):
                continue
            out.append(s)
        return out

    def _held_by_ik(self):
        out = {}
        for key, st, ik, ltp in self.items:
            ik = ik or self._ik(st)
            if not st.get("closed") and st.get("fill") is not None and held(st) and ik:
                out.setdefault(ik, []).append((key, st, ltp))
        return out

    def _ext_due(self, book) -> bool:
        now = self._now_ts()
        groups = self._held_by_ik()
        if not groups:
            return False
        if now - float(self.ext.get("last") or 0) >= EXT_CHECK_SEC:
            return True
        seen = self.ext.setdefault("seen", {})
        due = False
        for ik in groups:
            for s in self._ext_sells(book, ik):
                first = seen.setdefault(s.order_id, now)
                due = due or now - first < EXT_NEW_SEC
        return due

    def _net_positions(self):
        """The account's net positions, read at most once per round (None = not readable)."""
        if not self._net_read:
            self._net_read = True
            self._net = self.broker.net_positions()
            self.ext["last"] = self._now_ts()
        return self._net

    def _own_sold(self, st, book) -> int:
        """Units this position's own SELL orders have filled that its step has not taken in yet."""
        n = 0
        for oid in {st.get("sl_id"), st.get("exit_id"), st.get("part_id")} - {None, ""}:
            s = book.get(oid)
            if s is not None and (s.side or "").upper() in (bk.SELL, ""):
                n += int(s.filled_qty or 0)
        return n

    def _reconcile(self, book, now_text, events, only_ik=None):
        """Upstox holds fewer units than the app's open positions on an option AND the order book shows a SELL
        the app did not send: those units were closed outside the app. Oldest position first: a fully closed
        one has its own open SELL orders (exchange SL) cancelled and is closed as "Closed in Upstox" at the
        Upstox fill price; a partly closed one keeps the rest (recorded like a partial exit). Never sends a SELL."""
        groups = self._held_by_ik()
        if only_ik is not None:
            groups = {k: v for k, v in groups.items() if k == only_ik}
        if not groups:
            return
        net = self._net_positions()
        if net is None:
            return
        for ik, group in groups.items():
            group.sort(key=lambda x: (str(x[1].get("fill_time") or ""), str(x[0])))
            eff = [(key, st, ltp, max(0, held(st) - self._own_sold(st, book))) for key, st, ltp in group]
            short = sum(e[3] for e in eff) - max(0, int(net.get(ik, 0)))
            if short <= 0:
                continue
            sells = self._ext_sells(book, ik)
            ext_qty = sum(int(s.filled_qty) for s in sells)
            if ext_qty <= 0:                              # e.g. the positions read lags a fresh fill: wait
                continue
            short = min(short, ext_qty)
            price = round(sum(float(s.avg_price or 0) * int(s.filled_qty) for s in sells) / ext_qty, 2) \
                if all(s.avg_price for s in sells) else None
            self.ext.setdefault("claimed", []).extend(s.order_id for s in sells)
            ids = [s.order_id for s in sells]
            for key, st, ltp, units in eff:
                if short <= 0:
                    break
                take = min(units, short)
                if take <= 0:
                    continue
                short -= take
                st["ext_ids"] = list(st.get("ext_ids") or []) + ids
                px = price if price is not None else (ltp if ltp is not None else st.get("fill"))
                if take >= held(st):
                    self._close_outside(key, st, px, now_text, events,
                                        f"Upstox shows {max(0, int(net.get(ik, 0)))} held, SELL {', '.join(ids)}")
                else:
                    st["parts"] = (st.get("parts") or []) + [{"qty": take, "price": round(float(px), 2),
                                                              "time": now_text, "outside": True}]
                    st["out_qty"] = int(st.get("out_qty") or 0) + take
                    self._ev(events, key, "partial", qty=take, price=round(float(px), 2), left=held(st),
                             time=now_text)
                    self._ev(events, key, "alert", text=f"{take} unit(s) were sold outside the app (Upstox order "
                             f"{', '.join(ids)}); the app now holds {held(st)} and its exchange SL follows that", hint=False)

    def _close_outside(self, key, st, price, now_text, events, why):
        """Closes the position without a SELL: its own open SELL orders (the exchange SL, an exit / partial
        SELL still working) are cancelled first, so nothing sells a second time."""
        cancelled, failed = [], []
        for oid in [st.get("exit_id"), st.get("part_id"), st.get("sl_id")]:
            if not oid or oid in cancelled or oid in failed:
                continue
            s = self.book.get(oid) if getattr(self, "book", None) else None
            if s is not None and s.status in bk.FINAL:
                continue
            res = self.broker.cancel(oid)
            (cancelled if res.ok else failed).append(oid)
        st.update(sl_id="", sl_st="", exit_id="", exit_how="", part_id="", part_req=None, exit_req="",
                  unsure=None)
        px = price if price is not None else st.get("fill")
        self._closed(st, px, EXT_REASON, now_text, events, key)
        text = (f"closed outside the app ({why}) @ {px} - no SELL sent"
                + (f"; the app's order(s) {', '.join(cancelled)} cancelled" if cancelled else ""))
        if failed:
            self._ev(events, key, "alert", text=text + f"; could NOT cancel {', '.join(failed)}: cancel it in the "
                     "Upstox app now (it would sell again)", hint=False)
        else:
            self._ev(events, key, "log", text=text)

    def _ext_guard(self, key, st, events) -> bool:
        """Right before the app sends a SELL (exit, partial, exchange SL) in Live: check the account's positions
        first. False = this position was closed outside the app (do not send)."""
        if not self._ext_on() or st.get("closed"):
            return not st.get("closed")
        try:
            self._reconcile(self.book, self._now_text, events, only_ik=self._ik(st))
        except Exception as ex:
            self._ev(events, key, "log", text=f"closed-outside check error: {ex}")
        return not st.get("closed")

    @staticmethod
    def _ik(st):
        return st.get("ik") or ""
