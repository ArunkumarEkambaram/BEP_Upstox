"""
engine.py - the app's single background engine.

Everything that is not drawing the screen lives here: the Upstox connection, the BEP Support scan,
Order Management (common price + ⭐ rows), the broker orders (brokers/, positions.py: entry, exchange SL,
trailing, exits) and their Entry / Exit tracking, the log and the alerts.
It runs ONCE for the whole app (app.timer in app.py), however many browser tabs are open. The pages only read
its state; each change bumps a version number so a page knows when to redraw. Alerts are queued as events that
every open tab shows once.
"""
import asyncio
import csv
import json
import os
import time
from datetime import datetime, timedelta

from nicegui import background_tasks, run

import bep
import brokers
import bs_market
import common_near
import common_price as cp
import config
import exit_rules
import gift_nifty
import last_view
import market_feed
import market_utils
import near_bep
import meeting
import sr_levels
import sniper
import notifier
import page_memory
import positions
import replay
import settings_store
import trade_tracker
import upstox_client
from bep_monitor import BepMonitor
from brokers import base as bk
from common_watch import CommonWatch  # noqa: F401  (also used for pair titles)
from common_watch import _file as common_watch_file

HERE = os.path.dirname(os.path.abspath(__file__))
ORDER_FILE_COLUMNS = ["id", "time", "index", "opt", "strike", "kind", "bep", "ltp", "status", "detail", "payload",
                      "expiry", "qty", "exit", "exit_time", "exit_reason", "c_sl", "c_tgt", "c_done", "sq", "c_trail",
                      "bk", "ik", "filled_qty"]
COMMON_FREEZE_MEM = "bs_common_freeze"     # page_memory key of the Common price page's Freeze (common_pages.py)
ORDER_LOCKED = ("SENT", "DRY RUN", "sending")
ORDER_STATUS = {"dry_run": "DRY RUN", "sent": "SENT", "failed": "FAILED", "blocked": "BLOCKED"}


def _now():
    return datetime.now(market_utils.IST)


def _stamp():
    return _now().strftime("%H:%M:%S")            # IST, like _now() (a PC on another time zone, decision 41)


class Engine:
    def __init__(self):
        self.settings_status = settings_store.load()
        if config.BROKER_START_MODE not in brokers.MODES:
            config.BROKER_START_MODE = "dry"
        config.AUTO_ORDER_DRY_RUN = config.BROKER_START_MODE == "dry"   # the start mode (Setup "Start in")
        self.client = upstox_client.UpstoxClient(config.UPSTOX_ACCESS_TOKEN)
        self.monitors = {n: BepMonitor(n) for n in config.INDEXES}
        self.replays = {}                                   # index -> replay BepMonitor (BEP Support "Replay")
        self.replay_info = ""
        self.replay_date = ""
        self.replay_busy = False
        self.watches = {n: CommonWatch(n) for n in config.INDEXES}
        for w in self.watches.values():
            w.load()
        self.connected = False
        self.user_name = ""
        self.connection_text = "Not connected"
        self.status = "Waiting for a valid Upstox token (Setup page)"
        self.ltp = {n: None for n in config.INDEXES}
        self.ltp_change = {n: None for n in config.INDEXES}     # index points vs the previous close (header %)
        self.gift = gift_nifty.GiftNifty()                   # GIFT Nifty for the header (every 30 s)
        self._gift_busy = False
        self.option_ltp = {}                                 # (index, strike, opt) -> live LTP for Order Management cards
        self._opt_ltp_busy = False
        self.form_ltp = {}                                   # Manual Entry form's option -> keep-until (monotonic s)
        self.meeting = {}                                    # name -> CE / PE meeting points (refresh_meeting)
        self._meeting_slot = {}
        self._meeting_strikes = {}
        self._sr_old = {}                                    # name -> strikes tracked earlier today (_sr_old_strikes)
        self.srlevels = {}                                   # name -> option support / resistance levels (sr_levels.py)
        self.sniper = {}                                     # name -> Sniper Levels state (refresh_sniper)
        self.near = {}                                       # name -> BEP Support > Near BEP state (refresh_near_bep)
        self.near, self.sniper = last_view.load()            # the last values survive a restart (last_view.py)
        self._last_view_saved = 0.0
        self._near_candles = {}                              # instrument key -> (fetched epoch s, 5-min candles)
        self._chart_candles = {}                             # (key, tf, day) -> (fetched epoch s, candles): strike charts
        self.option_ltp_at = None                            # when the last 2 s LTP batch was read (shown in exit lines)
        self._round_stats = None                              # slow 2 s rounds, summarised in the Log once a minute
        self._fast_busy = False                              # check_candle_rules_fast running
        self._tick_busy = False                              # option_tick running (2 s timer or an early feed round)
        self.feed = market_feed.MarketFeed(self.log, grace=config.FEED_CLOSE_GRACE_SEC, stale=config.FEED_STALE_SEC)
        self.feed.on_ticks = self._feed_ticked                # decision 90: exits react on the trade, not the 2 s round
        self._fast_exit_busy = False
        self.ltp_source = ""                                 # "feed" / "REST": where the last option LTPs came from
        self.option_ik = {}                                  # (index, strike, opt) -> instrument key (2 s round)
        self._sec_done = None                                # last seconds-candle boundary an early round ran for
        self.log_lines = []
        self.log_total = 0                                   # lines logged since the start (the Logs page follows it)
        self.events = []                                     # (seq, {"msg", "type", "title"})
        self.event_seq = 0
        self.versions = {k: 0 for k in ("board", "cards", "watch", "orders", "plan", "log", "settings", "bep",
                                                 "cross", "replay", "broker", "cnear", "levels", "meeting", "srlevels")}
        self.bep_upload_text = {n: "" for n in config.INDEXES}
        self.scan_timer = None
        self.cnear = {"slot": None, "legs": [], "err": "", "expiry": None, "frozen": None}   # decision 73
        self._cnear_busy = False
        self._scan_busy = False
        config.BROKER_MODE = config.BROKER_START_MODE         # Setup "Start in" (decision 69; always Dry run before)
        self.sandbox_token, self.sandbox_saved = settings_store.load_sandbox_token()
        self.broker = self._make_broker()
        self.test_orders = []                                # Setup "Test order" panel (newest first)
        self._bk_busy = False
        self._bk_later = []                                  # position changes asked while the 2 s step runs
        self._tag_seq = 0
        self.order_log = self._load_orders_today()
        self.day = _now().strftime("%Y-%m-%d")               # the app runs all day, every day: see new_day()
        self.carry_delivery()                                # Delivery positions held from an earlier day (77)
        self._round_errs = {}
        start = brokers.MODE_LABELS[config.BROKER_MODE]
        self.log(f"App started. {self.settings_status} Order mode: {start} (Setup › Start in)"
                 + (": real Upstox orders." if config.BROKER_MODE == "live" else "."))

    # ------------------------------------------------------------------ helpers
    def bump(self, *keys):
        for k in keys:
            self.versions[k] += 1

    def log(self, msg: str):
        self.log_lines.append(f"[{_stamp()}] {msg}")
        del self.log_lines[:-1000]
        self.log_total = getattr(self, "log_total", 0) + 1
        self.bump("log")

    def notify(self, msg: str, type_: str = "info", title: str = None):
        """Queues a toast (and a browser notification if `title`) for every open tab."""
        self.event_seq += 1
        self.events.append((self.event_seq, {"msg": msg, "type": type_, "title": title}))
        del self.events[:-50]

    def active(self):
        """Indexes with BEP Support scans, Pair / BEP cross / star cards and the Near panels (NIFTY)."""
        return [n for n in config.INDEXES if config.INDEXES[n]["enabled"]]

    @staticmethod
    def manual_only():
        """Indexes for Manual Entry cards only (SENSEX, decision 75): no scans, no other cards."""
        return [n for n in config.INDEXES if not config.INDEXES[n]["enabled"] and config.INDEXES[n].get("manual")]

    def card_indexes(self):
        """Every index that can hold Order Management cards: the active ones + the Manual-Entry-only ones."""
        return self.active() + [n for n in self.manual_only() if n in (getattr(self, "watches", None) or {})]

    def fetch_index_ltps(self, names):
        """Index LTPs ({name: ltp}, error). One full-quote call, which also gives the net change for the header
        (LTP vs the previous close); if it fails, the plain LTP call and no change for this scan."""
        keys = {config.INDEXES[n]["index_key"]: n for n in names}
        quotes, q_err = self.client.fetch_quote(list(keys))
        if quotes:
            got = {keys[k]: v for k, v in quotes.items() if k in keys}
            if not got and len(names) == 1 and len(quotes) == 1:
                got[names[0]] = next(iter(quotes.values()))
            if got:
                for n, q in got.items():
                    self.ltp_change[n] = q.get("net_change")
                return {n: q["ltp"] for n, q in got.items()}, None
        for n in names:
            self.ltp_change[n] = None
        if q_err and q_err != getattr(self, "_quote_err", None):
            self._quote_err = q_err
            self.log(f"NIFTY change %: full quote unavailable ({q_err}); showing the LTP only.")
        ltp_map, err = self.client.fetch_ltp(list(keys))
        if not ltp_map:
            return {}, err
        out = {keys[k]: v for k, v in ltp_map.items() if k in keys}
        if not out and len(names) == 1 and len(ltp_map) == 1:
            out[names[0]] = next(iter(ltp_map.values()))
        return out, err

    def ticker_due(self, now=None) -> bool:
        """Header ticker (ticker.py): every TICKER_SECONDS in market hours, TICKER_CLOSED_SECONDS outside."""
        if not self.connected or getattr(self, "_ticker_busy", False):
            return False
        every = config.TICKER_SECONDS if market_utils.is_market_open() else config.TICKER_CLOSED_SECONDS
        return time.monotonic() - getattr(self, "_ticker_at", -1e9) >= every

    async def refresh_ticker(self):
        """One full-quote call for NIFTY + the ticker items (Setup › Ticker); never delays the scan."""
        self._ticker_busy = True
        try:
            keys = [config.INDEXES[n]["index_key"] for n in self.active()] + [t["key"] for t in config.TICKER_ITEMS]
            quotes, err = await run.io_bound(self.client.fetch_quote, keys)
            if quotes:
                self.ticker_quotes = {**getattr(self, "ticker_quotes", {}), **quotes}
                self.ticker_at = _now()
            if err and err != getattr(self, "_ticker_err", None):
                self.log(f"Ticker: quote unavailable ({err}).")
            self._ticker_err = err
        finally:
            self._ticker_at = time.monotonic()
            self._ticker_busy = False

    def funds_due(self) -> bool:
        """Dashboard funds (decision 58): every FUNDS_SECONDS in market hours, FUNDS_CLOSED_SECONDS outside, only
        while a Dashboard asks (its 1 s timer)."""
        if not self.connected or getattr(self, "_funds_busy", False):
            return False
        every = config.FUNDS_SECONDS if market_utils.is_market_open() else config.FUNDS_CLOSED_SECONDS
        return time.monotonic() - getattr(self, "_funds_at", -1e9) >= every

    async def refresh_funds(self):
        """One funds call (Upstox account, every mode) and, in Live, one positions call (Upstox's own P&L of the
        day). On an error the last values stay, with the error text next to them."""
        self._funds_busy = True
        try:
            f, err = await run.io_bound(self.client.fetch_funds)
            old = getattr(self, "funds", None) or {}
            self.funds = {**old, **(f or {}), "err": err}
            if f:
                self.funds["at"] = _now()
            if err and err != getattr(self, "_funds_err", None):
                self.log(f"Dashboard: funds unavailable ({err}).")
            self._funds_err = err
            if config.BROKER_MODE == "live":
                p, perr = await run.io_bound(self.client.fetch_positions_pnl)
                old = getattr(self, "acct_pnl", None) or {}
                self.acct_pnl = {**old, **(p or {}), "err": perr}
                if p:
                    self.acct_pnl["at"] = _now()
                if perr and perr != getattr(self, "_acct_err", None):
                    self.log(f"Dashboard: Upstox positions P&L unavailable ({perr}).")
                self._acct_err = perr
        except Exception as e:                                # display only: never break anything else
            self.funds = {**(getattr(self, "funds", None) or {}), "err": str(e)}
        finally:
            self._funds_at = time.monotonic()
            self._funds_busy = False

    async def refresh_gift(self):
        """GIFT Nifty for the header (gift_nifty.py): at most one quote call per 30 s; the key is read once a day."""
        logs = []
        try:
            await run.io_bound(self.gift.poll, self.client, _now().strftime("%Y-%m-%d"), logs.append)
        except Exception as e:                                # never let the header value break the scan
            logs.append(f"GIFT NIFTY refresh failed: {e}")
        finally:
            self._gift_busy = False
        for m in logs:
            self.log(m)
        self.record_gift_gap()

    def record_gift_gap(self, now=None):
        """Keeps the last GIFT - NIFTY gap seen in market hours (GIFT updating) for the GIFT -> NIFTY page before
        the open; saved in settings.json at most every GIFT_GAP_SAVE_SECONDS (and from 15:25 on every change)."""
        now = now or _now()
        nifty = self.ltp.get("NIFTY")
        gap = self.gift.gap(nifty)
        if gap is None or self.gift.stale() or not market_utils.is_market_open(now):
            return False
        config.GIFT_LAST_GAP = {"gap": gap, "gift": round(float(self.gift.ltp), 2), "nifty": round(float(nifty), 2),
                                "date": now.strftime("%Y-%m-%d"), "time": now.strftime("%H:%M:%S")}
        t = now.timestamp()
        if t - getattr(self, "_gift_gap_saved", 0) >= config.GIFT_GAP_SAVE_SECONDS or now.strftime("%H:%M") >= "15:25":
            self._gift_gap_saved = t
            settings_store.save()
        return True

    def index_change(self, name):
        """(points, percent) vs the previous close, or None."""
        ltp, chg = self.ltp.get(name), self.ltp_change.get(name)
        try:
            ltp, chg = float(ltp), float(chg)
        except (TypeError, ValueError):
            return None
        prev = ltp - chg
        return (round(chg, 2), round(chg / prev * 100, 2)) if prev else None

    # ------------------------------------------------------------------ orders file
    @staticmethod
    def _orders_file() -> str:
        return os.path.join(HERE, f"orders_{_now().strftime('%Y-%m-%d')}.csv")

    def _load_orders_today(self) -> list:
        try:
            with open(self._orders_file(), newline="", encoding="utf-8") as f:
                rows = [dict(r) for r in csv.DictReader(f)]
        except OSError:
            return []
        for i, r in enumerate(rows):
            r["id"] = i                                       # older files have no id column
            for k in ("entry", "exit", "points", "pnl"):
                r.setdefault(k, "--")
            r.setdefault("ltp_live", "")
            r.setdefault("sq", "")
            r.setdefault("c_trail", "")
            r.setdefault("bk", "")
        return rows

    def _save_order_row(self, row: dict):
        try:
            path = self._orders_file()
            new = not os.path.exists(path)
            fields = ORDER_FILE_COLUMNS
            if not new:
                with open(path, newline="", encoding="utf-8") as f:
                    fields = next(csv.reader(f), None) or ORDER_FILE_COLUMNS
            with open(path, "a", newline="", encoding="utf-8") as f:
                w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
                if new:
                    w.writeheader()
                w.writerow({k: row.get(k, "") for k in fields})
        except OSError:
            pass

    def _rewrite_orders_file(self):
        """Rewrites today's orders file (used when a dry-run exit is found, so it survives a restart)."""
        try:
            path = self._orders_file()
            tmp = path + ".tmp"
            with open(tmp, "w", newline="", encoding="utf-8") as f:
                w = csv.DictWriter(f, fieldnames=ORDER_FILE_COLUMNS, extrasaction="ignore")
                w.writeheader()
                for r in self.order_log:
                    row = {k: r.get(k, "") for k in ORDER_FILE_COLUMNS}
                    if r.get("_bk"):
                        row["bk"] = json.dumps(r["_bk"])
                    w.writerow(row)
            os.replace(tmp, path)
        except OSError as ex:
            self.log(f"Could not update the orders file ({ex}).")

    def add_order_row(self, sig, res):
        row = {
            "id": len(self.order_log), "time": _stamp(), "index": sig["index"], "opt": sig["opt"],
            "strike": sig["strike"], "kind": sig.get("kind_label", "Opening candle"), "bep": round(float(sig["bep"]), 2),
            "ltp": round(float(sig["ltp"]), 2), "status": ORDER_STATUS.get(res["status"], res["status"]),
            "detail": res["detail"] + (f" | {sig['entry_note']}" if sig.get("entry_note") else ""),
            "payload": json.dumps(res["payload"]),
            "expiry": sig.get("expiry") or "",
            "qty": (sig.get("params") or {}).get("qty") or config.AUTO_ORDER[sig["index"]]["qty"],
            "entry": "--", "exit": "--", "ltp_live": "", "points": "--", "pnl": "--",
            "c_sl": (sig.get("app_rules") or {}).get("c_sl", ""), "c_tgt": (sig.get("app_rules") or {}).get("c_tgt", ""),
            "c_done": "", "sq": "",
            "c_trail": (sig.get("app_rules") or {}).get("c_trail", ""),
            "bk": json.dumps(res["bk"]) if res.get("bk") else "", "ik": (res.get("bk") or {}).get("ik", ""),
            "filled_qty": "",
        }
        if res.get("bk"):
            row["_bk"] = res["bk"]
            if res["bk"].get("fill") is not None:          # sandbox: assumed filled when sent
                row["entry"] = res["bk"]["fill"]
        self.order_log.append(row)
        self._save_order_row(row)
        self.bump("orders")

    def open_pnl(self, o, booked=True):
        """(points, P&L) of a still-open position, worked out locally: (live LTP - Entry) x quantity.
        LTP = the 2 s batch (no extra API call); quantity = the filled units (live) or lots x lot size.
        With partial exits: P&L on the lots held, plus the booked part unless booked=False.
        None when closed or Entry / LTP unknown."""
        if not o or not self.is_open(o):
            return None
        entry = trade_tracker._f(o.get("entry"))
        ltp = self.option_ltp.get(self._opt_key(o))
        if ltp is None:
            ltp = trade_tracker._f(o.get("ltp_live"))
        if entry is None or ltp is None:
            return None
        units = trade_tracker._f(o.get("filled_qty")) or \
            (trade_tracker._f(o.get("qty")) or 1) * config.INDEXES.get(o.get("index"), {}).get("lot_size", 1)
        pts = round(ltp - entry, 2)
        st = self._bk(o)
        if st and st.get("out_qty"):                  # partial exits: open part on what is held + the realized part
            return pts, round(pts * positions.held(st) + (positions.parts_pnl(st) if booked else 0.0), 2)
        return pts, round(pts * units, 2)

    def display_rows(self) -> list:
        """Order Details rows, newest first (user, 1 Dec): every order, and right under it one row per partial exit
        (its lots, Entry = the fill, Exit = the partial price, points, P&L; closed). The order's own row then shows
        only the lots still held: open P&L on them, and after the final exit that exit price and its P&L (the
        orders file keeps the total). Rows are copies; the order row keeps its id (actions), part rows get
        "<id>-p<n>"."""
        out = []
        for o in reversed(self.order_log):
            row = dict(o)
            st = self._bk(o)
            parts = (st or {}).get("parts") or []
            fill = trade_tracker._f((st or {}).get("fill"))
            live = self.open_pnl(o, booked=False)
            row["open_points"], row["open_pnl"] = live if live else (None, None)
            ev = positions.entry_view(st)
            if ev and not ev["filled"] and ev["main"] is not None and trade_tracker._f(row.get("entry")) is None:
                # the typed limit price while the entry waits (user, 3 Dec)
                word = "stop" if st.get("etype") == bk.SL else "limit"
                row["entry"] = f"{word} {ev['main']}" + (" (waiting)" if ev["waiting"] else " (not filled)")
            part_rows = []
            if parts and fill is not None:
                lot = int(config.INDEXES.get(o.get("index"), {}).get("lot_size", 1) or 1)
                held = positions.held(st)
                if st.get("exit") is not None:            # closed: the last exit of the lots still held
                    ex = float(st["exit"])
                    row.update(exit=round(ex, 2), points=round(ex - fill, 2), pnl=round((ex - fill) * held, 2))
                row["kind"] = f"{o.get('kind', '')} · {held // lot} of {int(st.get('fill_qty') or 0) // lot} lots " \
                              "after partial exit"
                for n, pt in enumerate(parts, 1):
                    q, px = int(pt["qty"]), float(pt["price"])
                    part_rows.append({
                        "id": f"{o['id']}-p{n}", "partial": True, "time": str(pt.get("time") or "")[:8],
                        "index": o.get("index"), "opt": o.get("opt"), "strike": o.get("strike"),
                        "kind": f"↳ Partial exit · {q // lot} lot(s) of #{o['id']}", "bep": "", "ltp": "",
                        "entry": fill, "exit": round(px, 2), "ltp_live": "", "points": round(px - fill, 2),
                        "pnl": round((px - fill) * q, 2), "status": o.get("status"), "rules_text": "",
                        "detail": f"Partial exit of order #{o['id']} ({o.get('strike')}{o.get('opt')}): {q // lot} "
                                  f"lot(s) = {q} units @ {px:g} at {pt.get('time', '')}",
                        "sq_text": "", "sq_action": "", "pe_action": False, "cx_action": "", "md_action": False, "card_action": False,
                        "rules_edit": False, "open_points": None, "open_pnl": None})
            out.append(row)
            out.extend(reversed(part_rows))
        return out

    def pnl_summary(self, rows=None) -> dict:
        """Totals over the Order Details rows: closed = rows with a P&L (orders and partial exits), open = the
        lots still held (open P&L)."""
        rows = self.display_rows() if rows is None else rows
        closed = [r for r in rows if isinstance(r.get("pnl"), (int, float))]
        opens = [r for r in rows if not isinstance(r.get("pnl"), (int, float))
                 and isinstance(r.get("open_pnl"), (int, float))]
        pts = [r["points"] for r in closed if isinstance(r.get("points"), (int, float))]
        pnl, open_pnl = round(sum(r["pnl"] for r in closed), 2), round(sum(r["open_pnl"] for r in opens), 2)
        return {"orders": len(self.order_log), "closed": len(closed), "points": round(sum(pts), 2),
                "open": len(opens), "open_pnl": open_pnl, "pnl": pnl, "total": round(pnl + open_pnl, 2),
                "open_points": round(sum(r["open_points"] for r in opens
                                         if isinstance(r.get("open_points"), (int, float))), 2),
                "wins": sum(1 for r in closed if r["pnl"] > 0),
                "partials": sum(1 for r in closed if r.get("partial"))}

    def order_counts_text(self) -> str:
        """Dashboard "Orders today" line (user, 9 Dec): today's orders by status, e.g. "4 sent · 2 cancelled ·
        1 failed" (cancelled / failed orders are Upstox orders too, so they stay in the count)."""
        order = ("SENT", "DRY RUN", "sending", "CANCELLED", "FAILED", "BLOCKED")
        counts = {}
        for o in self.order_log:
            st = o.get("status") or "?"
            counts[st] = counts.get(st, 0) + 1
        keys = [k for k in order if k in counts] + sorted(k for k in counts if k not in order)
        return " · ".join(f"{counts[k]} {k.lower()}" for k in keys)

    def order_mode(self, o):
        """The order mode an order was placed in: its broker position's mode, else "dry" for a DRY RUN row."""
        st = self._bk(o)
        if st and st.get("mode"):
            return st["mode"]
        return "dry" if o.get("status") == "DRY RUN" else None

    def mode_pnl(self, mode=None) -> dict:
        """pnl_summary over the orders of one order mode (default: the current one; Dashboard, decision 58)."""
        mode = mode or config.BROKER_MODE
        ids = {str(o.get("id")) for o in self.order_log if self.order_mode(o) == mode}
        rows = [r for r in self.display_rows() if str(r.get("id")).split("-p")[0] in ids]
        return self.pnl_summary(rows)

    def header_pnl(self) -> dict:
        """The top bar's P&L chips (decision 118): today's total in the current mode (Live: Upstox's own figure
        when read, else this app's orders) and the open trades of that mode, combined, with each one's name."""
        mode = config.BROKER_MODE
        mp = self.mode_pnl(mode)
        acct = getattr(self, "acct_pnl", None) or {}
        total = acct["pnl"] if mode == "live" and acct.get("pnl") is not None else mp["total"]
        opens = []
        for o in self.order_log:
            if self.order_mode(o) != mode:
                continue
            x = self.open_pnl(o)
            if x:
                opens.append((f"{o.get('index', '')} {o.get('strike', '')}{o.get('opt', '')}".strip(), x[1]))
        return {"mode": mode, "total": round(total, 2), "open": round(sum(v for _, v in opens), 2),
                "trades": opens}

    def booked_pnl(self, o):
        """(P&L, lots) of an order's partial exits so far; None without any."""
        st = self._bk(o)
        if not st or not st.get("parts"):
            return None
        lot = int(config.INDEXES.get(o.get("index"), {}).get("lot_size", 1) or 1)
        return positions.parts_pnl(st), sum(int(p["qty"]) for p in st["parts"]) // lot

    def max_loss_state(self, name=None, mode=None) -> dict:
        """Max loss per day (Setup, default ₹2,000; 0 = off) in the current order mode (user, 8 Dec: Live too; one
        value for every mode): that mode's orders today, closed P&L + open P&L (incl. booked partial exits).
        `hit` = the loss reached the limit (⚡ asks first; orders nobody clicks are not placed; the 09:15 order is
        exempt). Open positions are left alone."""
        name = name or next(iter(config.AUTO_ORDER))
        mode = mode or config.BROKER_MODE
        limit = float(config.AUTO_ORDER.get(name, {}).get("max_loss_day", 2000) or 0)
        rows = [r for r in self.order_log if self.order_mode(r) == mode]
        closed = sum(r["pnl"] for r in rows if isinstance(r.get("pnl"), (int, float)))
        opn = sum(x[1] for x in (self.open_pnl(r) for r in rows if not isinstance(r.get("pnl"), (int, float))) if x)
        pnl = round(closed + opn, 2)
        active = limit > 0
        loss = round(max(0.0, -pnl), 2)
        return {"limit": limit, "pnl": pnl, "loss": loss, "active": active, "hit": active and loss >= limit,
                "mode": mode}

    def max_loss_text(self, name=None) -> str:
        m = self.max_loss_state(name)
        label = brokers.MODE_LABELS.get(m["mode"], m["mode"])
        return (f"Day loss ₹{m['loss']:,.0f} is past your max loss ₹{m['limit']:,.0f} "
                f"({label} orders, closed + open).")

    def ack_max_loss(self, name, row_id):
        """⚡ -> 'Place anyway' in the max-loss popup: this card may place (also a PENDING entry armed now)."""
        r = self.watches[name].get(row_id)
        if r is not None:
            r["loss_ok"] = _stamp()
            self.log(f"{name} {r.get('strike')}{r.get('opt')}: 'Place anyway' past the max loss per day "
                     f"({self.max_loss_text(name)})")

    def is_trade(self, o) -> bool:
        """A trade for Max trades/day (user, 8 Dec): an entry that filled (fully or in part) or still waits at the
        exchange (sent / Limit open / no reply being checked). Not: cancelled / expired unfilled Limits, rejected or
        failed orders."""
        st = self._bk(o)
        if not st or o.get("status") not in ("SENT", "DRY RUN"):
            return False
        if st.get("fill") is not None or float(st.get("fill_qty") or 0) > 0:
            return True
        if st.get("closed") or st.get("exit") is not None:
            return False
        return bool(positions.entry_open(st)) or (st.get("unsure") or {}).get("what") == "entry"

    def trades_state(self, mode=None) -> dict:
        """Max trades/day (Setup › Trading, default 5) for Sandbox / Live: today's trades in the current mode.
        `hit` = count ≥ limit: ⚡ asks first ('Place anyway'); orders nobody clicks are not placed (BLOCKED).
        Dry run is not counted."""
        mode = mode or config.BROKER_MODE
        limit = int(config.AUTO_ORDER_DAILY_LIMIT or 0)
        count = sum(1 for o in self.order_log if self.order_mode(o) == mode and self.is_trade(o))
        active = mode != "dry" and limit > 0
        return {"limit": limit, "count": count, "mode": mode, "active": active, "hit": active and count >= limit}

    def trades_text(self) -> str:
        t = self.trades_state()
        label = brokers.MODE_LABELS.get(t["mode"], t["mode"])
        return f"You have taken {t['count']} {label} trade(s) today (limit {t['limit']})."

    def ack_trades(self, name, row_id):
        """⚡ -> 'Place anyway' in the max-trades popup: this card may place (also a PENDING entry armed now)."""
        r = self.watches[name].get(row_id)
        if r is not None:
            r["count_ok"] = _stamp()
            self.log(f"{name} {r.get('strike')}{r.get('opt')}: 'Place anyway' past Max trades/day "
                     f"({self.trades_text()})")

    def check_day_limits(self):
        """One toast + notification + Log line when the max loss / max trades of the current mode is reached
        (again only after it went back under, or on a new day / mode)."""
        name = next(iter(config.AUTO_ORDER))
        seen = self.__dict__.setdefault("_limit_alerts", {})
        day = _now().strftime("%Y-%m-%d")
        ml, tr = self.max_loss_state(name), self.trades_state()
        label = brokers.MODE_LABELS.get(ml["mode"], ml["mode"])
        for key, hit, msg, title in (
                ("loss", ml["hit"], f"MAX LOSS reached: {label} day loss ₹{ml['loss']:,.0f} / {ml['limit']:,.0f}. "
                                    "New orders ask first; open positions are left alone.", "MAX LOSS reached"),
                ("trades", tr["hit"], f"{tr['count']} of {tr['limit']} {label} trades today: Max trades/day "
                                      "reached. New orders ask first.", "Max trades/day reached")):
            k = (day, ml["mode"], key)
            if hit and not seen.get(k):
                seen[k] = True
                self.log(msg)
                self.notify(msg, "warning", title)
            elif not hit and seen.get(k):
                seen[k] = False

        # ------------------------------------------------------------------ actions from the pages
    async def connect(self, token: str):
        token = (token or "").strip()
        if not token:
            self.connected, self.connection_text = False, "Token is empty"
            return False, self.connection_text
        self.client.access_token = token
        self.client.headers["Authorization"] = f"Bearer {token}"
        self.connection_text = "Testing..."
        ok, info = await run.io_bound(upstox_client.test_connection, token)
        self.connected = ok
        if ok:
            self.user_name, self.connection_text = info, f"Connected ({info})"
            settings_store.save_token(token, _now().strftime("%Y-%m-%d"))
            self.log("Upstox token verified and saved for today.")
            self.feed.set_token(token)
        else:
            self.connection_text = f"Connection failed - {info}"
            self.log(f"Token test failed: {info}")
        self.bump("settings")
        return ok, self.connection_text

    async def auto_connect(self):
        """At start: reconnect with today's saved token, if there is one."""
        self.restore_bep()                                # today's BEP CSV first: the first scan uses it
        token = settings_store.load_token(_now().strftime("%Y-%m-%d"))
        if not token:
            self.log("No saved Upstox token for today - enter it on the Setup page.")
            return
        self.log("Reconnecting with today's saved Upstox token...")
        ok, text = await self.connect(token)
        if not ok:
            self.connection_text += " (saved token rejected - enter a new one)"

    def forget_token(self):
        settings_store.forget_token()
        self.log("Saved Upstox token deleted from this computer.")

    def restore_bep(self):
        """At start: reload today's uploaded BEP CSV (saved at upload), so a restart does not fall back to
        calculated BEPs and the ATM window only. A file from another day is ignored."""
        day = _now().strftime("%Y-%m-%d")
        for name in self.monitors:
            saved = settings_store.load_bep_upload(name, day)
            if not saved:
                continue
            data, fname, at = saved
            ok, msg, _warns = bep.load_csv(data, fname, name)
            if not ok:
                self.log(f"{name} saved BEP CSV {fname} could not be restored: {msg}")
                continue
            try:                                          # keep the original upload time on Setup
                hh, mm = (int(x) for x in at.split(":"))
                bep._info_store(name)["loaded_at"] = _now().replace(hour=hh, minute=mm, second=0, microsecond=0)
            except (ValueError, AttributeError):
                pass
            self.bep_upload_text[name] = f"✅ {msg} (restored after restart)"
            self.log(f"{name} BEP CSV restored at start: {fname} ({bep._info_store(name)['count']} strikes, "
                     f"uploaded {at}).")
            self.monitors[name].reset_backfill()
            self.bump("board", "cards", "bep")

    def upload_bep(self, name, data: bytes, fname: str):
        ok, msg, _warns = bep.load_csv(data, fname, name)
        self.bep_upload_text[name] = ("✅ " if ok else "❌ ") + msg
        self.log(f"{name} BEP upload ({fname}): {msg}")
        if ok:
            now = _now()
            settings_store.save_bep_upload(name, data, fname, now.strftime("%Y-%m-%d"), now.strftime("%H:%M"))
            self.monitors[name].reset_backfill()
            self.log(f"{name} board reset; re-checking all candles since 09:15.")
            self.bump("board", "cards")
        self.bump("bep")
        return ok, msg

    def rescan(self):
        for mon in self.monitors.values():
            mon.reset_backfill()
        self.log("Manual rescan: re-scanning from 09:15 with the current window.")
        self.bump("board", "cards")

    def set_strike_count(self, n: int):
        config.STRIKES_EACH_SIDE = (int(n) - 1) // 2
        for mon in self.monitors.values():
            mon.force_recalc()
        self.log(f"Strike count set to {n}. {settings_store.save()}")
        self.bump("settings")

    def set_scan_interval(self, n: int):
        config.SCAN_INTERVAL_SECONDS = int(n)
        if self.scan_timer is not None:
            self.scan_timer.interval = int(n)
        self.log(f"Scan interval set to {n}s. {settings_store.save()}")
        self.bump("settings")

    def set_daily_limit(self, n: int):
        config.AUTO_ORDER_DAILY_LIMIT = max(1, int(n))
        settings_store.save()
        self.bump("settings")

    def toggle_alerts(self):
        config.ALERTS_PAUSED = not config.ALERTS_PAUSED
        self.log("Alerts PAUSED" if config.ALERTS_PAUSED else "Alerts RESUMED")
        self.bump("settings")

    def toggle_algo_pause(self):
        config.AUTO_ORDER_PAUSED = not config.AUTO_ORDER_PAUSED
        self.log("Algo trade PAUSED: no new entry orders." if config.AUTO_ORDER_PAUSED
                 else "Algo trade RESUMED: entry orders allowed again.")
        self.bump("settings")

    def save_order_defaults(self, name, nums: dict) -> str:
        """Setup > Order defaults (quantity, Target / SL / trail, per-type targets, 09:15 values, max SL)."""
        config.AUTO_ORDER[name].update(**nums)
        saved = settings_store.save()
        self.log(f"{name} order defaults saved. {saved}")
        self.bump("settings")
        return saved

    # ------------------------------------------------------------------ broker orders (PR 2)
    def _make_broker(self):
        """The broker for the current Setup mode (brokers.create is the one place that picks the adapter)."""
        return brokers.create(config.BROKER_MODE, broker=config.BROKER["broker"],
                              live_token_fn=lambda: self.client.access_token,
                              sandbox_token_fn=lambda: self.sandbox_token,
                              algo_name=config.BROKER["algo_name"],
                              market_protection=int(config.BROKER["market_protection"]))

    def set_broker_mode(self, mode: str):
        if mode not in brokers.MODES:
            return
        config.BROKER_MODE = mode
        config.AUTO_ORDER_DRY_RUN = mode == "dry"
        self.broker = self._make_broker()
        self.log(f"Order mode: {brokers.MODE_LABELS[mode]} ({self.broker.name}"
                 + (", sandbox" if mode == "sandbox" else "") + ")."
                 + (" Orders placed in another mode keep their state but are not managed now." if any(
                     self._bk(o) and not self._bk(o).get("closed") for o in self.order_log) else ""))
        self.bump("broker", "settings")

    def set_start_mode(self, mode: str) -> str:
        """Setup "Start in": the order mode after every start / restart (decision 69), saved in settings.json."""
        if mode not in brokers.MODES:
            return "Unknown mode."
        config.BROKER_START_MODE = mode
        saved = settings_store.save()
        self.log(f"Start in: {brokers.MODE_LABELS[mode]} (the order mode after every restart / update.sh). {saved}")
        self.bump("broker", "settings")
        return f"The app will start in {brokers.MODE_LABELS[mode]}. {saved}"

    def save_broker_settings(self, market_protection: int, algo_name: str) -> str:
        config.BROKER.update(market_protection=int(market_protection), algo_name=(algo_name or "").strip())
        self.broker = self._make_broker()
        saved = settings_store.save()
        self.log(f"Broker settings: market protection {config.BROKER['market_protection']}, algo name "
                 f"{config.BROKER['algo_name'] or '(none)'}. {saved}")
        self.bump("broker")
        return saved

    def save_sandbox_token(self, token: str) -> str:
        token = (token or "").strip()
        if not token:
            return "Sandbox token is empty."
        self.sandbox_token, self.sandbox_saved = token, _now().strftime("%Y-%m-%d")
        ok = settings_store.save_sandbox_token(token, self.sandbox_saved)
        self.log("Upstox sandbox token saved." if ok else "Could not save the sandbox token file (kept in memory).")
        self.bump("broker")
        return "Sandbox token saved (valid 30 days from when Upstox generated it)."

    def forget_sandbox_token(self):
        settings_store.forget_sandbox_token()
        self.sandbox_token = self.sandbox_saved = None
        self.log("Upstox sandbox token deleted from this computer.")
        self.bump("broker")

    def sandbox_token_text(self) -> str:
        if not self.sandbox_token:
            return "No sandbox token saved."
        try:
            age = (_now().date() - datetime.strptime(self.sandbox_saved, "%Y-%m-%d").date()).days
            left = 30 - age
            return f"Sandbox token saved on {self.sandbox_saved}" + (
                f" (about {left} day(s) left)" if left > 0 else " - probably EXPIRED: generate a new one")
        except (TypeError, ValueError):
            return "Sandbox token saved."

    async def option_key(self, name, strike, opt):
        """(instrument_key, error) of a current-expiry option."""
        mon = self.monitors[name]
        if not self.connected:
            return None, "connect Upstox first (Setup > Upstox): the option key and LTP come from it"
        if not mon.expiry:
            return None, "no expiry known yet - wait for the first scan after connecting"
        mapping, err = await run.io_bound(market_utils.option_instrument_keys, self.client, mon.expiry,
                                          config.INDEXES[name]["underlying_key"])
        ik = (mapping or {}).get(int(strike), {}).get(opt)
        return (ik, None) if ik else (None, err or f"{strike}{opt} not found for expiry {mon.expiry}")

    def _test_row(self, order_id):
        return next((t for t in self.test_orders if t["id"] == order_id), None)

    def _test_log(self, text, ok=True):
        self.log(f"[Broker test · {brokers.MODE_LABELS[config.BROKER_MODE]}] {text}")
        self.bump("broker")
        return ok, text

    async def test_place(self, name, strike, opt, lots, side, order_type, price=None, trigger=None):
        """Setup "Test order": places one order through the current broker. Returns (ok, text)."""
        ik, err = await self.option_key(name, strike, opt)
        if not ik:
            return self._test_log(f"not sent: {err}", False)
        ltp = await self.quote_option(name, strike, opt)
        qty = int(lots) * int(config.INDEXES[name]["lot_size"])
        req = bk.OrderRequest(ik, side, qty, order_type, price=float(price or 0), trigger_price=float(trigger or 0),
                              tag=f"BEP-TEST-{_now().strftime('%H%M%S')}", symbol=f"{name} {int(strike)} {opt}",
                              ref_price=ltp)
        res = await run.io_bound(self.broker.place, req)
        mode = config.BROKER_MODE
        if not res.ok:
            return self._test_log(f"{bk.describe(req)}: FAILED - {res.message}"
                                  + (f" ({res.code})" if res.code else ""), False)
        for oid in res.order_ids:
            self.test_orders.insert(0, {"id": oid, "time": _stamp(), "mode": mode, "name": name,
                                        "strike": int(strike), "opt": opt, "key": ik, "side": side, "qty": qty,
                                        "type": order_type, "price": req.price, "trigger": req.trigger_price,
                                        "tag": req.tag, "status": bk.SENT, "filled": 0, "avg": 0.0,
                                        "msg": res.message})
        del self.test_orders[50:]
        for oid in res.order_ids:
            await self.test_status(oid, quiet=True)
        return self._test_log(f"{bk.describe(req)}: placed, order id {', '.join(res.order_ids)} (LTP {ltp})")

    async def test_status(self, order_id, quiet=False):
        t = self._test_row(order_id)
        if not t:
            return False, "unknown test order"
        if t["mode"] != config.BROKER_MODE:
            return False, f"this order was placed in {brokers.MODE_LABELS[t['mode']]} mode"
        if config.BROKER_MODE == "dry":                 # move the paper order on with a fresh LTP
            ltp = await self.quote_option(t["name"], t["strike"], t["opt"])
            self.broker.on_ltp(t["key"], ltp)
        st = await run.io_bound(self.broker.status, order_id)
        if st.status != bk.UNKNOWN:
            t.update(status=st.status, filled=st.filled_qty, avg=st.avg_price, msg=st.message or t["msg"],
                     type=st.order_type or t["type"], price=st.price or t["price"],
                     trigger=st.trigger_price or t["trigger"])
        else:
            t["msg"] = st.message
        self.bump("broker")
        text = f"{order_id}: {st.status}" + (f" {st.filled_qty} @ {st.avg_price:.2f}" if st.filled_qty else "") + (
            f" - {st.message}" if st.message else "")
        return (True, text) if quiet else self._test_log(text, st.status != bk.UNKNOWN)

    async def test_modify(self, order_id, order_type, price=None, trigger=None):
        t = self._test_row(order_id)
        if not t or t["mode"] != config.BROKER_MODE:
            return False, "this order belongs to another mode"
        res = await run.io_bound(lambda: self.broker.modify(
            order_id, order_type=order_type, price=None if price in (None, "") else float(price),
            trigger_price=None if trigger in (None, "") else float(trigger)))
        if res.ok:
            t.update(type=order_type, msg=res.message)
            if price not in (None, ""):
                t["price"] = float(price)
            if trigger not in (None, ""):
                t["trigger"] = float(trigger)
            await self.test_status(order_id, quiet=True)
        return self._test_log(f"modify {order_id} -> {order_type}"
                              + (f" price {float(price):.2f}" if price not in (None, "") else "")
                              + (f" trigger {float(trigger):.2f}" if trigger not in (None, "") else "")
                              + (": done" if res.ok else f": FAILED - {res.message}"), res.ok)

    async def test_cancel(self, order_id):
        t = self._test_row(order_id)
        if not t or t["mode"] != config.BROKER_MODE:
            return False, "this order belongs to another mode"
        res = await run.io_bound(self.broker.cancel, order_id)
        if res.ok:
            t["msg"] = res.message
            if config.BROKER_MODE == "sandbox":         # no status call in the sandbox
                t["status"] = bk.CANCELLED
            await self.test_status(order_id, quiet=True)
        return self._test_log(f"cancel {order_id}: " + ("done" if res.ok else f"FAILED - {res.message}"), res.ok)

    async def test_exit(self, order_id):
        t = self._test_row(order_id)
        if not t or t["mode"] != config.BROKER_MODE:
            return False, "this order belongs to another mode"
        if config.BROKER_MODE == "dry":
            ltp = await self.quote_option(t["name"], t["strike"], t["opt"])
            self.broker.on_ltp(t["key"], ltp)
        res = await run.io_bound(self.broker.exit_by_tag, t["tag"])
        return self._test_log(f"exit tag {t['tag']}: " + (f"done, order id {', '.join(res.order_ids)}" if res.ok
                                                          else f"FAILED - {res.message}"), res.ok)

    # ------------------------------------------------------------------ common price watch
    @staticmethod
    def default_target(name, kind: str):
        """(type, value) a new Order Management row starts with: kind 'pair', 'star' or 'manual'."""
        cfg = config.AUTO_ORDER[name]
        return cfg.get("tgt_type", "POINT"), float(cfg.get(f"tgt_{kind}", cfg.get("tgt", 50)))

    def row_target(self, name, r):
        """Default Target of a row = the CURRENT Setup value for its type (read when the order is placed, so a Setup
        change also applies to rows added earlier). A row's own Target is its c_tgt rule (popup on the card)."""
        kind = {"star": "star", "pair": "pair", "manual": "manual"}.get(r.get("source"), "same")
        return self.default_target(name, kind)

    @staticmethod
    def setup_trail(name) -> dict:
        cfg = config.AUTO_ORDER[name]
        return {"on": bool(cfg.get("trail")), "type": cfg.get("trail_type", "LTP"),
                "trigger": float(cfg.get("trail_trigger", 20)), "point": float(cfg.get("trail_point", 1)),
                "gap": float(cfg.get("trail_gap", 20))}

    def row_trail(self, name, r) -> dict:
        """Trailing SL of a card: its own (c_trail, set on the card) or the current Setup values."""
        return r.get("c_trail") or self.setup_trail(name)

    def set_watch_trail(self, name, row_id, trail) -> bool:
        ok = self.watches[name].set_trail(row_id, trail)
        if ok:
            r = self.watches[name].get(row_id)
            what = f"{r.get('strike') or ''}{r.get('opt') or ''}".strip() or f"row {row_id}"
            if trail is None:
                self.log(f"{name} {what}: trailing SL back to Setup.")
            else:
                self.log(f"{name} {what}: trailing SL " + (
                    f"ON ({trail['type']}, trigger {trail['trigger']:g}, gap {trail['gap']:g}, point {trail['point']:g})"
                    if trail["on"] else "OFF") + " for this card.")
            self.bump("watch")
        return ok

    def add_pair(self, name, ce_strike, pe_strike, ce_price, pe_price, buffer, tf, mode=None, trig_on="close",
                 auto_open=False, tf_sec=None):
        r = self.watches[name].add_pair(ce_strike, pe_strike, ce_price, pe_price, buffer, tf, _now(), mode, trig_on,
                                        auto_open, tf_sec)
        self.log(f"{name} Order Management: pair added {CommonWatch.pair_title(r)}, buffer {buffer:g}, "
                 f"{CommonWatch.tf_label(r)}, "
                 f"trigger on {'live LTP' if trig_on == 'ltp' else 'candle close'}"
                 + (f", AUTO ORDER (09:15 rule from the open, then the Pair rule {config.PAIR_AUTO_TO[:5]}-{config.EOD_EXIT_TIME})"
                    if auto_open else "")
                 + (", STOP-LIMIT order." if mode == "stoplimit" else ", LIMIT order." if mode == "limit" else ", strategy order."))
        self.bump("watch")

    def set_watch_auto(self, name, row_id, on) -> bool:
        ok = self.watches[name].set_auto(row_id, on)
        if ok:
            r = self.watches[name].get(row_id)
            self.log(f"{name} Pair {CommonWatch.pair_title(r)}: Auto order " + ("ON" if on else "OFF") + ".")
            self.bump("watch")
        return ok

    async def auto_place(self, name, row_id):
        """Pair "Auto at 09:15": the leg that crossed above its price is ordered at once, with the row's own order
        type and Target / SL / Trail (else the Setup defaults). Nobody answers popups, so: the same option already
        open -> skipped (alert); Stop-limit with the LTP at / above the trigger -> skipped; the ⚡ warnings are only
        logged. Pause algo / max trades per day / max loss per day block it as usual (BLOCKED, ⚡ can be pressed)."""
        cw = self.watches[name]
        r = cw.get(row_id)
        if not r or r["status"] != "triggered" or r.get("order_status") in ORDER_LOCKED + ("PENDING",):
            return None
        head = f"{name} AUTO ORDER Pair {CommonWatch.pair_title(r)}: {r['strike']}{r['opt']}"
        if _now().strftime("%H:%M") >= config.EOD_EXIT_TIME:    # no new automatic orders from the exit time
            self.log(f"{head} NOT placed - after {config.EOD_EXIT_TIME}; the card stays TRIGGERED.")
            return None
        ltp = self.row_live_ltp(name, r)

        def skip(why):
            self.log(f"{head} NOT placed - {why}. The card stays TRIGGERED (⚡ to place it yourself).")
            self.notify(f"{head} NOT placed: {why}", "negative", f"{name} auto order")
            return None
        others = self.open_on_option(name, r["strike"], r["opt"])
        key = (name, int(r["strike"]), r["opt"])
        others += [o for o in self.order_log if o not in others and self._opt_key(o) == key
                   and o.get("status") in ("SENT", "DRY RUN") and positions.entry_open(self._bk(o))]   # entry sent, not filled yet
        if others:
            return skip(f"{r['strike']}{r['opt']} already has an open order ({', '.join(self.order_label(o) for o in others)})")
        cfg = config.AUTO_ORDER[name]
        warns = []
        sl = exit_rules.parse(r.get("c_sl")) or {"type": cfg.get("sl_type"), "value": cfg.get("sl")}
        if sl.get("type") in ("LTP", "CANDLE") and ltp is not None and sl.get("value") is not None \
                and not exit_rules.ref_of(sl) and float(sl["value"]) >= ltp:
            warns.append(f"SL {float(sl['value']):g} is at or above the LTP {ltp:.2f}")
        if exit_rules.is_none(exit_rules.parse(r.get("c_tgt"))) and not self.row_trail(name, r)["on"]:
            warns.append("Target None and trailing SL OFF")
        if warns:
            self.log(f"{head}: placed without asking (auto); warnings: " + "; ".join(warns) + ".")
        if r.get("entry_mode") == "limit":
            trigger = self.stop_prices(r)[0]
            if trigger and ltp is not None and ltp >= trigger:
                return skip(f"Stop-limit trigger {trigger:.2f} is already at or below the LTP {ltp:.2f}")
            self.log(f"{head}: {CommonWatch.auto_why(r)} (LTP {ltp}) - sending the "
                     + ("stop-limit" if trigger else "limit") + " order.")
            res = await self.place_limit_order(name, row_id)
        elif r.get("entry_price"):
            ok, msg = self.arm_watch_entry(name, row_id)
            self.log(f"{head}: {CommonWatch.auto_why(r)} - entry price armed: {msg}")
            self.notify(f"{head}: entry {'armed' if ok else 'NOT armed'} - {msg}", "positive" if ok else "negative",
                        f"{name} auto order")
            return None
        else:
            res = await self.place_watch_order(name, row_id, fill_ltp=ltp,
                                               entry_note=f"Auto order: {CommonWatch.auto_why(r)}, LTP {ltp}")
        if res:
            st = ORDER_STATUS.get(res["status"], res["status"].upper())
            self.log(f"{head}: {st}.")
            self.notify(f"{head} {st}" + (f" ({res.get('detail')})" if res["status"] in ("blocked", "failed") else ""),
                        {"sent": "positive", "dry_run": "info"}.get(res["status"], "negative"), f"{name} auto order")
        return res

    def set_watch_mode(self, name, row_id, mode) -> bool:
        """Card order type: "limit" (LIMIT or, with a trigger, SL BUY at the exchange) or None (market entry)."""
        ok = self.watches[name].set_mode(row_id, mode)
        if ok:
            r = self.watches[name].get(row_id)
            what = CommonWatch.pair_title(r) if r.get("kind") == "pair" and not r.get("opt") else f"{r['strike']}{r['opt']}"
            t, p = self.stop_prices(r)
            self.log(f"{name} {what}: order type " + (
                ("STOP-LIMIT " + (f"trigger {t:.2f} limit {p:.2f}" if t else "at the fired leg's price")
                 if mode == "stoplimit" else
                 "LIMIT" + (f" at {r['entry_price']:.2f}" if r.get("entry_price") else " at the fired leg's price"))
                if mode in ("limit", "stoplimit") else "strategy order") + ".")
            self.bump("watch")
        return ok

    async def row_bep(self, name, r):
        """BEP behind a card, for the "far above BEP" warning (PR #43): a ⭐ card's level, a BEP cross Pair's
        fired leg BEP, or a Manual Entry strike's BEP (uploaded CSV, else calculated). None for other cards."""
        if r.get("source") == "star" or (r.get("auto") == "cross" and r.get("opt")):
            return float(r["price"]) if r.get("price") else None
        if r.get("source") == "manual" and self.connected and r.get("strike"):
            mon = self.monitors.get(name)
            try:
                v, _src = await run.io_bound(mon.get_bep, self.client, int(r["strike"]))
            except Exception:
                return None
            return float(v) if v is not None else None
        return None

    @staticmethod
    def is_stop(r) -> bool:
        """Stop-limit card (SL BUY): Manual with a trigger, or a card in Stop-limit mode."""
        return r.get("entry_mode") == "limit" and bool(r.get("entry_trigger") or r.get("entry_stop"))

    @staticmethod
    def stop_prices(r):
        """(trigger, limit) of a stop-limit card. The trigger defaults to the row's level (a Pair: the fired leg's
        price, known once it fired), the limit to trigger + STOP_LIMIT_GAP. (None, None) while unknown."""
        if not Engine.is_stop(r):
            return None, None
        t = r.get("entry_trigger") or (r.get("price") if r.get("source") != "manual" else None)
        if not t:
            return None, None
        p = r.get("entry_price") if r.get("entry_trigger") else None
        return round(float(t), 2), round(float(p) if p else float(t) + config.STOP_LIMIT_GAP, 2)

    @staticmethod
    def limit_price(r):
        """Price a limit card is sent at: its Entry Price, else the row's level (Pair: the fired leg's price).
        A Manual Entry card always has its own price."""
        if Engine.is_stop(r):
            return Engine.stop_prices(r)[1]
        p = r.get("entry_price")
        if not p and r.get("source") != "manual":
            p = r.get("price")
        return float(p) if p else None

    def row_qty(self, name, r) -> int:
        """Lots for an Order Management row: its own value, else the Setup quantity."""
        return int(r.get("qty") or config.AUTO_ORDER[name]["qty"])

    def set_watch_qty(self, name, row_id, lots) -> bool:
        ok = self.watches[name].set_qty(row_id, lots)
        if ok:
            self.log(f"{name} Order Management row {row_id}: quantity set to {int(lots)} lot(s).")
            self.bump("watch")
        return ok

    def edit_watch(self, name, row_id, tf, price, pe_price=None, buffer=None, trig_on=None, tf_sec=None) -> bool:
        ok = self.watches[name].edit(row_id, tf, price, pe_price, buffer, trig_on, tf_sec)
        if ok:
            r = self.watches[name].get(row_id)
            what = CommonWatch.pair_title(r) + f", buffer {r['buffer']:g}" if r.get("kind") == "pair" else \
                f"{r['strike']}{r['opt']} @ {r['price']:g}"
            self.log(f"{name} Order Management row {row_id} edited: {what} ({CommonWatch.tf_label(r)}).")
            self.bump("watch")
        return ok

    def row_order(self, r):
        """The Order Details row placed from this Order Management row, or None."""
        oid = r.get("order_id")
        if oid is None or oid == "":
            return None
        return next((o for o in self.order_log if o["id"] == oid), None)

    async def refresh_option_ltps(self):
        """One batched Upstox LTP call for every option shown on the Order Management cards (both legs of a pair)."""
        if not self.connected or self._opt_ltp_busy or not market_utils.is_market_open():
            return
        wanted = set()
        for name in self.card_indexes():
            for r in self.watches[name].rows:
                if r.get("kind") == "pair":
                    wanted.update({(name, r["ce_strike"], "CE"), (name, r["pe_strike"], "PE")})
                elif r.get("strike") is not None:
                    wanted.add((name, int(r["strike"]), r["opt"]))
        for name in self.active():                   # BEP Pair cross rows still being watched
            for c in self.monitors[name].cross.rows:
                if c["status"] == "watching":
                    wanted.update({(name, c["up"]["strike"], c["up"]["opt"]), (name, c["dn"]["strike"], c["dn"]["opt"])})
        for o in self.order_log:                     # limit orders / app trails keep their live LTP without a card
            if o.get("index") in self.monitors and (self.entry_open(o) or self.is_open(o)):
                wanted.add((o["index"], int(float(o["strike"])), o["opt"]))
        wanted.update(self.form_options())           # the Manual Entry form's option (user, 8 Dec)
        for name in self.card_indexes():             # decision 114: the strike a pending entry waits on
            for r in self.watches[name].rows:
                w = (r.get("pending") or {}).get("watch") if r.get("order_status") == "PENDING" else None
                if w:
                    wanted.add((name, int(w["strike"]), w["opt"]))
        for o in self.order_log:                     # decision 104: the other strike of an open Target-touch order
            ref = self._touch_key(o)
            if ref and self.is_open(o) and ref[0] in self.monitors:
                wanted.add(ref)
        for name in self.active():                   # BEP Support > Near BEP: ATM +- 2 strikes, CE and PE
            nifty = (getattr(self, "ltp", None) or {}).get(name)
            if nifty:
                _atm, ks = near_bep.atm_strikes(nifty, config.INDEXES[name]["strike_interval"])
                wanted.update((name, k, o) for k in ks for o in ("CE", "PE"))
        if not wanted:
            return
        self._opt_ltp_busy = True
        try:
            keys = {}
            for name in {w[0] for w in wanted}:
                mon = self.monitors[name]
                if not mon.expiry:
                    continue
                mapping, _err = await run.io_bound(market_utils.option_instrument_keys, self.client, mon.expiry,
                                                   config.INDEXES[name]["underlying_key"])
                for w in wanted:
                    ik = (mapping or {}).get(w[1], {}).get(w[2]) if w[0] == name else None
                    if ik:
                        keys[ik] = w
            if not keys:
                return
            self.feed.set_keys(keys)                 # the live feed follows the same options
            self.option_ik = {w: ik for ik, w in keys.items()}
            ltps = {}
            for ik in keys:                          # live feed first; the REST call only for what it lacks
                v = self.feed.ltp(ik)
                if v is not None:
                    ltps[ik] = v
            missing = [ik for ik in keys if ik not in ltps]
            if missing:
                rest, _err = await run.io_bound(self.client.fetch_ltp, missing)
                ltps.update(rest or {})
            if ltps:
                self.option_ltp_at = _now()
                self.ltp_source = "REST" if missing else "feed"
            for ik, v in (ltps or {}).items():
                w = keys.get(ik) or keys.get(ik.replace(":", "|"))
                if w:
                    self.option_ltp[w] = round(float(v), 2)
            moved = False                            # Order Details: open orders follow the same 2 s LTP
            for o in self.order_log:
                v = self.option_ltp.get(self._opt_key(o))
                if v is not None and self.is_open(o) and o.get("ltp_live") != v:
                    o["ltp_live"] = v
                    moved = True
            if moved:
                self.bump("orders")
        except Exception as ex:
            self.log(f"Order Management LTP error: {ex}")
        finally:
            self._opt_ltp_busy = False

    def remove_watch(self, name, row_id):
        self.watches[name].remove(row_id)
        self.bump("watch")

    async def cancel_dead_limits(self, name):
        """A card that turned FAILED / EXITED cancels its limit order if it is still open at the exchange
        (a filled part stays, protected by the app SL / Target)."""
        for r in list(self.watches[name].rows):
            if r["status"] not in ("failed", "exited"):
                continue
            o = self.row_order(r)
            if o is not None and self.entry_cancellable(o):
                await self.cancel_limit(o["id"], f"card {r['status'].upper()}")

    def order_live(self, o) -> bool:
        """A placed order that is not finished: a position held, or its entry still waiting / being checked at the
        exchange (no exit, not cancelled / rejected)."""
        st = self._bk(o) if o else None
        return bool(st) and o.get("status") in ("SENT", "DRY RUN") and not st.get("closed")

    def row_order_live(self, r) -> bool:
        """The card's order is still live: the card can't be deleted (user, 9 Dec)."""
        o = self.row_order(r) if r else None
        return o is not None and self.order_live(o)

    def has_card(self, o) -> bool:
        cw = self.watches.get(o.get("index"))
        return bool(cw) and any(r.get("order_id") == o["id"] for r in cw.rows)

    def card_restorable(self, o) -> bool:
        """A live order with no Order Management card (deleted before the lock, user 9 Dec): Show card."""
        return self.order_live(o) and o.get("index") in self.watches and not self.has_card(o)

    def restore_card(self, order_id) -> str:
        """Rebuilds a Manual Entry card linked to this live order (Order Details > Show card). The card shows the
        order's Entry / SL / Target / trail / P&L and its Square off / Partial exit, like the card that was deleted."""
        o = next((x for x in self.order_log if x["id"] == order_id), None)
        if o is None or not self.card_restorable(o):
            return ""
        st = self._bk(o) or {}
        et = st.get("etype") or bk.MARKET
        lim = et != bk.MARKET
        lots = int(trade_tracker._f(o.get("qty")) or 1)
        cw = self.watches[o["index"]]
        r = cw.add_manual(int(float(o["strike"])), o["opt"], lots,
                          float(st.get("eprice") or 0) if lim else None, _now(), "limit" if lim else None,
                          float(st.get("etrig") or 0) if et == bk.SL else None)
        r.update(order_status=o["status"], order_id=o["id"], restored=True,
                 trig_time=str(o.get("time") or r["trig_time"])[:5])
        cw.save()
        self.log(f"{o['index']} {o['strike']}{o['opt']}: card shown again on Manual Entry for order "
                 f"{self.order_label(o)} (its card was deleted while the order was open).")
        self.bump("watch")
        return f"{o['strike']}{o['opt']}: card shown again on Order Management › Manual Entry."

    async def delete_watch(self, name, row_id):
        """Deletes a card; an app-side pending entry (nothing sent) simply stops. A card whose order is live
        (position held, or a Limit / Stop-limit entry still waiting) is NOT deleted (user, 9 Dec: a card was deleted
        by accident with its order open): square off or cancel the order first. Returns True when deleted."""
        r = self.watches[name].get(row_id)
        if r is not None and self.row_order_live(r):
            self.log(f"{name} {r.get('strike')}{r.get('opt') or ''}: card not deleted - its order is still open "
                     "(square off or cancel it first).")
            return False
        self.remove_watch(name, row_id)
        return True

    # ------------------------------------------------------------------ entry at a price (Order Management cards)
    @staticmethod
    def _row_key(name, r):
        return (name, int(r["strike"]), r["opt"]) if r.get("strike") is not None and r.get("opt") else None

    def row_live_ltp(self, name, r):
        k = self._row_key(name, r)
        return self.option_ltp.get(k) if k else None

    FORM_LTP_KEEP = 10                               # s: a form option stays in the batch this long after its last touch

    def watch_form_option(self, name, strike, opt):
        """The Manual Entry form shows this option's LTP (user, 8 Dec: it only changed on ↻): it joins the 2 s LTP
        batch / live feed while the form touches it (every second), and drops out FORM_LTP_KEEP s after."""
        forms = self.__dict__.setdefault("form_ltp", {})
        forms[(name, int(strike), opt)] = time.monotonic() + self.FORM_LTP_KEEP

    def form_options(self) -> set:
        forms = getattr(self, "form_ltp", None) or {}
        now = time.monotonic()
        for k in [k for k, until in forms.items() if until < now]:
            del forms[k]
        return {k for k in forms if k[0] in self.monitors}

    async def quote_option(self, name, strike, opt):
        """Fresh LTP for one option (also stored for the cards). None when unavailable."""
        mon = self.monitors[name]
        if not self.connected or not mon.expiry:
            return self.option_ltp.get((name, int(strike), opt))
        try:
            mapping, _err = await run.io_bound(market_utils.option_instrument_keys, self.client, mon.expiry,
                                               config.INDEXES[name]["underlying_key"])
            ik = (mapping or {}).get(int(strike), {}).get(opt)
            if ik:
                ltps, _err = await run.io_bound(self.client.fetch_ltp, [ik])
                v = (ltps or {}).get(ik) or (ltps or {}).get(ik.replace("|", ":"))
                if v is not None:
                    self.option_ltp[(name, int(strike), opt)] = round(float(v), 2)
        except Exception as ex:
            self.log(f"{name} {strike}{opt} quote error: {ex}")
        return self.option_ltp.get((name, int(strike), opt))

    def add_common_pair(self, name, strike, price):
        """Black-Scholes › Common price '+ Pair' (user, 9 Dec): a Pair card CE K / PE K at the common price,
        buffer 0, 5 min candle close, strategy order, Auto order OFF (nothing is sent; ⚡ on the card). Not added
        when a Pair card with the same strikes and price is still waiting / triggered and not placed.
        Returns (row, added)."""
        K, price = int(strike), round(float(price), 2)
        for r in self.watches[name].rows:
            if (r.get("kind") == "pair" and r.get("ce_strike") == K and r.get("pe_strike") == K
                    and abs(float(r.get("ce_price") or 0) - price) < 0.001
                    and r.get("status") in ("watching", "triggered") and not r.get("order_status")
                    and not r.get("order_id") and not r.get("expired")):
                return r, False
        self.add_pair(name, K, K, price, price, 0.0, 5)
        self.log(f"{name} {K}CE / {K}PE: Pair card added from Black-Scholes › Common price at {price:.2f} "
                 "(nothing sent; ⚡ on the card).")
        return self.watches[name].rows[-1], True

    def add_level_card(self, name, strike, opt, price, sl_pts=None):
        """Black-Scholes › Levels click (decision 81): a Manual Entry card for this leg with the Setup lots, the entry
        price = the leg's price at the level (the app waits for the LTP once armed) and a CANDLE 5m SL at
        price − sl_pts (the user's SL, no gap). Nothing is sent. Not added again while an unplaced card for the same
        leg and price is there. Returns (row, added)."""
        K, price = int(strike), round(float(price), 2)
        pts = config.LEVEL_SL_PTS if sl_pts is None else float(sl_pts)
        for r in self.watches[name].rows:
            if (r.get("source") == "manual" and r.get("strike") == K and r.get("opt") == opt
                    and abs(float(r.get("entry_price") or 0) - price) < 0.001 and r.get("status") == "triggered"
                    and not r.get("order_status") and not r.get("order_id") and not r.get("expired")):
                return r, False
        sl = exit_rules.make_rule("sl", "CANDLE", round(price - pts, 2), 5) if price - pts > 0 else None
        lots = int(config.AUTO_ORDER[name].get("qty", 1) or 1)
        r = self.add_manual(name, K, opt, lots, entry_price=price, sl=sl)
        self.log(f"{name} {K}{opt}: Manual Entry card from Black-Scholes › Levels at {price:.2f}"
                 + (f", SL 5-min close below {price - pts:.2f}" if sl else "") + " (nothing sent; arm or ⚡ on the card).")
        return r, True

    def set_levels(self, levels) -> str:
        """Black-Scholes › Levels: the saved NIFTY levels (decision 81)."""
        config.LEVELS = [round(float(x), 2) for x in levels]
        saved = settings_store.save()
        self.log("Levels: " + (", ".join(f"{x:,.2f}" for x in config.LEVELS) or "none") + f". {saved}")
        self.bump("levels")
        return saved

    def set_level_opts(self, sl_pts=None, rate_zero=None) -> str:
        """Black-Scholes › Levels: SL points below the leg's price and the rate-0 switch (decision 81), saved."""
        if sl_pts is not None:
            v = round(float(sl_pts), 2)
            if not 0 <= v <= 100:
                return "SL points must be between 0 and 100."
            config.LEVEL_SL_PTS = v
        if rate_zero is not None:
            config.LEVEL_RATE_ZERO = bool(rate_zero)
        saved = settings_store.save()
        self.bump("levels")
        return saved

    def pick_manual(self, name, strike, opt):
        """Near BEP mini panel click (user, 2 Dec): a Market Manual Entry card for this option with the Setup
        lots, unless an unplaced Manual card for it is already there. Returns (row, added)."""
        cw = self.watches[name]
        for r in cw.rows:
            if (r.get("source") == "manual" and r.get("strike") == int(strike) and r.get("opt") == opt
                    and r.get("status") == "triggered" and not r.get("order_status") and not r.get("order_id")
                    and not r.get("expired")):
                return r, False
        lots = int(config.AUTO_ORDER[name].get("qty", 1) or 1)
        r = self.add_manual(name, int(strike), opt, lots)
        self.log(f"{name} {strike}{opt}: added from the Near BEP mini panel (Market, not placed; ⚡ on the card).")
        return r, True

    def add_manual(self, name, strike, opt, lots, entry_price=None, mode=None, trigger=None, sl=None, tgt=None,
                   product=None, watch=None):
        """sl / tgt: rules typed on the Manual Entry form (None = the Setup default, as before). product "D" =
        Delivery (decision 77), else Intraday."""
        extra = {k: v for k, v in (("sl", sl), ("tgt", tgt), ("product", "D" if product == "D" else None)) if v}
        if watch:
            extra["watch"] = watch
        r = self.watches[name].add_manual(strike, opt, lots, entry_price, _now(), mode, trigger, **extra)
        rules = "".join(f", {w} {exit_rules.describe(x)}" for w, x in (("SL", sl), ("Target", tgt)) if x)
        self.log(f"{name} Manual Entry added: {strike}{opt}, {lots} lot(s), "
                 + (f"market when {watch['strike']}{watch['opt']} {exit_rules.touch_text(watch.get('dir'), watch.get('tf'))}"
                    f"{float(watch['level']):g}" if watch else
                    f"STOP-LIMIT trigger {trigger:.2f} limit {entry_price:.2f}" if mode == "limit" and trigger else
                    f"LIMIT at {entry_price:.2f}" if mode == "limit" else
                    f"entry at {entry_price:.2f}" if entry_price else "market") + rules
                 + (", DELIVERY" if product == "D" else "") + ".")
        self.bump("watch")
        return r

    def set_stoplimit(self, name, row_id, trigger, price):
        r = self.watches[name].set_stoplimit(row_id, trigger, price)
        if r:
            self.log(f"{name} Manual {r['strike']}{r['opt']}: " + (
                f"switched to STOP-LIMIT trigger {trigger:.2f} limit {price:.2f}." if trigger else
                f"switched to LIMIT {price:.2f}."))
            self.bump("watch")
        return r

    def set_watch_entry(self, name, row_id, price, direction=None) -> bool:
        """Card's entry price (None = market at the click) and direction ("below" / "above", None = automatic from
        the LTP when armed). Not while pending or once ordered."""
        cw = self.watches[name]
        r = cw.get(row_id)
        if not r or r.get("order_status") in ORDER_LOCKED + ("PENDING",):
            return False
        if r.get("entry_mode") == "limit" and not price and r.get("source") == "manual":
            return False                                     # a Manual limit card always needs its price
        r["entry_price"] = round(float(price), 2) if price else None
        r["entry_dir"] = direction if r["entry_price"] else None
        cw.save()
        self.bump("watch")
        return True

    def arm_watch_entry(self, name, row_id):
        """Arms a TRIGGERED card with an entry price: the order is sent when the live LTP reaches it."""
        cw = self.watches[name]
        r = cw.get(row_id)
        if not r or r["status"] != "triggered" or r.get("order_status") in ORDER_LOCKED + ("PENDING",):
            return False, "Only a TRIGGERED card that is not ordered can be armed."
        w = r.get("entry_watch")                      # decision 114: wait for ANOTHER strike's price
        if w:
            wk = (name, int(w["strike"]), w["opt"])
            self.watch_form_option(name, wk[1], wk[2])
            pend = {"price": w["level"], "dir": w["dir"], "armed_at": _stamp(),
                    "watch": {"strike": wk[1], "opt": wk[2]}}
            if exit_rules.is_close_dir(w["dir"]):        # decision 116: only candles closing after now count
                pend["tf"] = int(w.get("tf") or 5)
                pend["late"] = float(w.get("late") or 0)         # decision 120: 0 = off
                pend["pull"] = float(w.get("pull") if w.get("pull") is not None else 2)
                b = self._candle_bucket(_now(), pend["tf"])
                if b:
                    pend["_cc"] = b.isoformat()
            r.update(pending=pend, order_status="PENDING")
            cw.save()
            what = f"{r['strike']}{r['opt']}"
            if pend.get("tf"):
                how = f"a {pend['tf']}m candle closes {w['dir'][6:]} {w['level']:g}"
            else:
                how = f"touches {w['level']:g} ({'at or below' if w['dir'] == 'below' else 'at or above'})"
            self.log(f"{name} {what}: entry ARMED - market order when {wk[1]}{wk[2]} {how} "
                     f"(now {self.option_ltp.get(wk, '--')}).")
            self.bump("watch")
            return True, f"{what}: waiting for {wk[1]}{wk[2]} " + (how if pend.get("tf") else
                                                                  f"{'<=' if w['dir'] == 'below' else '>='} {w['level']:g}")
        price = r.get("entry_price")
        if not price:
            return False, "Set an entry price first."
        ltp = self.row_live_ltp(name, r)
        direction = r.get("entry_dir")
        if not direction:
            if ltp is None:
                return False, "No live LTP yet - wait a few seconds, or pick the direction with the arrow."
            direction = "below" if price <= ltp else "above"
        r.update(pending={"price": price, "dir": direction, "armed_at": _stamp()}, order_status="PENDING")
        cw.save()
        arrow = "↓" if direction == "below" else "↑"
        what = f"{r['strike']}{r['opt']}"
        self.log(f"{name} {what}: entry ARMED at {price:.2f} {arrow} (LTP {ltp if ltp is not None else '--'}); "
                 f"the order is sent when the LTP is at or {direction} the price.")
        self.bump("watch")
        return True, f"{what}: waiting for {price:.2f} {arrow}"

    @staticmethod
    def _age_sec(stamp, now):
        """Seconds since a stamp: an ISO time, or today's HH:MM[:SS] (None if unreadable)."""
        if not stamp:
            return None
        try:
            if "T" in str(stamp):
                t = datetime.fromisoformat(str(stamp))
                if t.tzinfo is None and now.tzinfo is not None:
                    t = now.tzinfo.localize(t) if hasattr(now.tzinfo, "localize") else t.replace(tzinfo=now.tzinfo)
            else:
                parts = [int(x) for x in str(stamp)[:8].split(":")]
                t = now.replace(hour=parts[0], minute=parts[1], second=parts[2] if len(parts) > 2 else 0,
                                microsecond=0)
            return (now - t).total_seconds()
        except (ValueError, TypeError, IndexError):
            return None

    def _expire_row(self, name, r, why):
        r.update(expired=_stamp(), expire_why=why)
        if r.get("status") == "triggered" and r.get("order_status") not in ORDER_LOCKED:
            r["status"] = "expired"
        what = CommonWatch.pair_title(r) if r.get("kind") == "pair" else f"{r.get('strike')}{r.get('opt')}"
        msg = f"{name} {what}: {why} - expired"
        self.log(msg + " (moved to Expired on Pair & \u2b50).")
        if not config.ALERTS_PAUSED:
            self.notify(msg, "warning")

    async def expire_cards(self, now=None):
        """Pair & \u2b50 (user, 1 Dec: "if I didn't place it within 15 min the price has gone too far"): a TRIGGERED
        card not placed, an armed entry (PENDING) not hit, or a Limit / Stop-limit sent and not filled at all within
        Setup "expire after" (expire_min, 15; 0 = never) is cancelled and marked expired (shown under Expired).
        A partly filled entry is left alone (its filled part is a position). Manual Entry is not affected."""
        now = now or _now()
        # From MARKET_CLOSE (15:40) on a trading day (user, 1 Dec): every TRIGGERED card still not placed expires at
        # once (a card triggered at 15:30 could never reach its 15 min while the market was open).
        closed = market_utils.is_trading_day(now) and not market_utils.is_market_open(now) \
            and now.strftime("%H:%M") >= config.MARKET_CLOSE
        for name in self.active():
            mins = int(config.AUTO_ORDER.get(name, {}).get("expire_min", 15) or 0)
            cw = self.watches.get(name)
            if mins <= 0 or not cw:
                continue
            limit, dirty = mins * 60, False
            for r in list(cw.rows):
                if r.get("source") == "manual" or r.get("expired"):
                    continue
                os_ = r.get("order_status") or ""
                if r.get("status") == "triggered" and os_ not in ORDER_LOCKED + ("PENDING",):
                    if closed:                            # after the close nothing can be placed today
                        self._expire_row(name, r, "not placed before the market closed")
                        dirty = True
                    elif not r.get("trig_at"):              # first seen TRIGGERED: the clock starts now
                        r["trig_at"], dirty = now.isoformat(), True
                    elif (self._age_sec(r["trig_at"], now) or 0) >= limit:
                        self._expire_row(name, r, f"not placed within {mins} min of the trigger")
                        dirty = True
                elif closed:                              # armed / sent entries: 15:15 already cancelled them
                    continue
                elif os_ == "PENDING":
                    p = r.get("pending") or {}
                    if (self._age_sec(p.get("armed_at"), now) or 0) >= limit:
                        self.cancel_watch_entry(name, r["id"], reason=f"expired (price not reached within {mins} min)")
                        r["status"] = "triggered"
                        self._expire_row(name, r, f"entry at {p.get('price', 0):.2f} not hit within {mins} min")
                        dirty = True
                elif os_ in ("SENT", "DRY RUN"):
                    o = self.row_order(r)
                    st = self._bk(o)
                    if not st or st.get("fill") is not None or not self.entry_open(o) or st.get("cancel_req") \
                            or not self.entry_cancellable(o):
                        continue
                    if (self._age_sec(o.get("time"), now) or 0) >= limit:
                        await self.cancel_limit(o["id"], f"not filled within {mins} min")
                        self._expire_row(name, r, f"limit not filled within {mins} min")
                        dirty = True
            if dirty:
                cw.save()
                self.bump("watch")

    def cancel_watch_entry(self, name, row_id, reason="cancelled") -> bool:
        cw = self.watches[name]
        r = cw.get(row_id)
        if not r or r.get("order_status") != "PENDING":
            return False
        p = r.get("pending") or {}
        r.update(pending=None, order_status="")
        cw.save()
        msg = f"{name} {r.get('strike')}{r.get('opt')}: pending entry at {p.get('price', 0):.2f} {reason}."
        self.log(msg)
        if reason != "cancelled" and not config.ALERTS_PAUSED:
            self.notify(msg, "warning", f"{name} pending entry {reason}")
        self.bump("watch")
        return True

    def _candle_bucket(self, now, tf):
        """Start of the latest candle of `tf` minutes that has already closed at `now` (candles from 09:15), or None."""
        s0 = now.replace(hour=exit_rules.SESSION_START.hour, minute=exit_rules.SESSION_START.minute, second=0,
                         microsecond=0)
        mins = int((now - s0).total_seconds() // 60)
        return s0 + timedelta(minutes=(mins // tf) * tf) if mins >= tf else None

    def _candle_close_hit(self, holder, name, key, level, direction, tf, label):
        """Decision 116: did a candle of `tf` minutes of the OTHER strike `key` CLOSE above / below `level`? Returns
        (hit, close). Each candle is judged once, from the live feed (the last trade before its end); only candles
        that close AFTER the rule was first seen count (holder["_cc"] = the last candle already judged). A candle the
        feed did not see is skipped with one Log line."""
        now = _now()
        b = self._candle_bucket(now, tf)
        if b is None:
            return False, None
        stamp = b.isoformat()
        if not holder.get("_cc"):
            holder["_cc"] = stamp                        # armed / seen now: earlier candles do not count
            return False, None
        if holder["_cc"] == stamp:
            return False, None
        ik = getattr(self, "option_ik", {}).get(key)
        fs, close = self.feed.close_at(ik, b.timestamp()) if ik else ("none", None)
        if fs == "wait":
            return False, None
        holder["_cc"] = stamp
        if fs != "ok":
            self.log(f"{label}: no feed close for {key[1]}{key[2]} at {b.strftime('%H:%M')} - that candle is skipped.")
            return False, None
        return exit_rules.candle_hit(direction, level, close), close

    def _watch_price(self, name, w):
        """Live price of the strike a pending entry waits on (decision 114): feed trade, else the 2 s LTP batch."""
        key = (name, int(w["strike"]), w["opt"])
        ik = getattr(self, "option_ik", {}).get(key)
        v = self.feed.ltp(ik) if ik else None
        return v if v is not None else self.option_ltp.get(key)

    async def check_pending_entries(self, now=None):
        """Every OPTION_LTP_SECONDS: sends a pending card's order when its LTP reaches the price; cancels it when
        the card fails / exits, or at the exit time (Setup, decision 77)."""
        now = now or _now()
        eh, em = (int(x) for x in config.EOD_EXIT_TIME.split(":"))
        eod = now.replace(hour=eh, minute=em, second=0, microsecond=0)
        for name in self.card_indexes():
            for r in list(self.watches[name].rows):
                p = r.get("pending")
                if r.get("order_status") != "PENDING" or not p:
                    continue
                if r["status"] != "triggered":
                    self.cancel_watch_entry(name, r["id"], f"cancelled (card {r['status'].upper()})")
                    continue
                if now >= eod:
                    self.cancel_watch_entry(name, r["id"], f"cancelled at {config.EOD_EXIT_TIME}")
                    continue
                w = p.get("watch")
                ltp = self.row_live_ltp(name, r)
                closed = bool(w) and exit_rules.is_close_dir(p.get("dir"))     # decision 116: a candle close
                waiting = closed and bool(p.get("wait"))                  # decision 120: late close, wait for the pullback
                if waiting:
                    seen = self._watch_price(name, w)
                    hit = exit_rules.pull_hit(p["dir"], p["price"], p.get("pull"), seen)
                elif closed:
                    hit, seen = self._candle_close_hit(
                        p, name, (name, int(w["strike"]), w["opt"]), p["price"], p["dir"], int(p.get("tf") or 5),
                        f"{name} {r['strike']}{r['opt']}")
                    if hit and exit_rules.is_late(p["dir"], p["price"], seen, p.get("late")):
                        to = exit_rules.pull_level(p["dir"], p["price"], p.get("pull"))
                        p["wait"] = {"close": round(float(seen), 2), "to": to, "at": _stamp()}
                        msg = (f"{name} {r['strike']}{r['opt']}: {w['strike']}{w['opt']} closed {seen:g} "
                               f"({abs(float(seen) - float(p['price'])):g} pts past {p['price']:g}) - too late, waiting "
                               f"for it to come back to {'at or below' if p['dir'] == 'close_above' else 'at or above'} "
                               f"{to:g} before buying.")
                        self.log(msg)
                        self.notify(msg, "info", f"{name} entry {r['strike']}{r['opt']}")
                        self.watches[name].save()
                        self.bump("watch")
                        hit = False
                else:
                    seen = self._watch_price(name, w) if w else ltp      # decision 114: the OTHER strike's price
                    if seen is None:
                        if w and not r.get("_watchwarn"):
                            r["_watchwarn"] = True
                            self.log(f"{name} {r['strike']}{r['opt']}: no live price for {w['strike']}{w['opt']} yet "
                                     "(the entry cannot decide).")
                        continue
                    hit = (p["dir"] == "below" and seen <= p["price"]) or (p["dir"] == "above" and seen >= p["price"])
                if hit:
                    arrow = "\u2193" if p["dir"] == "below" else "\u2191"
                    if w:
                        note = (f"Entry: {w['strike']}{w['opt']} closed {p['wait']['close']:g} (late), came back to "
                                f"{seen:.2f} (pullback level {p['wait']['to']:g}) (armed {p['armed_at']})" if waiting else
                                f"Entry: {w['strike']}{w['opt']} {int(p.get('tf') or 5)}m candle closed "
                                f"{p['dir'][6:]} {p['price']:g} ({seen:.2f}) (armed {p['armed_at']})" if closed else
                                f"Entry: {w['strike']}{w['opt']} touched {p['price']:g} ({seen:.2f}) "
                                f"(armed {p['armed_at']})")
                    else:
                        note = f"Entry at price {p['price']:.2f} {arrow} hit, LTP {ltp:.2f} (armed {p['armed_at']})"
                    res = await self.place_watch_order(name, r["id"], fill_ltp=ltp, entry_note=note)
                    if res:
                        self.notify(f"{name} {r['strike']}{r['opt']}: {note} - order {ORDER_STATUS.get(res['status'], res['status'].upper())}"
                                    + (f" ({res.get('detail')})" if res["status"] == "blocked" else ""),
                                    {"sent": "positive", "dry_run": "info"}.get(res["status"], "negative"),
                                    f"{name} entry {r['strike']}{r['opt']}")

    async def check_live_watch(self):
        """Every OPTION_LTP_SECONDS in market hours: arms Same strike / Pair legs on the live LTP and fires rows set
        to Trigger on live LTP (alert + Place order ready, like a candle trigger)."""
        now = _now()
        for name in self.card_indexes():
            await self._pair_opens(name, now)
            fired, changed = self.watches[name].live_step(
                lambda strike, opt, name=name: self.option_ltp.get((name, int(strike), opt)), now,
                close_of=lambda strike, opt, end, name=name: self._feed_close(name, strike, opt, end))
            auto = [r for r in fired if r.get("trig_how") == "auto" or r.get("auto_fire")]
            fired = [r for r in fired if r not in auto]
            for r in fired:
                self.log("COMMON PRICE (live LTP): " + notifier.common_label(r))
            self._pair_alerts(name, fired)
            if changed:
                self.bump("watch")
            await self._auto_fired(name, auto)

    def set_common_near_pts(self, pts) -> str:
        """Common price page box: the ± points for Near common price (decision 73), saved in settings.json."""
        try:
            v = round(float(pts), 2)
        except (TypeError, ValueError):
            return "Enter a number of points."
        if not 0 < v <= 500:
            return "Near ± must be more than 0 and at most 500 points."
        config.COMMON_NEAR_PTS = v
        saved = settings_store.save()
        self.log(f"Near common price: ±{v:g} pts (from the next 5-min close). {saved}")
        return f"Near common price: ±{v:g} pts. {saved}"

    async def common_near_tick(self):
        """Near common price (decision 73): at each 5-min close (09:20 ... 15:30, COMMON_NEAR_DELAY_SEC after it) the
        common prices of ATM +/- 5 (one option-chain call + one LTP call) and the CE / PE legs whose close (live
        feed, else the chain LTP) is within +/- COMMON_NEAR_PTS of them. The Common price page's Freeze (today, same
        expiry) is used when there is one. Log line always; a toast only when the Common price page's Alerts switch is ON (decision 76) and alerts are not
        paused."""
        now = _now()
        slot = common_near.slot_of(now)
        if (slot is None or slot == self.cnear.get("slot") or self._cnear_busy or not self.connected
                or (now - slot).total_seconds() < config.COMMON_NEAR_DELAY_SEC):
            return
        names = self.active()
        if not names:
            return
        name = names[0]
        self._cnear_busy = True
        try:
            today = now.strftime("%Y-%m-%d")
            snap_f = page_memory.store(COMMON_FREEZE_MEM).get("snap")
            expiry = snap_f.get("expiry") if snap_f and snap_f.get("date") == today else None
            if not expiry:
                lst, err = await run.io_bound(bs_market.expiries, self.client)
                expiry = lst[0] if lst else None
                if not expiry:
                    raise RuntimeError(f"no expiry ({err})")
            snap = await run.io_bound(bs_market.snapshot, self.client, expiry)
            rows = common_near.build_rows(snap, expiry, now)
            if not rows:
                raise RuntimeError("; ".join(snap.get("errors") or []) or "no NIFTY spot")
            frozen = cp.frozen_for(snap_f, today, expiry)
            closes = {}
            for r in rows:
                for o in ("CE", "PE"):
                    c = self._feed_close(name, r["strike"], o, slot)
                    if isinstance(c, (int, float)):
                        closes[(r["strike"], o)] = c
            legs = common_near.near_legs(rows, frozen, closes)
            self.cnear = {"slot": slot, "legs": legs, "err": "", "expiry": expiry,
                          "frozen": frozen["time"] if frozen else None, "pts": config.COMMON_NEAR_PTS,
                          "ends": common_near.ends_match(rows, frozen),
                          "atm": common_near.atm_row(rows, frozen)}
            hm = slot.strftime("%H:%M")
            if legs:
                text = "; ".join(common_near.short(x) for x in legs)
                self.log(f"Near common price {hm} (±{config.COMMON_NEAR_PTS:g}, "
                         f"{'frozen ' + frozen['time'][:5] if frozen else 'live'}): {text}")
                if config.ALERTS_PAUSED:
                    self.log("Near common price alert not shown (alerts paused).")
                elif not getattr(config, "COMMON_NEAR_ALERTS", False):
                    self.log("Near common price alert not shown (Alerts OFF on Common price).")
                else:
                    self.notify("Near common price: " + "; ".join(common_near.short(x) for x in legs[:3])
                                + (f" (+{len(legs) - 3} more)" if len(legs) > 3 else ""), "info",
                                f"{name} Common price {hm}")
        except Exception as ex:
            self.cnear = {"slot": slot, "legs": [], "err": str(ex), "expiry": None, "frozen": None,
                          "pts": config.COMMON_NEAR_PTS}
            self.log(f"Near common price {slot:%H:%M}: not checked ({ex}).")
        finally:
            self._cnear_busy = False
            self.bump("cnear")

    def _feed_close(self, name, strike, opt, end):
        """Seconds-candle close from the live feed: the price, "wait" (decided within the grace) or None."""
        ik = self.option_ik.get((name, int(strike), opt))
        fs, close = self.feed.close_at(ik, end.timestamp()) if ik else ("none", None)
        return close if fs == "ok" else ("wait" if fs == "wait" else None)

    async def feed_tick(self):
        """Every FEED_CHECK_SECONDS: keeps the live feed connected on trading days (FEED_FROM-FEED_TO) and, while it
        is live, runs the 2 s round at once when the feed shows something due: an app exit or a Dry-run fill on
        the LTP (positions.exit_due), a CANDLE SL / Target close, or a 10 / 15 / 30 s Pair candle close."""
        now = _now()
        hm = now.strftime("%H:%M")
        on = bool(config.FEED_ENABLED and self.connected and market_utils.is_trading_day(now)
                  and config.FEED_FROM <= hm < config.FEED_TO)
        try:
            self.feed.ensure(on)
        except Exception as ex:
            self.log(f"Live feed start error: {ex}")
            return
        if not on or self._tick_busy or not self.feed.live() or not market_utils.is_market_open(now):
            return
        why = self._feed_due(now)
        if why:
            await self.option_tick()

    def _feed_ticked(self, keys):
        """Decision 90: called by the live feed on every message. When a trade of an open position's option shows an
        exit or a CANDLE close due, the exit is decided and sent at once (own task), not at the next 0.5 / 2 s look."""
        if self._fast_exit_busy or not self.connected or not self.feed.live():
            return
        now = _now()
        if not market_utils.is_market_open(now):
            return
        hit = set(keys)
        oik = getattr(self, "option_ik", {})
        if any(oik.get(k) in hit for k in self._pending_watch_keys()) and self._pending_watch_hit():
            self._fast_exit_busy = True                # decision 114: the watched strike touched the entry level
            background_tasks.create(self._fast_exit())
            return
        if not any((self._bk(o) or {}).get("ik") in hit or o.get("ik") in hit or
                   (self._touch_key(o) and oik.get(self._touch_key(o)) in hit)
                   for o in self.order_log if self._bk(o) and not self._bk(o).get("closed")):
            return
        if not self._feed_due(now, positions_only=True):
            return
        self._fast_exit_busy = True
        background_tasks.create(self._fast_exit())

    def _pending_watch_keys(self):
        """(index, strike, opt) of every strike a pending entry waits on (decision 114)."""
        out = set()
        for name, cw in list(getattr(self, "watches", {}).items()):
            for r in cw.rows:
                w = (r.get("pending") or {}).get("watch") if r.get("order_status") == "PENDING" else None
                if w:
                    out.add((name, int(w["strike"]), w["opt"]))
        return out

    def _pending_watch_hit(self) -> bool:
        for name, cw in list(getattr(self, "watches", {}).items()):
            for r in cw.rows:
                p = r.get("pending") or {}
                w = p.get("watch") if r.get("order_status") == "PENDING" else None
                v = self._watch_price(name, w) if w else None
                if p.get("wait") and exit_rules.pull_hit(p["dir"], p["price"], p.get("pull"), v):
                    return True                                # decision 120: back at the pullback level
                if v is not None and ((p["dir"] == "below" and v <= p["price"]) or (p["dir"] == "above" and v >= p["price"])):
                    return True
        return False

    def _touch_key(self, o):
        """(index, strike, opt) of the other strike an open order's Target-touch rule (decision 104) watches, else None."""
        rule = exit_rules.parse(o.get("c_tgt"))
        ref = exit_rules.ref_of(rule) if exit_rules.is_touch(rule) else None
        return (o.get("index"), ref[0], ref[1]) if ref else None

    def _touch_due(self, o) -> bool:
        """The other strike's live price has touched the Target level of this open position (decision 104)."""
        key = self._touch_key(o)
        st = self._bk(o)
        if not key or not st or st.get("closed") or o.get("c_done") or st.get("exit_req") or not positions.is_open(st) \
                or st.get("mode") != config.BROKER_MODE:
            return False
        ik = self.option_ik.get(key) if hasattr(self, "option_ik") else None
        v = self.feed.ltp(ik) if ik else None
        if v is None:
            v = self.option_ltp.get(key)
        return exit_rules.touch_hit(exit_rules.parse(o.get("c_tgt")), v)

    async def check_ref_touch(self):
        """Decision 104: an open position whose Target is "another strike touches the level" exits (whole trade, at
        market, via the normal exit) the moment that strike's live price reaches the level. Price: the other strike's
        feed trade, else the 2 s LTP batch. No price for it = no exit (one Log line); the exchange SL still protects."""
        if not self.connected:
            return
        for o in list(self.order_log):
            key = self._touch_key(o)
            if not key:
                continue
            st = self._bk(o)
            if not st or st.get("closed") or o.get("c_done") or st.get("exit_req") or not positions.is_open(st) \
                    or self.squared_off(o) or st.get("mode") != config.BROKER_MODE:
                continue
            rule = exit_rules.parse(o.get("c_tgt"))
            if exit_rules.is_close_dir(rule.get("dir")):   # decision 116: a candle of the other strike closes past it
                hit, v = self._candle_close_hit(o, key[0], key, rule["value"], rule["dir"], int(rule.get("tf") or 5),
                                                f"{o['index']} {o['strike']}{o['opt']} target")
                if not hit:
                    continue
            else:
                ik = getattr(self, "option_ik", {}).get(key)
                v = self.feed.ltp(ik) if ik else None
                if v is None:
                    v = self.option_ltp.get(key)
                if v is None:
                    if not o.get("_touchwarn"):
                        o["_touchwarn"] = True
                        self.log(f"{o['index']} {o['strike']}{o['opt']}: no live price for {key[1]}{key[2]} yet "
                                 "(the other-strike target cannot decide).")
                    continue
                if not exit_rules.touch_hit(rule, v):
                    continue
            own = self.option_ltp.get(self._opt_key(o))
            ik_own = st.get("ik") or o.get("ik")
            v_own = self.feed.ltp(ik_own) if ik_own else None
            own = v_own if v_own is not None else own
            closed = exit_rules.is_close_dir(rule.get("dir"))
            reason = f"Target on {key[1]}{key[2]} ({'close ' if closed else ''}{v:g})"
            self._apply_custom_exit(o, (own if own is not None else 0, _now().strftime("%H:%M:%S"), reason),
                                    how=f" [{key[1]}{key[2]} " + (f"{rule.get('tf') or 5}m candle closed "
                                                                  f"{rule['dir'][6:]} " if closed else "touched ")
                                    + f"{float(rule['value']):g}]")
            self._rewrite_orders_file()
            self.bump("orders", "watch")

    async def _fast_exit(self):
        try:
            for o in self.order_log:                       # the feed's latest trade, not the 2 s old LTP
                st = self._bk(o)
                if st and not st.get("closed") and st.get("mode") == config.BROKER_MODE:
                    v = self.feed.ltp(st.get("ik") or o.get("ik"))
                    k = self._opt_key(o)
                    if v is not None and k:
                        self.option_ltp[k] = v
            await self.check_pending_entries()         # decision 114: entry on another strike's touch
            await self.check_ref_touch()
            await self.check_candle_rules_fast()
            await self.broker_tick()
        except Exception as ex:
            self.log(f"Fast exit error: {ex}")
        finally:
            self._fast_exit_busy = False

    def _feed_due(self, now, positions_only=False):
        paper = config.BROKER_MODE == "dry"
        session0 = now.replace(hour=exit_rules.SESSION_START.hour, minute=exit_rules.SESSION_START.minute,
                               second=0, microsecond=0)
        mins = int((now - session0).total_seconds() // 60)
        for o in self.order_log:
            st = self._bk(o)
            if not st or st.get("closed") or st.get("mode") != config.BROKER_MODE:
                continue
            if self._touch_due(o):
                return "touch"                         # decision 104: the other strike touched the Target level
            ik = st.get("ik") or o.get("ik")
            if not ik:
                continue
            if positions.exit_due(st, self.feed.ltp(ik), paper):
                return "exit"
            if paper and (st.get("exit_id") or st.get("part_id")):
                return "exit sent"                     # Dry run: record the paper fill now (no API call)
            if not positions.is_open(st) or st.get("exit_req") or o.get("c_done") or self.squared_off(o):
                continue
            for tf in {int(x.get("tf") or 5) for x in trade_tracker.custom_rules(o) if x.get("type") == "CANDLE"}:
                if mins < tf:
                    continue
                b = session0 + timedelta(minutes=(mins // tf) * tf)
                if (o.get("_fast") or {}).get(tf) != b.isoformat() and \
                        0 <= (now - b).total_seconds() <= self.FAST_CANDLE_UNTIL and \
                        self.feed.close_at(ik, b.timestamp())[0] == "ok":
                    return "candle"
        if positions_only:
            return None
        if CommonWatch.auto_window(now):              # 10 / 15 / 30 s Pair candles (Auto order, 09:15-09:30)
            t0 = CommonWatch._hms(now, config.PAIR_AUTO_FROM)
            for name in self.active():
                for r in self.watches[name].rows:
                    if not (r.get("tf_sec") and CommonWatch.auto_active(r, now)):
                        continue
                    tf = int(r["tf_sec"])
                    b = t0 + timedelta(seconds=int((now - t0).total_seconds() // tf) * tf)
                    if b > t0 and (now - b).total_seconds() >= config.FEED_CLOSE_GRACE_SEC \
                            and self._sec_done != (r["id"], b) and (r.get("sc") or {}).get("i") != \
                            int((now - t0).total_seconds() // tf):
                        self._sec_done = (r["id"], b)
                        return "seconds candle"
        return None

    async def _pair_opens(self, name, now):
        """09:15 Pair Auto order rule: the legs' 09:15 open (Upstox OHLC, one call for every row still without it)
        sets each row's stance. Until it is known the row waits; after 10 s the first LTP is used instead."""
        cw, mon = self.watches[name], self.monitors[name]
        rows = [r for r in cw.rows if cw.auto_active(r, now) and not (r.get("op") or {}).get("opens")]
        if not rows or not self.client or not mon.expiry:
            return
        mapping, _err = await run.io_bound(market_utils.option_instrument_keys, self.client, mon.expiry,
                                           config.INDEXES[name]["underlying_key"])
        if not mapping:
            return
        keys = {r["id"]: {"CE": mapping.get(r["ce_strike"], {}).get("CE"), "PE": mapping.get(r["pe_strike"], {}).get("PE")}
                for r in rows}
        data, err = await run.io_bound(self.client.fetch_ohlc, sorted({k for v in keys.values() for k in v.values() if k}))
        if not data:
            return
        changed = False
        for r in rows:
            opens = {o: (data.get(keys[r["id"]][o]) or {}).get("open") for o in ("CE", "PE")}
            if all(isinstance(v, (int, float)) and v > 0 for v in opens.values()) and cw.set_opens(r, opens, "09:15 open"):
                op = r["op"]
                self.log(f"{name} AUTO Pair {CommonWatch.pair_title(r)}: 09:15 open CE {opens['CE']:.2f} / PE "
                         f"{opens['PE']:.2f} -> " + (op.get("done") or (f"{op['stance']} opened above its price"
                                                     if op["case"] == "A" else "both at / below their price")) + ".")
                changed = True
        if changed:
            cw.save()
            self.bump("watch")

    async def _auto_fired(self, name, rows):
        """Pair rows with "Auto order" ON that just triggered (window rule or Pair rule): order at once."""
        for r in rows:
            self.log(f"{name} AUTO Pair {CommonWatch.pair_title(r)}: {CommonWatch.auto_why(r)} at {r['trig_time']} "
                     f"(opponent {r.get('trig_opp')}).")
            await self.auto_place(name, r["id"])

    def carry_delivery(self, now=None) -> int:
        """Decision 77: Delivery positions still held at the end of an earlier day are carried into today's orders
        file (and their card into today's cards file), once each, so the app keeps managing them: the exchange SL
        (a day order, gone at the close) is placed again at its last level on the first round in market hours, and
        trailing / target / CANDLE rules carry on. Looks only at the latest orders file before today, which holds
        anything carried before. Returns how many were carried."""
        now = now or _now()
        today = now.strftime("%Y-%m-%d")
        files = sorted(f for f in os.listdir(HERE) if f.startswith("orders_") and f.endswith(".csv")
                       and len(f) == len("orders_YYYY-MM-DD.csv") and f[7:17] < today)
        if not files:
            return 0
        prev = files[-1][7:17]
        try:
            with open(os.path.join(HERE, files[-1]), newline="", encoding="utf-8") as f:
                old_rows = [dict(r) for r in csv.DictReader(f)]
        except OSError:
            return 0
        done = {(self._bk(o) or {}).get("carried") for o in self.order_log}
        cards = None
        n = 0
        for i, r in enumerate(old_rows):
            try:
                st = json.loads(r.get("bk") or "null")
            except (TypeError, ValueError):
                st = None
            if (not st or positions.product(st) != bk.DELIVERY or st.get("closed") or st.get("fill") is None
                    or positions.held(st) <= 0):
                continue
            key = f"{prev}#{i}"
            if key in done:
                continue
            st = positions.carry_reset(st)
            st["carried"] = key
            row = {k: r.get(k, "") for k in ORDER_FILE_COLUMNS}
            for k in ("entry", "points", "pnl"):
                row[k] = "--"
            row.update(id=len(self.order_log), ltp_live="", _bk=st, bk=json.dumps(st),
                       detail=f"Carried from {prev} (DELIVERY, {positions.held(st)} held) | {r.get('detail', '')}"
                       .strip(" |"))
            if st.get("fill") is not None:
                row["entry"] = st["fill"]
            self.order_log.append(row)
            n += 1
            if cards is None:
                try:
                    with open(common_watch_file(prev), encoding="utf-8") as f:
                        cards = json.load(f).get("rows", [])
                except (OSError, ValueError):
                    cards = []
            card = next((c for c in cards if c.get("index") == r.get("index") and str(c.get("order_id")) == str(i)),
                        None)
            cw = getattr(self, "watches", {}).get(r.get("index"))
            if card and cw:
                cw.carry_card(card, row["id"], now)
            self.log(f"{r.get('index')} {r.get('strike')}{r.get('opt')}: DELIVERY position carried from {prev} "
                     f"({positions.held(st)} held, {st.get('mode')}); the exchange SL is placed again at "
                     f"{st.get('sl_trg') or 'its rule'} in market hours.")
        if n:
            self._rewrite_orders_file()
            self.bump("orders", "watch")
        return n

    def set_exit_time(self, hhmm) -> str:
        """Setup: the exit time (decision 77, default 15:20): Intraday positions exit and unfilled entries are
        cancelled then; no automatic orders after it. 09:30-15:24, before Upstox's own F&O square-off (3:25 PM)."""
        v = str(hhmm or "").strip()
        try:
            t = datetime.strptime(v, "%H:%M").strftime("%H:%M")
        except ValueError:
            return "Enter the exit time as HH:MM, e.g. 15:20."
        if not ("09:30" <= t <= "15:24"):
            return "The exit time must be between 09:30 and 15:24 (Upstox squares off F&O intraday at 3:25 PM)."
        config.EOD_EXIT_TIME = t
        saved = settings_store.save()
        self.log(f"Exit time: {t} (Intraday positions exit, unfilled entries are cancelled). {saved}")
        self.bump("settings", "watch")
        return f"Exit time {t}. {saved}"

    def new_day(self, now=None) -> bool:
        """The app runs all day, every day (cloud server, no daily restart): at the first round of a new date it
        reloads that day's orders file, forgets yesterday's uploaded BEP CSV (calculated BEPs until today's file is
        uploaded) and the "not managed" warning. The cards file rolls over by itself (CommonWatch._roll_day).
        True when a new day started (decision 41)."""
        day = (now or _now()).strftime("%Y-%m-%d")
        if day == getattr(self, "day", day):
            return False
        old, self.day = self.day, day
        self.order_log = self._load_orders_today()
        self._tag_seq, self._other_warned, self._round_errs = 0, (), {}
        for name in self.monitors:
            bep._csv_store(name).clear()
            bep._info_store(name).update(loaded_at=None, count=0, filename="")
            self.bep_upload_text[name] = ""
            self.monitors[name].reset_backfill()
        self.restore_bep()                            # today's file, if it was already uploaded (not normally)
        for name, cw in getattr(self, "watches", {}).items():
            cw._roll_day(now or _now())
        self.carry_delivery(now)
        self.log(f"New day {day} (was {old}): today's orders file loaded ({len(self.order_log)} orders); "
                 "yesterday's BEP CSV is no longer used - upload today's on Setup.")
        self.bump(*self.versions.keys())
        return True

    async def option_tick(self):
        """The 2 s round (app.timer); feed_tick also runs it early when the live feed shows an exit / close due."""
        if self._tick_busy:
            return
        self._tick_busy = True
        try:
            await self._option_round()
        finally:
            self._tick_busy = False

    async def _option_round(self):
        parts, t0 = [], time.monotonic()
        prev_read = self.option_ltp_at

        async def timed(label, coro):
            t = time.monotonic()
            try:
                await coro
            except Exception as ex:                  # one step's error must not stop the others (SL / exits)
                msg = f"{ex.__class__.__name__}: {ex}"
                errs = self.__dict__.setdefault("_round_errs", {})
                if errs.get(label) != msg:
                    errs[label] = msg
                    self.log(f"2 s round: {label} error ({msg}); the other steps still run.")
            parts.append((label, time.monotonic() - t))

        self.new_day()
        await timed("LTP", self.refresh_option_ltps())
        if not getattr(self, "_near_busy", False) and getattr(self, "near", None) is not None:
            self._near_busy = True                   # Near BEP in its own task: never delays exits in this round
            background_tasks.create(self._near_task())
        if self.connected and market_utils.is_market_open():
            await timed("cards", self.check_live_watch())
            await timed("pending", self.check_pending_entries())
            await timed("expire", self.expire_cards())
            await timed("other-strike target", self.check_ref_touch())   # decision 104
            await timed("candle SL", self.check_candle_rules_fast())   # CANDLE SL / Target right after the candle close
            await timed("positions", self.broker_tick())
            self.warn_other_modes()
            self.check_day_limits()
            self._note_round(time.monotonic() - t0, parts, prev_read)
        elif market_utils.is_trading_day() and _now().strftime("%H:%M") >= config.MARKET_CLOSE:
            await timed("expire", self.expire_cards())   # after the close: TRIGGERED cards not placed -> expired

    NEAR_CANDLE_TTL = 30          # Near BEP: the shown options' 5-min candles are read again after this many s

    async def _near_task(self):
        try:
            await self.refresh_near_bep()
        except Exception as ex:                      # display only: never break the round
            if str(ex) != getattr(self, "_near_err", None):
                self._near_err = str(ex)
                self.log(f"Near BEP refresh failed: {ex}")
        try:
            await self.refresh_sniper()
        except Exception as ex:
            if str(ex) != getattr(self, "_sniper_err", None):
                self._sniper_err = str(ex)
                self.log(f"Sniper Levels refresh failed: {ex}")
        try:
            await self.refresh_meeting()
        except Exception as ex:
            if str(ex) != getattr(self, "_meeting_err", None):
                self._meeting_err = str(ex)
                self.log(f"Meeting point refresh failed: {ex}")
        finally:
            self._near_busy = False
        self.save_last_view()

    def save_last_view(self):
        """Near BEP / Sniper rows to last_view.json while the market is open (at most every 20 s)."""
        if not market_utils.is_market_open() or time.monotonic() - self._last_view_saved < 20:
            return
        self._last_view_saved = time.monotonic()
        try:
            last_view.save(self.near, self.sniper)
        except Exception as ex:                          # display only
            self.log(f"Saving the last Near BEP / Sniper values failed: {ex}")

    async def refresh_near_bep(self, now=None):
        """BEP Support > Near BEP (near_bep.py): from the live NIFTY LTP, the ATM +- 2 strikes' CE / PE vs their BEP
        (uploaded CSV, else calculated; cached); keeps the CE / PE closest above and below their BEP, with the last
        closed 5-min candle (its close from the live feed when it has it) and the forming one. Uses the 2 s option
        LTPs (no extra LTP call); one candle call per shown option at most every NEAR_CANDLE_TTL s."""
        if not self.connected:
            return
        now = now or _now()
        if not market_utils.is_market_open(now) and self.near:
            return                                   # outside market hours: keep the last view, no candle calls
        for name in self.active():
            nifty, mon = self.ltp.get(name), self.monitors.get(name)
            if not nifty or not mon or not mon.expiry:
                continue
            atm, ks = near_bep.atm_strikes(nifty, config.INDEXES[name]["strike_interval"])
            legs = []
            for k in ks:
                try:
                    b, src = await run.io_bound(mon.get_bep, self.client, k)
                except Exception:
                    b, src = None, None
                for o in ("CE", "PE"):
                    legs.append({"strike": k, "opt": o, "ltp": self.option_ltp.get((name, k, o)),
                                 "bep": float(b) if b is not None else None, "src": src})
            picked = near_bep.pick(legs)
            rows = []
            for slot in near_bep.SLOTS:
                g = picked[slot]
                if g is None:
                    rows.append({"opt": slot[0], "side": slot[1]})
                    continue
                ik = self.option_ik.get((name, g["strike"], g["opt"]))
                last = forming = None
                if ik:
                    got = self._near_candles.get(ik)
                    if not got or now.timestamp() - got[0] > self.NEAR_CANDLE_TTL:
                        candles, _err = await run.io_bound(self.client.fetch_intraday_candles, ik,
                                                           near_bep.CANDLE_MIN)
                        if candles is not None:
                            got = self._near_candles[ik] = (now.timestamp(), candles)
                    last, forming = near_bep.candle_parts((got or (0, []))[1], now)
                    bnd = near_bep.boundary(now)
                    feed = getattr(self, "feed", None)
                    fs, fc = feed.close_at(ik, bnd.timestamp()) if feed else ("none", None)
                    if fs == "ok" and (last is None or last["end"] < bnd):   # REST not out yet: the feed's close
                        last = {"start": bnd - timedelta(minutes=near_bep.CANDLE_MIN), "end": bnd, "c": fc,
                                "o": None, "h": None, "l": None, "feed": True}
                    elif fs == "ok" and last is not None and last["end"] == bnd:
                        last = {**last, "c": fc, "feed": True}
                rows.append({**g, "side": slot[1], "last": last, "forming": near_bep.with_ltp(forming, g["ltp"])})
            self.near[name] = {"rows": rows, "atm": atm, "nifty": nifty, "strikes": ks, "at": now}

    async def refresh_sniper(self, now=None):
        """Sniper Levels (sniper.py): for the ATM +- Near BEP strikes, level(K) from the PDCs of the CE / PE `OFFSET`
        strikes away; the strike's own CE / PE LTPs (the 2 s option LTPs) are compared with it and picked like Near
        BEP (closest above / below). PDCs are cached for the day, so no extra calls once they are known."""
        if not self.connected:
            return
        now = now or _now()
        if not market_utils.is_market_open(now) and self.sniper:
            return
        for name in self.active():
            nifty, mon = self.ltp.get(name), self.monitors.get(name)
            if not nifty or not mon or not mon.expiry:
                continue
            step = config.INDEXES[name]["strike_interval"]
            under = config.INDEXES[name].get("underlying_key")
            atm, ks = near_bep.atm_strikes(nifty, step)
            legs = []
            for k in ks:
                try:
                    lv = await run.io_bound(sniper.get_level, self.client, mon.expiry, k, step, name, under)
                except Exception:
                    lv = None
                for o in ("CE", "PE"):
                    legs.append({"strike": k, "opt": o, "ltp": self.option_ltp.get((name, k, o)), "bep": lv})
            picked = near_bep.pick(legs)
            rows = []
            for slot in near_bep.SLOTS:
                g = picked[slot]
                rows.append({"opt": slot[0], "side": slot[1]} if g is None else {**g, "side": slot[1]})
            self.sniper[name] = {"rows": rows, "atm": atm, "nifty": nifty, "strikes": ks, "at": now}

    MEETING_DELAY_SEC = 3         # the 1-minute candles are read this long after each minute close

    async def refresh_meeting(self, now=None):
        """CE / PE meeting points (meeting.py): the CE and PE of ATM -N .. ATM +N (N = config.MEETING_STRIKES, default 1; ATM = the strike nearest NIFTY's
        live price, moving only once NIFTY is MEETING_ATM_BUFFER points past the midpoint; each strike's candles are read from 09:15) from their 1-minute closes, read once a
        minute after the close. Rebuilt from today's candles each time, so a late start loses nothing."""
        if not self.connected:
            return
        now = now or _now()
        day = now.strftime("%Y-%m-%d")
        if not market_utils.is_trading_day(now) or now.strftime("%H:%M") < config.MARKET_OPEN:
            return
        if not market_utils.is_market_open(now) and self.meeting.get("NIFTY"):
            return
        for name in self.active():
            mon = self.monitors.get(name)
            if not mon or not mon.expiry:
                continue
            slot = (day, now.strftime("%H:%M"))
            if self._meeting_slot.get(name) == slot or now.second < self.MEETING_DELAY_SEC:
                continue
            self._meeting_slot[name] = slot
            cfg = config.INDEXES[name]
            step = cfg["strike_interval"]
            fixed = self._meeting_strikes.get(name)
            live = self.ltp.get(name)
            if not fixed or fixed[0] != day:
                if live:
                    atm = int(round(float(live) / step) * step)
                else:                                    # no live NIFTY price yet (late start): the 09:15 open
                    nc, _err = await run.io_bound(self.client.fetch_intraday_candles, cfg["index_key"], 1)
                    if not nc:
                        self._meeting_slot.pop(name, None)
                        continue
                    atm = int(round(float(nc[0][1]) / step) * step)
                fixed = self._meeting_strikes[name] = (day, atm)
            elif live:                                   # decision 115: follow live NIFTY, moving only past the midpoint + buffer
                fixed = self._meeting_strikes[name] = (day, meeting.follow_atm(fixed[1], live, step, config.MEETING_ATM_BUFFER))
            n_side = max(0, int(config.MEETING_STRIKES))
            strikes = [fixed[1] + i * step for i in range(-n_side, n_side + 1)]
            mapping, _ = market_utils.option_instrument_keys(self.client, mon.expiry, cfg.get("underlying_key"))
            data, ltps, raw = {}, {}, {}
            for k in strikes:
                legs = {}
                for o in ("CE", "PE"):
                    ik = ((mapping or {}).get(k) or {}).get(o)
                    cand = None
                    if ik:
                        cand, _err = await run.io_bound(self.client.fetch_intraday_candles, ik, 1)
                    legs[o] = meeting.closes(cand, now)
                    raw[(k, o)] = cand
                    ltps[(k, o)] = self.option_ltp.get((name, k, o))
                data[k] = (legs["CE"], legs["PE"])
            summary, log = meeting.build(data, ltps, config.MEETING_SIDEWAYS_N, config.MEETING_SIDEWAYS_MIN)
            self.meeting[name] = {"summary": summary, "log": log, "atm": fixed[1], "strikes": strikes, "at": now}
            self.bump("meeting")
            try:
                old = await self._sr_old_strikes(name, day, fixed[1], strikes, mapping, now)
                for key, cand in old.items():
                    raw[key] = cand
                    ltps[key] = self.option_ltp.get((name, *key)) or sr_levels.last_close(cand)
                rows = sr_levels.build(raw, ltps, now.replace(tzinfo=None), config.SR_TOL, config.SR_MIN_TOUCHES,
                                       config.SR_GAP_MIN, config.SR_TOL_PCT, {k for k, _ in old})
                since = {k: meeting.in_range_since(self._sr_old[name]["atms"], k, step, n_side) for k in {k for k, _ in raw}}
                self.srlevels[name] = {"rows": rows, "atm": fixed[1], "strikes": strikes, "at": now, "since": since}
                self.bump("srlevels")
            except Exception as ex:                      # display only: never stops the meeting table
                self.log(f"Support / resistance levels: {ex}")

    async def _sr_old_strikes(self, name, day, atm, strikes, mapping, now):
        """{(strike, "CE" | "PE"): today's 1-minute candles} of the strikes tracked earlier today that are out of range now
        (decision 119): their levels stay in "Earlier levels" until the end of the day. The day's ATMs are read once from
        NIFTY's own candles, so a restart knows them too. The candles are read again only every 5 minutes (5-minute levels)."""
        cfg = config.INDEXES[name]
        step = cfg["strike_interval"]
        st = self._sr_old.get(name)
        if not st or st["day"] != day:
            st = self._sr_old[name] = {"day": day, "atms": {}, "seeded": False, "raw": {}}
        st["atms"].setdefault(atm, now.strftime("%H:%M"))
        if not st["seeded"]:
            nc, _err = await run.io_bound(self.client.fetch_intraday_candles, cfg["index_key"], 1)
            if nc:
                for a, t in meeting.atms_today(nc, step, config.MEETING_ATM_BUFFER).items():
                    st["atms"][a] = min(t, st["atms"].get(a, t))
                st["seeded"] = True
        n_side = max(0, int(config.MEETING_STRIKES))
        want = {a + i * step for a in st["atms"] for i in range(-n_side, n_side + 1)} - set(strikes)
        st["raw"] = {key: c for key, c in st["raw"].items() if key[0] in want}
        for k in sorted(want):
            for o in ("CE", "PE"):
                ik = ((mapping or {}).get(k) or {}).get(o)
                if ik and ((k, o) not in st["raw"] or now.minute % 5 == 0):
                    cand, _err = await run.io_bound(self.client.fetch_intraday_candles, ik, 1)
                    if cand:
                        st["raw"][(k, o)] = cand
        return dict(st["raw"])

    ROUND_SLOW_SEC = 3.0          # a 2 s round longer than this is counted as slow
    ROUND_GAP_SEC = 4.0           # a gap between two LTP reads longer than this is reported
    ROUND_REPORT_SEC = 60         # at most one Log line a minute

    def _note_round(self, dur, parts, prev_read, now=None):
        """Measures the 2 s rounds (user, 1 Dec: SL exits looked slow). One Log line a minute, only when a round
        took longer than ROUND_SLOW_SEC or two LTP reads were more than ROUND_GAP_SEC apart."""
        now = now or _now()
        st = self._round_stats
        if st is None:
            st = self._round_stats = {"since": now, "n": 0, "slow": 0, "max": 0.0, "at": "", "parts": "",
                                      "gap": 0.0, "gap_at": "", "scan": 0}
        st["n"] += 1
        if dur > self.ROUND_SLOW_SEC:
            st["slow"] += 1
            if self._scan_busy:
                st["scan"] += 1
            if dur > st["max"]:
                st.update(max=dur, at=now.strftime("%H:%M:%S"),
                          parts=", ".join(f"{k} {v:.1f} s" for k, v in parts if v >= 0.05) or "-")
        if prev_read is not None and self.option_ltp_at is not None and self.option_ltp_at != prev_read:
            gap = (self.option_ltp_at - prev_read).total_seconds()
            if gap > st["gap"]:
                st.update(gap=gap, gap_at=self.option_ltp_at.strftime("%H:%M:%S"))
        if (now - st["since"]).total_seconds() < self.ROUND_REPORT_SEC:
            return
        if st["slow"] or st["gap"] > self.ROUND_GAP_SEC:
            bits = []
            if st["slow"]:
                bits.append(f"{st['slow']} of {st['n']} rounds over {self.ROUND_SLOW_SEC:.0f} s, longest "
                            f"{st['max']:.1f} s at {st['at']} ({st['parts']})"
                            + (f", {st['scan']} while the 10 s scan was running" if st["scan"] else ""))
            if st["gap"] > self.ROUND_GAP_SEC:
                bits.append(f"longest gap between two LTP reads {st['gap']:.1f} s (at {st['gap_at']})")
            self.log(f"Slow 2 s LTP rounds since {st['since'].strftime('%H:%M:%S')}: " + "; ".join(bits) + ".")
        self._round_stats = None

    async def place_watch_order(self, name, row_id, fill_ltp=None, entry_note="", entry=None):
        """Sends the card's order now (market). Signal LTP = the live LTP at the click / at the price hit (dry-run
        Entry uses it), falling back to the last candle close when no live LTP is known yet."""
        cw, mon = self.watches[name], self.monitors[name]
        r = cw.get(row_id)
        if not r or r["status"] != "triggered" or r["order_status"] in ("SENT", "DRY RUN", "sending"):
            return None
        kind = {"star": "star", "pair": "pair", "manual": "manual"}.get(r.get("source"), "common")
        label = {"star": "Manual — ⭐ support", "pair": "Manual — pair",
                 "common": "Manual — common price", "manual": "Manual entry"}[kind]
        if entry:                                     # PR 4: Limit / Stop-limit entry
            label += " — stop-limit" if entry.get("type") == bk.SL else " — limit"
        if kind == "manual" and r.get("product") == "D":
            label += " — DELIVERY"                    # decision 77: Order Details shows it in the Type column
        ltp = next((v for v in (fill_ltp, self.row_live_ltp(name, r), r["last_close"], r["trig_close"])
                    if v is not None), None)
        if ltp is None:                               # e.g. a Manual Entry card placed right after adding
            ltp = await self.quote_option(name, r["strike"], r["opt"])
        if ltp is None:
            self.log(f"{name} {r['strike']}{r['opt']}: no LTP available - order not sent.")
            self.notify(f"{name} {r['strike']}{r['opt']}: no LTP yet - order not sent. Try again in a few seconds.",
                        "warning")
            return None
        tgt_type, tgt = self.row_target(name, r)
        tr = self.row_trail(name, r)
        params, app_rules = {"tgt": tgt, "tgt_type": tgt_type, "qty": self.row_qty(name, r),
                             "trail": tr["on"], "trail_type": tr["type"], "trail_trigger": tr["trigger"],
                             "trail_point": tr["point"], "trail_gap": tr["gap"]}, {}
        for k in ("sl", "tgt"):                       # the row's own SL / Target (popup in Order Management)
            rule = exit_rules.parse(r.get("c_" + k))
            if not rule:
                continue
            if exit_rules.is_none(rule):              # Target None (PR #48): no target
                params["is_" + k] = False
                continue
            if rule["type"] in ("CANDLE", exit_rules.TOUCH):   # watched by the app (candle close / the other strike's price)
                params["is_" + k] = False
                app_rules["c_" + k] = json.dumps({**rule, "set_at": ""})
            else:                                     # LTP / POINT -> the exchange SL / the app target (positions.py)
                params[k], params[k + "_type"] = rule["value"], rule["type"]
        sl_rule = exit_rules.parse(r.get("c_sl"))
        if exit_rules.ref_of(sl_rule):                # decision 96: the other strike's close is the exit, no trailing
            params["trail"] = False
        elif sl_rule and sl_rule["type"] == "CANDLE" and tr["on"]:   # trail kept as c_trail; positions.py moves the SL
            app_rules["c_trail"] = self._trail_json(tr)
        bep_val = r["price"]
        if kind == "manual":                          # the strike's BEP (CSV, else calculated), not the entry price
            try:
                bep_val = (await run.io_bound(mon.get_bep, self.client, int(r["strike"])))[0]
            except Exception:
                bep_val = None
            if bep_val is None:
                bep_val = r.get("entry_price") or ltp
        sig = {"index": name, "opt": r["opt"], "strike": r["strike"],
               "bep": bep_val,
               "ltp": ltp,
               "entry_note": entry_note,
               "expiry": mon.expiry, "order_type": "strategy_order", "kind": kind,
               "kind_label": label, "time": _stamp(), "params": params, "app_rules": app_rules, "entry": entry,
               "loss_ok": bool(r.pop("loss_ok", None)), "count_ok": bool(r.pop("count_ok", None)),
               "product": r.get("product") if kind == "manual" else None}     # Delivery: Manual Entry only (77)
        r["pending"] = None
        cw.set_order_status(row_id, "sending")
        self.bump("watch")
        try:
            return await self._send_watch_order(name, row_id, r, sig)
        except Exception as ex:                       # never leave the card locked in "sending"
            cw.set_order_status(row_id, "FAILED")
            self.log(f"{name} {r['strike']}{r['opt']}: order error ({ex}) - the card is FAILED (⚡ again after "
                     "checking the Upstox order book).")
            self.notify(f"{name} {r['strike']}{r['opt']}: order error - check the Upstox order book", "negative")
            self.bump("watch")
            return None

    async def _send_watch_order(self, name, row_id, r, sig):
        cw = self.watches[name]
        res = await self.place_entry(sig)
        cw.set_order_status(row_id, ORDER_STATUS.get(res["status"], res["status"]))
        self.log(res["message"])
        self.add_order_row(sig, res)
        r["order_id"] = self.order_log[-1]["id"]          # card shows this order's Entry / LTP / P&L
        cw.save()
        self.bump("watch")
        return res

    async def handle_pair_exits(self, name):
        """Opponent SL of a pair: the order exits through its position (exchange SL -> MARKET, next 2 s tick).
        Skipped if the order already has an exit (target / SL / trail hit first)."""
        cw = self.watches[name]
        for ev in cw.pop_exits():
            row = next((o for o in self.order_log if o["id"] == ev.get("order_id")), None)
            opp = "PE" if ev["opt"] == "CE" else "CE"
            ol = CommonWatch.opp_leg(ev)
            why = (f"opponent {ol[1]}{ol[0]} closed {ev['opp_close']:.2f} at / above its line {ol[2]:.2f}, "
                   f"{CommonWatch.candle_span(ev, ev['fail_time'])}" if ol else
                   f"opponent {opp} closed {ev['opp_close']:.2f} at {ev['fail_time']}")
            if row is None:
                continue
            already = isinstance(row.get("exit"), (int, float)) or trade_tracker._f(row.get("exit")) is not None \
                or self.squared_off(row)
            if already:
                self.log(f"Pair {CommonWatch.pair_title(ev)}: {why}, but the order had already exited - nothing to do.")
                status = "not needed"
            elif self._bk(row):
                ok = self._request_exit(row, "Opponent SL")
                status = "EXIT REQUESTED" if ok else "not needed"
                self.log(f"Pair {CommonWatch.pair_title(ev)}: {why} - " + (
                    "exit requested (the exchange SL becomes MARKET)." if ok else "nothing to do."))
                if ok:
                    self.notify(f"{name} {ev['strike']}{ev['opt']}: opponent SL - exiting", "warning",
                                f"{name} exit {ev['strike']}{ev['opt']}")
            else:
                status = "not needed"
            live = cw.get(ev["id"])
            if live:
                live["squareoff"] = status
                cw.save()
            self.bump("watch", "orders")

    # ------------------------------------------------------------------ BEP Support strike chart (support_chart.py)
    async def chart_data(self, name, strike, opt, tf=5, force=False) -> dict:
        """Candles of one option for the strike chart popup: the replayed day when a replay is shown, else today.
        {"candles": [[ts, o, h, l, c, vol], ...] oldest first, "bep", "bep_src", "ik", "day", "replay", "rows"
        (that option's support rows), "err"}. One Upstox candle call per (option, timeframe), cached
        config.CHART_REFRESH_SECONDS (30) for today, for good for a replayed day."""
        mon = self.view_monitor(name)
        day = self.replay_date if self.replays else datetime.now(market_utils.IST).strftime("%Y-%m-%d")
        out = {"candles": [], "bep": None, "bep_src": None, "ik": None, "day": day, "replay": bool(self.replays),
               "rows": [dict(r) for r in mon.support.get(opt, []) if int(r["strike"]) == int(strike)], "err": ""}
        if not self.connected:
            out["err"] = "connect Upstox on Setup: the candles come from it"
            return out
        if not mon.expiry:
            out["err"] = "no expiry known yet - wait for the first scan"
            return out
        mapping, err = await run.io_bound(market_utils.option_instrument_keys, self.client, mon.expiry,
                                          config.INDEXES[name]["underlying_key"])
        ik = (mapping or {}).get(int(strike), {}).get(opt)
        if not ik:
            out["err"] = err or f"{strike}{opt} not found for expiry {mon.expiry}"
            return out
        out["ik"] = ik
        try:
            out["bep"], out["bep_src"] = await run.io_bound(mon.get_bep, self.client, int(strike))
        except Exception as ex:
            self.log(f"{name} chart {strike}{opt}: BEP error {ex}")
        key, now = (ik, int(tf), day), time.time()
        got = self._chart_candles.get(key)
        fresh = got and (out["replay"] or now - got[0] < config.CHART_REFRESH_SECONDS)
        if got and fresh and not force:
            out["candles"] = got[1]
            return out
        if out["replay"]:
            candles, err = await run.io_bound(self.client.fetch_candles, ik, day, int(tf))
        else:
            candles, err = await run.io_bound(self.client.fetch_intraday_candles, ik, int(tf))
        if candles is None:
            out["err"] = f"candles unavailable ({err})"
            out["candles"] = got[1] if got else []
            return out
        rows = [[c[0], float(c[1]), float(c[2]), float(c[3]), float(c[4]), float(c[5] or 0)] for c in candles]
        self._chart_candles[key] = (now, rows)
        if len(self._chart_candles) > 60:                    # keep the cache small
            for k in sorted(self._chart_candles, key=lambda k: self._chart_candles[k][0])[:20]:
                del self._chart_candles[k]
        out["candles"] = rows
        return out

    def chart_ltp(self, name, strike, opt, ik=None):
        """Live LTP of a charted option (no Upstox call): the 2 s LTP batch, else the live feed, else None."""
        v = self.option_ltp.get((name, int(strike), opt))
        if v is None and ik:
            v = self.feed.ltp(ik)
        return v

    # ------------------------------------------------------------------ BEP Support replay (replay.py)
    def view_monitor(self, name):
        """The monitor the BEP Support pages show: the replayed past day, else the live one."""
        return self.replays.get(name) or self.monitors[name]

    def set_support_tf(self, tf: int, now=None) -> bool:
        """Support board timeframe 1 / 3 / 5 min (decision 59): from now on new supports are found on `tf`
        candles; rows found before stay. Logged in today's switch log (saved, so a restart rebuilds the same
        board). Returns True when it changed."""
        tf = int(tf)
        if tf not in config.SUPPORT_TF_CHOICES or tf == config.SUPPORT_TF:
            return False
        now = now or _now()
        day = now.strftime("%Y-%m-%d")
        log = config.SUPPORT_TF_LOG if isinstance(config.SUPPORT_TF_LOG, dict) \
            and config.SUPPORT_TF_LOG.get("date") == day else {"date": day, "log": [["00:00:00", config.SUPPORT_TF]]}
        log = {"date": day, "log": list(log.get("log") or []) + [[now.strftime("%H:%M:%S"), tf]]}
        old, config.SUPPORT_TF, config.SUPPORT_TF_LOG = config.SUPPORT_TF, tf, log
        settings_store.save()
        self.log(f"BEP Support: {old}-min -> {tf}-min candles from {now:%H:%M:%S} (rows found before stay; "
                 f"BEP Pair cross and Near BEP stay on 5 min).")
        self.bump("board")
        return True

    ADD_CARD_KINDS = {"star": ("STAR_ADD_CARDS", "\u2b50 cards (BEP Support)", "board"),
                      "cross": ("BEP_CROSS_ADD_PAIR", "BEP cross cards (BEP Pair cross)", "cross")}

    ALERT_KINDS = {"support": ("SUPPORT_ALERTS", "BEP Support alerts", "board"),
                   "cross": ("CROSS_ALERTS", "BEP Pair cross alerts", "cross"),
                   "pair": ("PAIR_ALERTS", "Pair & \u2b50 trigger alerts", "watch"),
                   "cnear": ("COMMON_NEAR_ALERTS", "Near common price alerts", "cnear")}

    def set_alerts(self, kind: str, on: bool) -> bool:
        """Decision 64: a page's signal alerts (toast + notification) ON / OFF. Saved. The Log lines, rows and cards
        stay; order alerts are never muted by these. Returns True when it changed."""
        attr, what, ver = self.ALERT_KINDS[kind]
        on = bool(on)
        if getattr(config, attr, True) == on:
            return False
        setattr(config, attr, on)
        settings_store.save()
        self.log(f"{what} {'ON' if on else 'OFF'}"
                 + ("" if on else " - no toast / notification for these signals; the rows, cards and Log stay") + ".")
        self.bump(ver)
        return True

    def set_support_after_breakout(self, on: bool) -> bool:
        """Decision 86: count the first retest right after a breakout candle as a BEP Support. Saved. Applies to
        candles from now on (Replay: run it again). Returns True when it changed."""
        on = bool(on)
        if bool(config.SUPPORT_AFTER_BREAKOUT) == on:
            return False
        config.SUPPORT_AFTER_BREAKOUT = on
        settings_store.save()
        self.log(f"BEP Support: retest right after a breakout {'counts' if on else 'does not count'} "
                 f"(from the next candle on).")
        self.bump("board")
        return True

    def set_add_cards(self, kind: str, on: bool) -> bool:
        """Decision 60: switch whether new BEP Support \u2b50 / BEP Pair cross signals add an Order Management card.
        Saved; cards already there stay. Returns True when it changed."""
        attr, what, ver = self.ADD_CARD_KINDS[kind]
        on = bool(on)
        if getattr(config, attr, True) == on:
            return False
        setattr(config, attr, on)
        settings_store.save()
        self.log(f"Order Management: add {what} {'ON' if on else 'OFF'}"
                 + ("" if on else " - new signals still show, alert and log, but add no card; cards already there stay")
                 + ".")
        self.bump(ver)
        return True

    async def run_replay(self, date_str: str, bep_source: str) -> str:
        """Rebuilds the Support board + BEP Pair cross of a past day. Returns an error text, or "" when done."""
        if not self.connected:
            return "Connect to Upstox first (Setup)."
        if self.replay_busy:
            return "A replay is already running."
        self.replay_busy = True
        self.bump("replay")
        try:
            out = {}
            for name in self.active():
                mon, info, err = await run.io_bound(replay.build, self.client, name, date_str, bep_source,
                                                    self.monitors[name].expiry, config.SUPPORT_TF)
                if err:
                    self.log(f"{name} replay {date_str}: {err}")
                    return err
                for msg in getattr(mon, "replay_logs", []):
                    self.log(f"{name} replay: {msg}")
                out[name] = (mon, info)
            self.replays = {n: m for n, (m, _i) in out.items()}
            self.replay_date = date_str
            self.replay_info = " | ".join(i for _m, i in out.values())
            self.log(self.replay_info)
            return ""
        except Exception as ex:
            self.log(f"Replay {date_str} error: {ex}")
            return str(ex)
        finally:
            self.replay_busy = False
            self.bump("replay", "board", "cross")

    async def explain_cross(self, name, ce_strike, pe_strike, hhmm) -> list:
        """BEP Pair cross "Why no row?" for the day the BEP Support pages show (live or replay)."""
        try:
            return await run.io_bound(self.view_monitor(name).explain_cross, ce_strike, pe_strike, hhmm)
        except Exception as ex:
            return [(False, f"Check failed: {ex}")]

    def stop_replay(self):
        self.replays, self.replay_info, self.replay_date = {}, "", ""
        self.bump("replay", "board", "cross")

    def _support_alerts(self, name, alerts):
        """BEP Support alerts of one scan: the Log gets every one; one short toast + notification unless the header
        bell paused alerts or the Support board's Alerts switch is OFF (decision 64)."""
        quiet = not getattr(config, "SUPPORT_ALERTS", True)
        if config.ALERTS_PAUSED:
            self.log(f"Alerts paused: {len(alerts)} BEP support alert(s) not shown.")
        elif quiet:
            self.log(f"{len(alerts)} BEP support alert(s) not shown (Alerts OFF on the Support board).")
        for e in alerts:
            self.log(notifier.support_label(e))
        if not config.ALERTS_PAUSED and not quiet:       # one short toast per scan; full text in the Log
            self.notify("\n".join(notifier.support_short(alerts)), "positive", f"{name} BEP Support")

    def _pair_alerts(self, name, fired):
        """Pair & \u2b50 card trigger alerts ('CE triggered -> Place order'); the Log lines are written by the caller.
        Not shown when the header bell paused alerts or Pair & \u2b50's Alerts switch is OFF (decision 64)."""
        if not fired:
            return
        if config.ALERTS_PAUSED:
            self.log("Common price alert not shown (alerts paused).")
        elif not getattr(config, "PAIR_ALERTS", True):
            self.log(f"{len(fired)} Pair & \u2b50 trigger alert(s) not shown (Alerts OFF on Pair & \u2b50).")
        else:                                            # one short toast per scan; full text in the Log
            self.notify("\n".join(notifier.common_short(r) for r in fired), "positive", f"{name} Order Management")

    def _cross_signals(self, name, signals) -> bool:
        """Live BEP Pair cross signals: alert (unless paused) and add a TRIGGERED Pair row to Order Management."""
        added = False
        signals = signals or []
        if signals:
            if config.ALERTS_PAUSED:
                self.log(f"Alerts paused: {len(signals)} BEP Pair cross alert(s) not shown.")
            elif not getattr(config, "CROSS_ALERTS", True):
                self.log(f"{len(signals)} BEP Pair cross alert(s) not shown (Alerts OFF on BEP Pair cross).")
            else:                                          # one short toast per scan; full text in the Log
                self.notify("\n".join(notifier.cross_short(s) for s in signals), "positive", f"{name} BEP Pair cross")
        for sig in signals:
            self.log(notifier.cross_label(sig))
            if not getattr(config, "BEP_CROSS_ADD_PAIR", True):
                self.log(f"{name} BEP Pair cross {sig['time']} not added to Order Management "
                         f"(Add BEP cross cards OFF).")
                continue
            row, why = self.watches[name].add_cross_pair(sig)
            if row:
                added = True
                self.log(f"{name} BEP Pair cross {sig['time']} added to Order Management > Pair: "
                         f"{CommonWatch.pair_title(row)} (buffer 0) - Place order is ready.")
                for s in self.watches[name].drop_star_twins(row):
                    self.log(f"{name} \u2b50 {s['strike']}{s['opt']} at {s['trig_time']} removed from Order Management "
                             f"(BEP cross Pair card on the same option, same candle).")
            else:
                self.log(f"{name} BEP Pair cross {sig['time']} not added to Order Management: {why}.")
        return added

    def _add_star_rows(self, name, events) -> bool:
        cw, added = self.watches[name], False
        for e in events or []:
            if not getattr(config, "STAR_ADD_CARDS", True):
                self.log(f"{name} \u2b50 {e['strike']}{e['opt']} at {e['time']} not added to Order Management "
                         f"(Add \u2b50 cards OFF).")
                continue
            if not e.get("in_window"):
                n = config.AUTO_ORDER.get(name, {}).get("star_window", 4)
                self.log(f"{name} ⭐ {e['strike']}{e['opt']} at {e['time']} not added to Order Management "
                         f"(outside the ⭐ window: ATM \u00b1 {n} strikes, Setup).")
                continue
            if e.get("tf", 5) == 5 and cw.cross_twin(e["strike"], e["opt"], e["time"]):
                self.log(f"{name} \u2b50 {e['strike']}{e['opt']} at {e['time']} not added to Order Management "
                         f"(BEP cross Pair card on the same option, same candle).")
                continue
            row, how = cw.upsert_star(e)
            nth = notifier.nth_text(e.get("nth"))
            what = f"{name} ⭐ {e['strike']}{e['opt']} at {e['time']}" + (f" ({nth})" if nth else "")
            if how == "ordered":
                self.log(f"{what}: not added to Order Management (its ⭐ card was already ordered).")
            elif row:
                added = True
                self.log(f"{what} {'replaced the waiting ⭐ card' if how == 'replaced' else 'added to Order Management'}"
                         f" (BEP {e['bep']:.2f}, close {e['close']:.2f}) - Place order is ready.")
        return added

    # ------------------------------------------------------------------ background loops
    async def scan(self):
        """Main scan, every SCAN_INTERVAL_SECONDS: index LTP, BEP Support board, cards, watch, orders tracking."""
        if not self.connected:
            self.status = "Waiting for a valid Upstox token (Setup page)"
            return
        active = self.active()
        if not self._gift_busy and self.gift.due():          # GIFT Nifty: its own task, never delays the scan
            self._gift_busy = True
            background_tasks.create(self.refresh_gift())
        active = self.active()
        if not active or self._scan_busy:
            return
        self._scan_busy = True
        try:
            ltps, err = await run.io_bound(self.fetch_index_ltps, active)
            self.status = ("Monitoring " + " + ".join(active)) if market_utils.is_market_open() else \
                f"Market closed (Mon–Fri {config.MARKET_OPEN}–{config.MARKET_CLOSE} IST)"
            for name in active:
                ltp = ltps.get(name)
                if ltp is None:
                    self.log(f"ERROR: {name} LTP unavailable ({err})")
                    continue
                self.ltp[name] = ltp
                mon = self.monitors[name]
                try:
                    res = await run.io_bound(mon.step, self.client, ltp, None, _now())
                    for msg in res["logs"]:
                        self.log(msg)
                    if res["board_changed"] or res["recalculated"]:
                        self.bump("board")
                    if res.get("first_updated") or res.get("latest_updated") or res["recalculated"]:
                        self.bump("cards")

                    alerts = mon.pop_support_alerts()
                    if alerts:
                        self._support_alerts(name, alerts)
                    if res.get("cross_changed"):
                        self.bump("cross")
                    cross_failed = self.watches[name].sync_cross_failures(mon.cross.rows)   # first: frees a
                    cross_added = self._cross_signals(name, mon.pop_cross_signals())        # failed pair's strikes
                    # ⭐ after the BEP cross: a ⭐ on the cross buy leg (same option, same candle) is not added
                    star_added = self._add_star_rows(name, alerts)
                    star_failed = self.watches[name].sync_star_failures(mon.support)

                    now = _now()
                    before = [(r["id"], r["status"], r["last_time"]) for r in self.watches[name].rows]
                    fired = await run.io_bound(self.watches[name].step, self.client, mon.expiry, now)
                    auto_rows = [r for r in fired if r.get("trig_how") == "auto" or r.get("auto_fire")]
                    fired = [r for r in fired if r not in auto_rows]
                    for r in fired:
                        self.log("COMMON PRICE: " + notifier.common_label(r))
                    if fired and not market_utils.is_market_open(now):
                        self.log("Common price alert not shown (market closed).")
                    elif fired:
                        self._pair_alerts(name, fired)
                    after = [(r["id"], r["status"], r["last_time"]) for r in self.watches[name].rows]
                    if star_added or star_failed or cross_added or cross_failed or fired or before != after:
                        self.bump("watch")
                    await self._auto_fired(name, auto_rows)         # "Auto order" Pair rows: order at once

                    await self.handle_pair_exits(name)
                    await self.cancel_dead_limits(name)
                except Exception as ex:
                    self.log(f"{name} BEP monitor error: {ex}")
            for name in self.manual_only():
                try:
                    await self._manual_index_step(name)
                except Exception as ex:
                    self.log(f"{name} Manual Entry step error: {ex}")
            await self.refresh_order_tracking()
        finally:
            self._scan_busy = False

    async def _manual_index_step(self, name, now=None):
        """A Manual-Entry-only index (SENSEX, decision 75) in the scan: no Support board, no index LTP, no other
        cards. Only its current expiry (rolls over by itself), its lot size from the Upstox option contracts of
        that expiry, and a card that turned FAILED / EXITED cancels its open limit order."""
        now = now or _now()
        mon = self.monitors[name]
        logs = []
        ok = await run.io_bound(mon.ensure_expiry, self.client, now, logs.append)
        for msg in logs:
            if msg != getattr(self, "_manual_log", {}).get(name):
                self.log(msg)
            self.__dict__.setdefault("_manual_log", {})[name] = msg
        if not ok:
            return
        cfg = config.INDEXES[name]
        await run.io_bound(market_utils.option_instrument_keys, self.client, mon.expiry, cfg["underlying_key"])
        lot = market_utils.option_lot_size(cfg["underlying_key"], mon.expiry)
        if lot and lot != cfg["lot_size"] and not any(
                o.get("index") == name and (self.is_open(o) or self.entry_open(o)) for o in self.order_log):
            self.log(f"{name} lot size {cfg['lot_size']} -> {lot} (Upstox option contracts, expiry {mon.expiry}).")
            cfg["lot_size"] = lot
        await self.cancel_dead_limits(name)

    async def refresh_order_tracking(self):
        if not any(r.get("status") in trade_tracker.TRACKED for r in self.order_log):
            return
        expiries = {n: self.monitors[n].expiry for n in self.monitors}
        try:
            live_ids = {r["id"] for r in self.order_log if self.is_open(r) or self.entry_open(r)}
            updates, _err = await run.io_bound(trade_tracker.compute, self.client, self.order_log, expiries,
                                               None, dict(self.option_ltp), live_ids)
        except Exception as ex:
            self.log(f"Order tracking error: {ex}")
            return
        if updates:
            custom_exits = []
            for r in self.order_log:
                if r["id"] in updates:
                    u = updates[r["id"]]
                    hit = u.pop("custom_hit", None)
                    if hit and self._bk(r) and not r.get("c_done") and not self.squared_off(r):
                        custom_exits.append((r, hit))
                    r.update(u)
            for r, hit in custom_exits:
                if not r.get("c_done"):                   # the fast check may have done it meanwhile
                    self._apply_custom_exit(r, hit)
            if custom_exits:
                self._rewrite_orders_file()
            self.bump("orders")

    def _apply_custom_exit(self, r, hit, how=""):
        """An app CANDLE (or other custom) rule hit on an order: ask its position to exit, once (c_done)."""
        price, at, reason = hit
        ok = self._request_exit(r, reason)
        r["c_done"] = f"{at} {reason} " + ("EXIT REQUESTED" if ok else "NOT MANAGED")
        r["detail"] = f"{r.get('detail', '')} | {reason} {at} ({price}){how}: " + (
            "exit requested" if ok else "not managed in this mode").strip(" |")
        self.log(f"{r['index']} {r['strike']}{r['opt']}: {reason} at {at} ({price}){how} - "
                 + ("exit requested." if ok else "order placed in another mode: not managed now."))
        self.notify(f"{r['index']} {r['strike']}{r['opt']}: {reason} at {at} - "
                    + ("exiting" if ok else "NOT managed (other mode)"),
                    "warning" if ok else "negative", f"{r['index']} exit {r['strike']}{r['opt']}")

    FAST_CANDLE_FROM = 3          # s after a candle boundary before the first look (Upstox finishes the minute)
    FAST_CANDLE_UNTIL = 90        # s after the boundary: give up (the normal tracking still checks)

    async def check_candle_rules_fast(self):
        """Every 2 s (option tick): open broker positions with a CANDLE SL / Target are checked right after each
        of their candle closes, on their own (not after the board scan): from FAST_CANDLE_FROM s after the
        boundary, the option's 1-min Upstox candles are read until the closing minute is there, then the same
        rule check as the normal tracking (exit_rules.evaluate). One look per order and candle once it is found."""
        if self._fast_busy or not self.connected:
            return
        now = _now()
        session0 = now.replace(hour=exit_rules.SESSION_START.hour, minute=exit_rules.SESSION_START.minute,
                               second=0, microsecond=0)
        due = []
        for o in self.order_log:
            st = self._bk(o)
            if not st or not positions.is_open(st) or st.get("exit_req") or o.get("c_done") \
                    or self.squared_off(o) or st.get("mode") != config.BROKER_MODE:
                continue
            rules = [x for x in trade_tracker.custom_rules(o) if x.get("type") == "CANDLE"]
            mins = int((now - session0).total_seconds() // 60)
            for tf in sorted({int(x.get("tf") or 5) for x in rules}):
                if mins < tf:
                    continue
                b = session0 + timedelta(minutes=(mins // tf) * tf)
                age = (now - b).total_seconds()
                if 0 <= age <= self.FAST_CANDLE_UNTIL and o.setdefault("_fast", {}).get(tf) != b.isoformat():
                    due.append((o, st, rules, tf, b, age))
        if not due:
            return
        self._fast_busy = True
        try:
            expiries = {n: self.monitors[n].expiry for n in self.monitors}
            for o, st, rules, tf, b, age in due:
                if o.get("c_done") or st.get("exit_req"):
                    continue
                src = ""
                ik = st.get("ik") or o.get("ik")
                fs, close = self.feed.close_at(ik, b.timestamp()) if ik else ("none", None)
                if fs == "wait":
                    continue                               # the feed decides it within FEED_CLOSE_GRACE_SEC
                if fs == "ok":                             # live feed: the last trade before the boundary
                    m = (b - timedelta(minutes=1)).isoformat()
                    candles, src = [[m, close, close, close, close, 0]], ", live feed"
                else:                                      # REST: Upstox publishes the closing minute ~15 s later
                    if age < self.FAST_CANDLE_FROM:
                        continue
                    ik = ik or await run.io_bound(trade_tracker._instrument_key, self.client, o, expiries)
                    if not ik:
                        continue
                    candles, _err = await run.io_bound(self.client.fetch_intraday_candles, ik, 1)
                    if not self._has_candle(candles, b - timedelta(minutes=1)):   # the minute closing this bucket
                        continue                           # not published yet: look again on the next tick
                refs = {}
                ref_rules = [x for x in rules if exit_rules.ref_of(x) and int(x.get("tf") or 5) == tf]
                if ref_rules:                              # decision 96: the other strike's closing minute is needed too
                    refs = await run.io_bound(trade_tracker.ref_candles, self.client, o, ref_rules, expiries)
                    gone = [k for k in {exit_rules.ref_of(x) for x in ref_rules}
                            if not self._has_candle(refs.get(k), b - timedelta(minutes=1))]
                    if gone:
                        if age >= self.FAST_CANDLE_UNTIL - 30 and o.setdefault("_refwarn", {}).get(tf) != b.isoformat():
                            o["_refwarn"][tf] = b.isoformat()
                            txt = ", ".join(f"{k}{p}" for k, p in gone)
                            self.log(f"{o['index']} {o['strike']}{o['opt']}: no {tf}m candle yet for {txt} "
                                     "(the other-strike SL cannot decide); the safety SL-M still protects.")
                            self.notify(f"{o['index']} {o['strike']}{o['opt']}: no candle data for {txt}: "
                                        "other-strike SL waiting", "warning", f"{o['index']} refwarn {o['id']}")
                        continue                           # not published yet: look again on the next tick
                o["_fast"][tf] = b.isoformat()
                hit = exit_rules.evaluate(st.get("fill"), (st.get("fill_time") or o.get("time", ""))[:8],
                                          candles, rules, _now(), eod=False, ref_candles=refs)
                if hit and not o.get("c_done") and not st.get("exit_req"):
                    lag = (_now() - b).total_seconds()
                    self._apply_custom_exit(o, hit, how=f" [{lag:.0f} s after the close{src}]")
                    self._rewrite_orders_file()
                    self.bump("orders", "watch")
        except Exception as ex:
            self.log(f"Fast candle-rule check error: {ex}")
        finally:
            self._fast_busy = False

    @staticmethod
    def _has_candle(candles, start) -> bool:
        for c in candles or []:
            try:
                t = datetime.fromisoformat(c[0])
            except (TypeError, ValueError, IndexError):
                continue
            t = t.astimezone(market_utils.IST) if t.tzinfo else market_utils.IST.localize(t)
            if t == start:
                return True
        return False

    # ------------------------------------------------------------------ broker orders: entry + position (PR 3)
    def _bk(self, o):
        """The order's broker position state (positions.py), parsed once and kept on the row; None for rows
        without one."""
        if not o:
            return None
        if o.get("_bk") is None:
            try:
                o["_bk"] = json.loads(o.get("bk") or "null")
            except (TypeError, ValueError):
                o["_bk"] = None
            if o["_bk"] is None:
                o["_bk"] = False
        return o["_bk"] or None

    def _manager(self):
        self._last_pm = positions.PositionManager(self.broker, float(config.AUTO_ORDER_SL_LIMIT_GAP))
        return self._last_pm

    def _order_plan(self, sig) -> dict:
        """SL / Target / trail of a new order (positions.new_state plan) from the signal's params and app rules."""
        cfg = config.AUTO_ORDER[sig["index"]]
        p, app = sig.get("params") or {}, sig.get("app_rules") or {}
        sl = None if p.get("is_sl") is False else {"type": p.get("sl_type", cfg.get("sl_type", "POINT")),
                                                   "value": float(p.get("sl", cfg.get("sl")))}
        tgt = None if p.get("is_tgt") is False else {"type": p.get("tgt_type", cfg.get("tgt_type", "POINT")),
                                                     "value": float(p.get("tgt", cfg.get("tgt")))}
        max_sl = c_lvl = None
        c_ref = False
        c_sl = exit_rules.parse(app.get("c_sl"))
        if sl is None and c_sl and c_sl.get("type") == "CANDLE" and sig.get("kind") != "opening":
            # CANDLE SL (user, 3 Dec): the app exits on the close; the exchange holds a far safety SL-M at
            # level - max_sl (Setup switch OFF = none)
            max_sl = self.candle_safety_pts(cfg)
            c_lvl = float(c_sl["value"])
            if exit_rules.ref_of(c_sl):               # decision 96: the level is on ANOTHER strike, so the exchange
                c_lvl = None                          # safety SL-M sits at fill - max_sl of this option instead
                c_ref = True
        trail = None
        t = self.app_trail({"c_trail": app.get("c_trail", "")})
        if t:
            trail = {"trigger": float(t["trigger"]), "gap": float(t["gap"]), "step": float(t.get("step") or 1)}
        elif p.get("trail", cfg.get("trail")):
            trail = {"trigger": float(p.get("trail_trigger", cfg.get("trail_trigger", 20))),
                     "gap": float(p.get("trail_gap", cfg.get("trail_gap", 20))),
                     "step": float(p.get("trail_point", cfg.get("trail_point", 1)) or 1)}
        return {"sl": sl, "max_sl": max_sl, "c_lvl": c_lvl, "c_safe": True, "c_ref": c_ref, "tgt": tgt, "trail": trail}

    @staticmethod
    def candle_safety_pts(cfg):
        """Points of the exchange safety SL-M under a CANDLE SL level (Setup), None when the switch is OFF / 0."""
        if not cfg.get("candle_safety", True):
            return None
        return float(cfg.get("candle_max_sl", 17) or 0) or None

    @staticmethod
    def _payload(sig, plan, mode, broker_name, tag, lots, units) -> dict:
        """What was sent, kept in the orders file (JSON column). Uses the keys trade_tracker._params reads."""
        sl, tgt, tr = plan.get("sl"), plan.get("tgt"), plan.get("trail")
        return {"type": "broker_order", "broker": broker_name, "mode": mode, "order_type": "MARKET",
                "transaction_type": "BUY", "qty": lots, "units": units, "tag": tag,
                "is_sl": bool(sl), "sl_type": (sl or {}).get("type", ""), "sl_value": (sl or {}).get("value"),
                "max_sl": plan.get("max_sl"),
                "is_tgt": bool(tgt), "tgt_type": (tgt or {}).get("type", ""), "tgt_value": (tgt or {}).get("value"),
                "is_trail_set": bool(tr), "trail_trigger": (tr or {}).get("trigger"),
                "trail_gap": (tr or {}).get("gap"), "trail_point": (tr or {}).get("step")}

    async def place_entry(self, sig) -> dict:
        """Sends one entry (market BUY) through the broker of the current mode and starts its position.
        Returns {"status": sent|dry_run|failed|blocked, "message", "payload", "detail", "bk"}.
        Pause algo and (Sandbox / Live) the daily order limit apply. The SL goes to the exchange after the fill."""
        name, mode = sig["index"], config.BROKER_MODE
        lots = int((sig.get("params") or {}).get("qty") or config.AUTO_ORDER[name]["qty"])
        units = lots * int(config.INDEXES[name]["lot_size"])
        plan = self._order_plan(sig)
        self._tag_seq += 1
        tag = f"BEP-{_now().strftime('%H%M%S')}-{self._tag_seq}"
        payload = self._payload(sig, plan, mode, self.broker.name, tag, lots, units)
        head = f"{name} {sig['opt']} {sig['strike']} [{sig.get('kind_label', 'Opening candle')}]"
        if config.AUTO_ORDER_PAUSED:
            return {"status": "blocked", "message": f"Algo trading is PAUSED; NOT sent: {head}", "payload": payload,
                    "detail": "Algo trading paused"}
        if sig.get("kind") != "opening" and not sig.get("loss_ok"):          # max loss per day (09:15 exempt)
            ml = self.max_loss_state(name)
            if ml["hit"]:
                why = (f"Max loss per day reached (loss ₹{ml['loss']:,.0f}, limit ₹{ml['limit']:,.0f})")
                return {"status": "blocked", "message": f"{why}; NOT sent: {head}", "payload": payload,
                        "detail": why}
        if not sig.get("count_ok"):                     # Max trades/day (Sandbox / Live): ⚡ asks first
            tr = self.trades_state(mode)
            if tr["hit"]:
                why = f"Max trades/day reached ({tr['count']} of {tr['limit']} trades today)"
                return {"status": "blocked", "message": f"{why}; NOT sent: {head}", "payload": payload,
                        "detail": why}
        ik, err = await self.option_key(name, sig["strike"], sig["opt"])
        if not ik:
            return {"status": "failed", "message": f"ORDER FAILED {head}: {err}", "payload": payload,
                    "detail": err}
        ent = sig.get("entry") or {}
        etype = ent.get("type") or bk.MARKET
        eprice, etrig = float(ent.get("price") or 0), float(ent.get("trigger") or 0)
        payload.update(order_type=etype, price=eprice or None, trigger_price=etrig or None)
        prod = bk.DELIVERY if sig.get("product") == bk.DELIVERY else bk.INTRADAY      # decision 77
        st = positions.new_state(mode, tag, ik, units, plan, float(sig["ltp"]), sig.get("kind", ""),
                                 etype=etype, eprice=eprice, etrig=etrig, product=prod)
        ref = float(sig["ltp"])
        if mode == "dry" and etype != bk.MARKET and not market_utils.is_market_open():
            ref = None                                # a stale pre-open LTP must not fill a dry-run limit
        req = bk.OrderRequest(ik, bk.BUY, units, etype, price=eprice, trigger_price=etrig, tag=tag,
                              symbol=f"{name} {int(sig['strike'])} {sig['opt']}", ref_price=ref, product=prod)
        res = await run.io_bound(self._manager().place_entry, st, req, _stamp())
        label = brokers.MODE_LABELS[mode].upper()
        candle_txt = (f"candle SL {plan['c_lvl']:g} by the app, " if plan.get("c_lvl") is not None else "")
        plan_txt = (("DELIVERY (held overnight, exits on expiry day), " if prod == bk.DELIVERY else "") + candle_txt + ("safety SL-M" if candle_txt else "SL" if etype == bk.MARKET else "SL (from the fill)") +
                    f" {positions.sl_trigger(plan, eprice or float(sig['ltp'])) or '-'} at the exchange after the fill"
                    + (f", target {positions.target_level(plan, float(sig['ltp']))}" if plan.get("tgt") else
                       ", no target")
                    + (f", trail {plan['trail']['trigger']:g}/{plan['trail']['gap']:g}" if plan.get("trail") else ""))
        if not res.ok and st.get("unsure"):          # no reply: it MAY be at the exchange (decision 40)
            status = "dry_run" if mode == "dry" else "sent"
            detail = (f"{label} {bk.describe(req)}: NO REPLY from Upstox ({res.message}); the app looks for it in "
                      f"the order book and sends nothing again; {plan_txt}")
            self.notify(f"{head}: no reply from Upstox - checking the order book (do NOT place it again)",
                        "warning", f"{name} no reply")
            return {"status": status, "message": f"ORDER {label} {head}: {detail}", "payload": payload,
                    "detail": detail, "bk": st}
        if res.ok:
            status = "dry_run" if mode == "dry" else "sent"
            detail = f"{label} {bk.describe(req)}, order {res.order_id}; {plan_txt}"
            return {"status": status, "message": f"ORDER {label} {head} (LTP {float(sig['ltp']):.2f}): {detail}",
                    "payload": payload, "detail": detail, "bk": st}
        detail = f"{res.message}" + (f" ({res.code})" if res.code else "")
        return {"status": "failed", "message": f"ORDER FAILED {head}: {detail}", "payload": payload,
                "detail": detail + (" (not retried)" if not res.uncertain else "")}

    def _request_exit(self, o, reason) -> bool:
        """Asks the position manager to exit this order (done on the next 2 s tick)."""
        st = self._bk(o)
        if not st or st.get("mode") != config.BROKER_MODE:
            return False
        if self._later(lambda: self._request_exit(o, reason), f"#{o['id']} exit ({reason})"):
            return True
        ok = positions.PositionManager.request_exit(st, reason, _stamp())
        if ok:
            o["detail"] = f"{o.get('detail', '')} | Exit requested: {reason} {_stamp()}".strip(" |")
            self._rewrite_orders_file()
            self.bump("orders", "watch")
        return ok

    def outside_closable(self, o) -> bool:
        """An open broker position (any mode) that can be marked "Closed in Upstox" (decision 71)."""
        st = self._bk(o)
        return bool(st) and o.get("status") in ("SENT", "DRY RUN") and positions.is_open(st)

    def outside_fill_price(self, o):
        """The average price of SELLs on this option that the app did not send, from the last order book read
        (None when there is none / no book): the price to suggest in the Closed in Upstox popup."""
        st = self._bk(o)
        book = getattr(getattr(self, "_last_pm", None), "book", None) or {}
        ik = (st or {}).get("ik") or o.get("ik")
        claimed = set((getattr(self, "_ext_check", None) or {}).get("claimed") or ())
        mine = set()
        for x in self.order_log:
            sx = self._bk(x)
            if sx:
                mine |= positions.known_ids(sx)
        rows = [b for b in book.values() if (b.side or "").upper() == "SELL" and int(b.filled_qty or 0) > 0
                and ((b.raw or {}).get("instrument_token") or (b.raw or {}).get("instrument_key")) == ik
                and b.order_id not in mine
                and b.order_id not in claimed and not str(b.tag or "").startswith(positions.APP_TAG)]
        q = sum(int(b.filled_qty) for b in rows)
        if not q or not all(b.avg_price for b in rows):
            return None
        return round(sum(float(b.avg_price) * int(b.filled_qty) for b in rows) / q, 2)

    def close_outside(self, order_id, price=None) -> str:
        """"Closed in Upstox" (decision 71): the position was closed in the Upstox app. In its own mode the next
        2 s tick cancels the app's exchange SL (and any exit SELL still working) by order ID and closes the order
        at `price`, sending NO SELL. In another mode the app has no broker for it: the order is closed here and
        the SL must be cancelled in the Upstox app. Returns "" or why not."""
        o = next((x for x in self.order_log if x["id"] == order_id), None)
        st = self._bk(o)
        if not o or not st or not self.outside_closable(o):
            return "this order is not open"
        if self._later(lambda: self.close_outside(order_id, price), f"#{order_id} closed in Upstox"):
            return ""
        px = round(float(price), 2) if price not in (None, "") else None
        what = f"{o['index']} {o['strike']}{o['opt']} #{o['id']}"
        if st.get("mode") == config.BROKER_MODE and market_utils.is_market_open():
            st["ext_close"] = {"price": px, "time": _stamp()}
            o["detail"] = f"{o.get('detail', '')} | Closed in Upstox (marked) {_stamp()}".strip(" |")
            self.log(f"{what}: marked Closed in Upstox @ {px} - the app cancels its exchange SL on the next tick "
                     "and sends no SELL.")
        else:
            st.update(exit=px if px is not None else st.get("fill"), exit_time=_stamp(),
                      exit_reason=positions.EXT_REASON, closed=positions.EXT_REASON, alert="")
            o.update(exit=st["exit"], exit_time=_stamp()[:5], exit_reason=positions.EXT_REASON)
            o["detail"] = f"{o.get('detail', '')} | Closed in Upstox (marked) {_stamp()} @ {st['exit']}".strip(" |")
            card = self._card_for_order(o)
            if card and card.get("status") != "exited":
                card["status"] = "exited"
                self.watches[o["index"]].save()
            why = ("market closed" if st.get("mode") == config.BROKER_MODE
                   else f"{st.get('mode', '?').upper()} order, the app is in another mode")
            self.log(f"{what}: marked Closed in Upstox @ {st['exit']} ({why}): cancel its SL order in the Upstox "
                     "app if it is still open.")
            self.notify(f"{o['index']} {o['strike']}{o['opt']}: closed - cancel its SL order in the Upstox app "
                        "if it is still open", "warning")
        self._rewrite_orders_file()
        self.bump("orders", "watch")
        return ""

    def open_lots(self, o) -> int:
        """Lots still held by a broker position (after partial exits); 0 if none / closed."""
        st = self._bk(o)
        if not st or not positions.is_open(st):
            return 0
        return positions.held(st) // int(config.INDEXES.get(o.get("index"), {}).get("lot_size", 1) or 1)

    def partial_exitable(self, o) -> bool:
        """The order can sell part of its lots now: open broker position in this mode, 2+ lots held, nothing
        else running."""
        st = self._bk(o)
        return bool(st) and st.get("mode") == config.BROKER_MODE and self.open_lots(o) >= 2 \
            and not st.get("exit_req") and not st.get("part_req") and not positions.entry_open(st) \
            and not self.squared_off(o)

    def partial_exit(self, order_id, lots) -> str:
        """Sells `lots` of an open order now (market); the exchange SL is lowered to what stays first.
        Not blocked by Pause algo / the daily limit (an exit). Returns "" or why not."""
        o = next((x for x in self.order_log if x["id"] == order_id), None)
        st = self._bk(o)
        if not o or not st:
            return "not a broker order"
        if self._later(lambda: self.partial_exit(order_id, lots), f"#{order_id} partial exit"):
            return ""
        if st.get("mode") != config.BROKER_MODE:
            return f"this order was placed in {st.get('mode', '?').upper()} mode - switch back to it first"
        lot = int(config.INDEXES.get(o["index"], {}).get("lot_size", 1) or 1)
        held = self.open_lots(o)
        if not 1 <= int(lots) < held:
            return f"choose 1 to {held - 1} lot(s) ({held} open); Square off closes all"
        why = positions.PositionManager.request_partial(st, int(lots) * lot, _stamp())
        if why:
            return why
        left = self.open_lots(o) - int(lots)
        o["detail"] = f"{o.get('detail', '')} | Partial exit requested: {int(lots)} lot(s) {_stamp()}".strip(" |")
        self.log(f"{o['index']} {o['strike']}{o['opt']} #{o['id']}: partial exit {int(lots)} lot(s) requested; "
                 f"{left} lot(s) stay (the exchange SL is lowered first).")
        self._rewrite_orders_file()
        self.bump("orders", "watch")
        return ""

    def entry_open(self, o) -> bool:
        """The order's Limit / Stop-limit entry still waits (or is partly filled) at the exchange."""
        st = self._bk(o)
        if st:
            return st.get("etype", bk.MARKET) != bk.MARKET and positions.entry_open(st)
        return False

    def entry_cancellable(self, o) -> bool:
        st = self._bk(o)
        if st:
            return self.entry_open(o) and not st.get("cancel_req") and st.get("mode") == config.BROKER_MODE
        return False

    def entry_modifiable(self, o) -> bool:
        """A broker Limit / Stop-limit entry that still waits (or is partly filled) can be modified in place."""
        st = self._bk(o)
        return bool(st) and self.entry_cancellable(o) and not st.get("exit_req")

    def check_modify(self, o, lots, trigger, limit, ltp):
        """'' when the new values are fine, else the reason (same checks as at the place button)."""
        st = self._bk(o)
        lot = int(config.INDEXES.get(o["index"], {}).get("lot_size", 1) or 1)
        try:
            lots, limit = int(lots), float(limit)
        except (TypeError, ValueError):
            return "Enter the lots and the limit price."
        if lots < 1:
            return "Lots must be 1 or more."
        if lots * lot < int(st.get("fill_qty") or 0):
            return f"{int(st['fill_qty']) // lot} lot(s) are already filled: lots can't go below that."
        if limit <= 0:
            return "The limit price must be above 0."
        if st.get("etype") == bk.SL and not st.get("triggered"):
            try:
                trigger = float(trigger)
            except (TypeError, ValueError):
                return "Enter the trigger price."
            if ltp is not None and trigger <= ltp:
                return f"Stop-limit: the trigger {trigger:.2f} must be above the LTP {ltp:.2f}."
            if limit < trigger:
                return f"The limit {limit:.2f} must be at or above the trigger {trigger:.2f}."
        return ""

    async def modify_entry(self, order_id, lots, trigger, limit):
        """Modifies THIS order's waiting Limit / Stop-limit entry in place (broker modify by its order ID): lots,
        trigger (a Stop-limit not triggered yet) and limit price. Not blocked by Pause algo / limits (same order).
        Returns (ok, message); a refusal leaves the old order as it was."""
        o = next((x for x in self.order_log if x["id"] == order_id), None)
        if not o or not self.entry_modifiable(o):
            return False, "This order can't be modified any more (filled, cancelled or exiting)."
        st = self._bk(o)
        ltp = self.option_ltp.get(self._opt_key(o))
        why = self.check_modify(o, lots, trigger, limit, ltp)
        if why:
            return False, why
        lot = int(config.INDEXES.get(o["index"], {}).get("lot_size", 1) or 1)
        lots, limit = int(lots), round(float(limit), 2)
        stop = st.get("etype") == bk.SL
        new_trig = round(float(trigger), 2) if stop and not st.get("triggered") else None
        for _ in range(300):                               # never modify while the 2 s position step runs
            if not self._bk_busy:
                break
            await asyncio.sleep(0.1)
        else:
            return False, "The position step is still busy (Upstox slow?). Try again in a few seconds."
        self._bk_busy = True
        try:
            res = await run.io_bound(self.broker.modify, st["entry_id"], order_type=st.get("etype"), price=limit,
                                     trigger_price=new_trig if new_trig is not None else (st.get("etrig") or None),
                                     quantity=lots * lot)
            what = f"{o['index']} {o['strike']}{o['opt']} #{o['id']}"
            if not res.ok:
                self.log(f"{what}: modify REFUSED ({res.message}); the old order stays as it was.")
                self.notify(f"{o['index']} {o['strike']}{o['opt']}: modify refused - {res.message}", "negative",
                            f"{o['index']} modify {o['strike']}{o['opt']}")
                return False, f"Refused: {res.message}. The old order stays as it was."
            old_lots = int(trade_tracker._f(o.get("qty")) or 0) or int(st.get("units", 0)) // lot
            changes = []
            if lots != old_lots:
                changes.append(f"{old_lots} → {lots} lots")
            if new_trig is not None and abs(new_trig - float(st.get("etrig") or 0)) > 1e-9:
                changes.append(f"trigger {float(st.get('etrig') or 0):.2f} → {new_trig:.2f}")
            if abs(limit - float(st.get("eprice") or 0)) > 1e-9:
                changes.append(f"limit {float(st.get('eprice') or 0):.2f} → {limit:.2f}")
            st.update(units=lots * lot, eprice=limit)
            if new_trig is not None:
                st["etrig"] = new_trig
            o["qty"] = lots
            text = "Modified: " + (", ".join(changes) or "no change")
            o["detail"] = f"{o.get('detail', '')} | {text} {_stamp()}".strip(" |")
            self.log(f"{what}: {text}.")
            self.notify(f"{o['index']} {o['strike']}{o['opt']}: {text}", "positive",
                        f"{o['index']} modify {o['strike']}{o['opt']}")
            self._rewrite_orders_file()
            self.bump("orders", "watch")
            return True, text
        finally:
            self._bk_busy = False
            self._run_later()

    def _later(self, fn, what) -> bool:
        """The 2 s position step is running on its worker thread: a change to a position waits for it to end, so
        the step can't overwrite it (decision 41). True = it was deferred."""
        if not getattr(self, "_bk_busy", False):
            return False
        self._bk_later.append(fn)
        self.log(f"{what}: applied right after the running position step.")
        return True

    def _run_later(self):
        todo, self._bk_later = list(getattr(self, "_bk_later", [])), []
        for fn in todo:
            try:
                fn()
            except Exception as ex:
                self.log(f"Deferred position change error: {ex}")

    def _card_for_order(self, o):
        cw = self.watches.get(o.get("index"))
        if not cw:
            return None
        return next((r for r in cw.rows if r.get("order_id") == o["id"]), None)

    def _paper_ticks(self, items):
        """Dry run (user, 2 Dec, Bug 2): every live-feed trade of the open positions' options since the last round,
        {ik: [(ltt ms, ltp)]}, so a Limit / Stop-limit / SL fills on a dip that bounced back between two 2 s reads.
        Trades from before an order was placed are skipped by the paper broker (placed_ms)."""
        seen = self.__dict__.setdefault("_paper_seen", {})
        out = {}
        for _k, _st, ik, _ltp in items:
            if not ik or ik in out:
                continue
            last = self.feed.last_ltt(ik)
            if last is None:                             # feed down / option not on the feed: 2 s LTP only
                seen.pop(ik, None)
                out[ik] = []
                continue
            out[ik] = self.feed.ticks_since(ik, seen.get(ik, 0))   # the paper broker skips trades before an order
            seen[ik] = last
        return out

    async def broker_tick(self):
        """Every OPTION_LTP_SECONDS (market hours): moves every open broker position on (positions.py)."""
        if self._bk_busy:
            return
        items, rows = [], {}
        for o in self.order_log:
            st = self._bk(o)
            if not st or st.get("closed") or st.get("mode") != config.BROKER_MODE:
                continue
            items.append((o["id"], st, st.get("ik") or o.get("ik"), self.option_ltp.get(self._opt_key(o))))
            rows[o["id"]] = o
        if not items:
            return
        self._bk_busy = True
        read_at = self.option_ltp_at                     # the LTPs this round works with were read then
        try:
            now = _now()
            eod = config.EOD_EXIT_TIME if now.strftime("%H:%M") >= config.EOD_EXIT_TIME else ""
            today = now.strftime("%Y-%m-%d")
            for _k, st_i, _ik, _l in items:                 # a Delivery position exits on its expiry day only (77)
                st_i["exp_today"] = str(rows[_k].get("expiry") or "")[:10] == today
            ticks = self._paper_ticks(items) if config.BROKER_MODE == "dry" else None
            app_ids = set()
            for o in self.order_log:                     # every order this app sent today (decision 71)
                st_o = self._bk(o)
                if st_o:
                    app_ids |= positions.known_ids(st_o)
            ext = self.__dict__.setdefault("_ext_check", {})
            events = await run.io_bound(self._manager().tick, items, _stamp(), eod, ticks, ext, app_ids)
        except Exception as ex:
            self.log(f"Broker tick error: {ex}")
            return
        finally:
            self._bk_busy = False
            self._run_later()
        for ev in events:
            o = rows.get(ev["key"])
            if o is None:
                continue
            what = f"{o['index']} {o['strike']}{o['opt']} #{o['id']}"
            kind = ev["kind"]
            if kind == "fill":
                o["entry"], o["filled_qty"] = ev["price"], ev["qty"]
                self.log(f"{what}: entry filled {ev['qty']} @ {ev['price']:.2f}.")
            elif kind == "sl":
                self.log(f"{what}: {ev['text']}.")
            elif kind == "partial":
                lot = int(config.INDEXES.get(o["index"], {}).get("lot_size", 1) or 1)
                fill = (self._bk(o) or {}).get("fill")
                pnl = round((ev["price"] - fill) * ev["qty"], 2) if fill is not None else None
                o["detail"] = (f"{o.get('detail', '')} | Partial exit {ev['qty'] // lot} lot(s) @ {ev['price']} "
                               f"{ev['time']}" + (f", P&L {pnl}" if pnl is not None else "")).strip(" |")
                self.log(f"{what}: PARTIAL EXIT {ev['qty']} @ {ev['price']}" + (f" (P&L {pnl})" if pnl is not None else "")
                         + f"; {ev['left']} units ({ev['left'] // lot} lot(s)) stay.")
                self.notify(f"{o['index']} {o['strike']}{o['opt']}: partial exit {ev['qty'] // lot} lot(s) @ {ev['price']}"
                            f" - {ev['left'] // lot} lot(s) stay", "info", f"{o['index']} partial exit")
            elif kind == "exit":
                o.update(exit=ev["price"], exit_time=ev["time"][:5], exit_reason=ev["reason"])
                o["detail"] = f"{o.get('detail', '')} | Exit: {ev['reason']} {ev['time']} @ {ev['price']}{self._exit_timing(ev, read_at)}".strip(" |")
                card = self._card_for_order(o)
                if card and card.get("status") != "exited":
                    card["status"] = "exited"
                    self.watches[o["index"]].save()
                self.log(f"{what}: EXIT {ev['reason']} @ {ev['price']}{self._exit_timing(ev, read_at)}.")
                self.notify(f"{o['index']} {o['strike']}{o['opt']}: exit {ev['reason']} @ {ev['price']}",
                            "info", f"{o['index']} exit {o['strike']}{o['opt']}")
            elif kind == "cancelled":
                o["status"] = "CANCELLED"
                o["detail"] = f"{o.get('detail', '')} | {ev['text']}".strip(" |")
                card = self._card_for_order(o)
                if card:
                    self.watches[o["index"]].set_order_status(card["id"], "CANCELLED")
                self.log(f"{what}: {ev['text']}.")
                self.notify(f"{o['index']} {o['strike']}{o['opt']}: {ev['text']}", "info")
            elif kind == "failed":
                o["status"] = "FAILED"
                o["detail"] = f"{o.get('detail', '')} | {ev['text']}".strip(" |")
                card = self._card_for_order(o)
                if card:
                    self.watches[o["index"]].set_order_status(card["id"], "FAILED")
                self.log(f"{what}: {ev['text']}.")
                self.notify(f"{o['index']} {o['strike']}{o['opt']}: {ev['text']}", "negative")
            elif kind == "alert":
                o["detail"] = f"{o.get('detail', '')} | ALERT {ev['text']} {_stamp()}".strip(" |")
                self.log(f"ALERT {what}: {ev['text']}.")
                self.notify(f"{o['index']} {o['strike']}{o['opt']}: {ev['text']}"
                            + (" - use Square off / Exit now" if ev.get("hint", True) else ""),
                            "negative", f"{o['index']} {ev['text'][:20]} {o['strike']}{o['opt']}")
            else:
                self.log(f"{what}: {ev.get('text', '')}")
        self._rewrite_orders_file()
        self.bump("orders", "watch")

    def other_mode_open(self) -> dict:
        """{mode: count} of positions still open (or entries still waiting) that were placed in ANOTHER order mode
        than the current one: they are not managed now (no trail / target / 15:15). After a restart the app is in
        Setup "Start in" (decision 69), so e.g. Live positions show here when it starts in Dry run (decision 40)."""
        out = {}
        for o in self.order_log:
            st = self._bk(o)
            if not st or st.get("closed") or st.get("mode") == config.BROKER_MODE:
                continue
            if st.get("fill") is not None or positions.entry_open(st) or st.get("unsure"):
                out[st.get("mode")] = out.get(st.get("mode"), 0) + 1
        return out

    def warn_other_modes(self):
        """One notification when positions of another mode are found (again after they are all managed)."""
        om = self.other_mode_open()
        live = {m: n for m, n in om.items() if m != "dry"}
        key = tuple(sorted(live.items()))
        if live and key != getattr(self, "_other_warned", ()):
            text = ", ".join(f"{n} {brokers.MODE_LABELS.get(m, m).upper()}" for m, n in live.items())
            self.log(f"ALERT: {text} position(s) are NOT managed in {brokers.MODE_LABELS.get(config.BROKER_MODE)} "
                     "mode (only their exchange SL protects them) - switch the order mode on Setup.")
            self.notify(f"{text} position(s) not managed - switch the order mode on Setup", "negative",
                        "Positions not managed")
        self._other_warned = key

    @staticmethod
    def _exit_timing(ev, read_at) -> str:
        """' (LTP read 10:47:32, SL 135.00, 6.60 below)' for the exit Log line (user, 1 Dec: SL exits looked slow)."""
        bits = []
        if read_at is not None:
            bits.append(f"LTP read {read_at.strftime('%H:%M:%S')}")
        sl = ev.get("sl")
        if sl is not None and ev.get("reason") in ("SL", "Trailing SL", "Safety SL") and ev.get("price") is not None:
            diff = round(float(sl) - float(ev["price"]), 2)
            bits.append(f"SL {float(sl):.2f}" + (f", {diff:.2f} below" if diff > 0.004 else ""))
        return f" ({', '.join(bits)})" if bits else ""

    # ------------------------------------------------------------------ manual square-off
    @staticmethod
    def squared_off(r) -> bool:
        """A manual square-off was sent (live) or recorded (dry run) for this order."""
        return str(r.get("sq") or "").startswith(("SENT", "DRY RUN"))

    def is_open(self, r) -> bool:
        """Order still holds a position: a placed broker position (positions.py) with something filled and no exit."""
        st = self._bk(r)
        return bool(st) and r.get("status") in ("SENT", "DRY RUN") and positions.is_open(st)

    def open_on_option(self, index, strike, opt, exclude_id=None) -> list:
        """Open orders on the same option (asked before placing another order on it)."""
        try:
            k = int(float(strike))
        except (TypeError, ValueError):
            return []
        return [o for o in self.order_log if o["id"] != exclude_id and o.get("index") == index
                and o.get("opt") == opt and int(float(o.get("strike") or 0)) == k and self.is_open(o)]

    @staticmethod
    def order_label(o) -> str:
        return f"#{o['id']} {o.get('kind', 'Opening candle')} {o.get('time', '')}"

    async def square_off(self, order_id, reason="Manual square-off"):
        """Exits THIS order only: its exchange SL order becomes MARKET (or a market SELL without one) on the next
        2 s tick. Not blocked by Pause algo / the daily limit. Returns {"status", "message"} or None."""
        o = next((x for x in self.order_log if x["id"] == order_id), None)
        if not o:
            return None
        st = self._bk(o)
        if not st:
            self.log(f"#{order_id}: not a broker order - square it off in the Upstox app.")
            return {"status": "failed", "message": "not a broker order"}
        if st.get("mode") != config.BROKER_MODE:
            msg = (f"#{order_id} was placed in {brokers.MODE_LABELS.get(st.get('mode'), st.get('mode'))} mode; "
                   f"switch the order mode back to square it off.")
            self.notify(msg, "warning")
            return {"status": "failed", "message": msg}
        if not self._request_exit(o, reason):
            return None
        t = _stamp()
        o["sq"] = f"SENT {t}" if st.get("mode") != "dry" else f"DRY RUN {t}"
        self.log(f"{o['index']} {o['strike']}{o['opt']} #{o['id']}: {reason} - exit requested.")
        self.notify(f"{o['index']} {o['strike']}{o['opt']}: {reason} - exiting", "warning",
                    f"{o['index']} square-off {o['strike']}{o['opt']}")
        self._rewrite_orders_file()
        self.bump("orders", "watch")
        return {"status": "sent" if st.get("mode") != "dry" else "dry_run", "message": "exit requested"}

    async def square_off_all(self):
        """Exits every open order (each one on its own)."""
        results = []
        for o in list(self.order_log):
            if self.is_open(o):
                results.append(await self.square_off(o["id"], "Square off all"))
        return [r for r in results if r]

    # ------------------------------------------------------------------ Limit / Stop-limit entries
    @staticmethod
    def _opt_key(o):
        try:
            return o["index"], int(float(o["strike"])), o["opt"]
        except (KeyError, TypeError, ValueError):
            return None

    def limit_active(self) -> dict:
        """Count for the header banner: Limit / Stop-limit entries waiting at the exchange (nothing filled yet)."""
        waiting = 0
        for o in self.order_log:
            st = self._bk(o)
            if st:                                    # broker position: its SL is at the exchange
                if self.entry_open(o) and st.get("fill") is None:
                    waiting += 1
        return {"waiting": waiting}

    async def place_limit_order(self, name, row_id):
        """⚡ on a Limit / Stop-limit card (PR 4): a LIMIT BUY at the card's price, or an SL BUY (stop-limit:
        waits at the exchange until the LTP rises to the trigger, then a limit). After the fill it is the same
        position as a market entry: exchange SL, trailing, target, exits (positions.py)."""
        cw = self.watches[name]
        r = cw.get(row_id)
        if not r or r["status"] != "triggered" or r.get("order_status") in ORDER_LOCKED:
            return None
        price = self.limit_price(r)
        if not price:
            self.notify(f"{name} {r['strike']}{r['opt']}: set the limit price first.", "warning")
            return None
        trigger = self.stop_prices(r)[0]
        ltp = self.row_live_ltp(name, r)
        if ltp is None:
            ltp = await self.quote_option(name, r["strike"], r["opt"])
        if trigger and ltp is not None and ltp >= trigger:
            self.notify(f"{name} {r['strike']}{r['opt']}: the LTP {ltp:.2f} is already at or above the trigger "
                        f"{trigger:.2f} - raise the trigger, or use Limit / Market.", "warning")
            return None
        entry = {"type": bk.SL if trigger else bk.LIMIT, "price": float(price), "trigger": float(trigger or 0)}
        note = (f"STOP-LIMIT trigger {trigger:.2f} limit {price:.2f}" if trigger else f"LIMIT {price:.2f}") + (
            f", LTP {ltp:.2f} at the click" if ltp is not None else "")
        res = await self.place_watch_order(name, row_id, fill_ltp=ltp, entry_note=note, entry=entry)
        if res:
            st = ORDER_STATUS.get(res["status"], res["status"].upper())
            if res["status"] == "dry_run" and not market_utils.is_market_open():
                st += " (market not open yet: the dry-run limit waits for 09:15)"
            self.notify(f"{name} {r['strike']}{r['opt']}: "
                        + (f"STOP-LIMIT {trigger:.2f} → {price:.2f} " if trigger else f"LIMIT {price:.2f} ") + st
                        + ("" if res["status"] in ("sent", "dry_run") else f" - {res['detail']}"),
                        {"sent": "positive", "dry_run": "info"}.get(res["status"], "negative"),
                        f"{name} limit {r['strike']}{r['opt']}")
        return res

    async def cancel_limit(self, order_id, reason="Cancelled by you"):
        """Cancels THIS order's unfilled Limit / Stop-limit entry by its order ID (a filled part stays, with its
        exchange SL). Done on the next 2 s tick."""
        o = next((x for x in self.order_log if x["id"] == order_id), None)
        st = self._bk(o)
        if st and self.entry_cancellable(o) and self._later(
                lambda: background_tasks.create(self.cancel_limit(order_id, reason)), f"#{order_id} cancel"):
            return {"status": "sent", "message": "cancel requested"}
        if st:
            if not self.entry_cancellable(o) or not positions.PositionManager.request_cancel(st, reason):
                return None
            filled = st.get("fill") is not None
            self.log(f"{o['index']} {o['strike']}{o['opt']} #{o['id']}: cancel requested ({reason})"
                     + (f"; {st['fill_qty']} filled stay, with the exchange SL." if filled else "."))
            self.notify(f"{o['index']} {o['strike']}{o['opt']}: cancelling the "
                        + ("unfilled rest" if filled else "limit order") + f" ({reason})", "info",
                        f"{o['index']} cancel {o['strike']}{o['opt']}")
            o["detail"] = f"{o.get('detail', '')} | Cancel ({reason}) {_stamp()}".strip(" |")
            self._rewrite_orders_file()
            self.bump("orders", "watch")
            return {"status": "sent", "message": "cancel requested"}
        return None

    # ------------------------------------------------------------------ trailing SL of a placed order
    @staticmethod
    def _trail_json(tr) -> str:
        return json.dumps({"trigger": float(tr["trigger"]), "gap": float(tr["gap"]),
                           "step": float(tr.get("point") or tr.get("step") or 1), "set_at": _stamp(), "high": None,
                           "done": ""})

    @staticmethod
    def app_trail(o):
        """A card's / order row's c_trail (dict) or None (a card's trail, turned into the position plan at ⚡)."""
        try:
            t = json.loads(o.get("c_trail") or "null")
        except (TypeError, ValueError):
            return None
        return t if isinstance(t, dict) and "trigger" in t else None

    def set_order_trail(self, order_id, trail) -> bool:
        """Adds / changes (trail with on=True) or removes the trailing SL of a placed broker position: it moves the
        exchange SL (positions.py); the most recent SL setting wins (decision 36)."""
        o = next((x for x in self.order_log if x["id"] == order_id), None)
        if not o or not self.order_rule_editable(o):
            return False
        if self._later(lambda: self.set_order_trail(order_id, trail), f"#{order_id} trailing SL"):
            return True
        st = self._bk(o)
        if st:                                           # broker position: the most recent SL setting wins (1 Dec)
            on = bool(trail and trail.get("on"))
            plan = st.setdefault("plan", {})
            was_on = bool(plan.get("trail"))
            what = f"{o['index']} {o['strike']}{o['opt']} #{o['id']}"
            note = ""
            if on:
                if not was_on and st.get("fill") is not None:
                    # the trail takes over: the SL rule set before it stops (kept to come back when the trail is
                    # turned off); the exchange SL stays where it is and the trail only raises it
                    plan["sl_prev"] = {"sl": plan.get("sl"), "max_sl": plan.get("max_sl"), "c_sl": o.get("c_sl") or "",
                                       "c_lvl": plan.get("c_lvl"), "c_safe": plan.get("c_safe"),
                                       "c_ref": plan.get("c_ref")}
                    floor = st.get("sl_trg") or positions.sl_trigger(plan, st.get("fill"))
                    plan.update(sl=None, max_sl=None, c_lvl=None, c_ref=False, floor=floor)
                    o["c_sl"] = ""
                    prev = self.sl_rule_text(plan["sl_prev"])
                    note = f"; it replaces the SL ({prev})" if prev else ""
                plan["trail"] = {"trigger": float(trail["trigger"]), "gap": float(trail["gap"]),
                                 "step": float(trail.get("point") or 1)}
                plan["trail_set"] = _stamp()
                self.log(f"{what}: trailing SL set (trigger {trail['trigger']:g}, gap {trail['gap']:g}, point "
                         f"{trail.get('point', 1):g}); it moves the exchange SL{note}.")
            else:
                plan["trail"] = None
                prev = plan.pop("sl_prev", None)
                if prev is not None:                     # back to the SL set before the trail
                    plan.update(sl=prev.get("sl"), max_sl=prev.get("max_sl"), c_lvl=prev.get("c_lvl"),
                                c_safe=prev.get("c_safe"), c_ref=bool(prev.get("c_ref")))
                    o["c_sl"] = prev.get("c_sl") or ""
                plan["floor"] = None
                if was_on and st.get("fill") is not None and (plan.get("sl") or plan.get("max_sl")):
                    positions.PositionManager.reset_sl(st)   # the exchange SL goes back to that SL (may go down)
                back = self.sl_rule_text({"sl": plan.get("sl"), "max_sl": plan.get("max_sl"), "c_sl": o.get("c_sl")})
                self.log(f"{what}: trailing SL removed; " + (f"the SL is {back} again (the exchange SL follows)."
                                                             if back else "the exchange SL stays where it is."))
            self._rewrite_orders_file()
            self.bump("orders", "watch")
            return True
        return False

    def trail_text(self, o) -> str:
        """e.g. "Trail 20/19 (app) · SL 155" for the card / Order Details."""
        st = self._bk(o)
        if st:
            tr = (st.get("plan") or {}).get("trail")
            if not tr:
                return ""
            lvl = positions.trail_level(tr, st.get("fill"), st.get("high"))
            return (f"Trail {tr['trigger']:g}/{tr['gap']:g}" + (f" \u00b7 SL {lvl:g}" if lvl is not None else "")
                    + (f" \u00b7 exchange SL {st['sl_trg']:.2f}" if st.get("sl_trg") is not None else ""))
        return ""

    # ------------------------------------------------------------------ per-order SL / Target (Order Details)
    @staticmethod
    def order_rule_editable(r) -> bool:
        if Engine._bk(None, r):   # broker position: an edit REPLACES its rule (SL: the exchange order is modified)
            return r.get("status") in ("SENT", "DRY RUN") and positions.is_open(r["_bk"]) and \
                not r["_bk"].get("exit_req") and r["_bk"].get("mode") == config.BROKER_MODE
        return False

    @staticmethod
    def order_rule(o, kind):
        """The SL / Target rule an order is watched with now (dict or None): its app rule (c_sl / c_tgt); for a
        broker position also its plan's LTP / POINT rule."""
        rule = exit_rules.parse(o.get("c_" + kind))
        if exit_rules.is_none(rule):
            rule = None
        st = Engine._bk(None, o)
        if rule is None and st and (st.get("plan") or {}).get(kind):
            p = st["plan"][kind]
            return exit_rules.make_rule(kind, p["type"], p["value"], custom=False)
        return rule

    @staticmethod
    def sl_rule_text(prev):
        """'candle 148 (5m close below)' / 'LTP 150' / 'max SL 17 pts' of a saved SL setup, or ''."""
        if not prev:
            return ""
        rule = exit_rules.parse(prev.get("c_sl"))
        if rule:
            return exit_rules.describe(rule)
        sl = prev.get("sl")
        if sl and sl.get("value") is not None:
            return exit_rules.describe(exit_rules.make_rule("sl", sl["type"], sl["value"], custom=False))
        if prev.get("max_sl"):
            return f"max SL {float(prev['max_sl']):g} pts"
        return ""

    def sl_source(self, o):
        """Which SL is in charge of a broker position now (user, 1 Dec: the most recent setting wins):
        {"by": "trail", "since": "14:25:14", "replaced": "148 on 5m candle close below"} or None (the SL rule)."""
        st = self._bk(o)
        plan = (st or {}).get("plan") or {}
        if not st or not plan.get("trail") or st.get("fill") is None or plan.get("sl") or plan.get("max_sl") \
                or exit_rules.parse(o.get("c_sl")):
            return None
        return {"by": "trail", "since": plan.get("trail_set") or "", "replaced": self.sl_rule_text(plan.get("sl_prev"))}

    @staticmethod
    def order_trail(o):
        """Trailing SL of a placed order as {"trigger", "gap", "step"} (its position plan) or None."""
        st = Engine._bk(None, o)
        return (st.get("plan") or {}).get("trail") if st else None

    def set_order_custom(self, row_id, kind, rule):
        """Sets (rule) or clears (None) an order's own SL / Target after it was placed. Watched by the app.
        Broker position (BEP Upstox): the new rule REPLACES the old one (an LTP / POINT SL moves the exchange SL
        order)."""
        r = next((o for o in self.order_log if o["id"] == row_id), None)
        if not r or not self.order_rule_editable(r):
            return False
        if self._later(lambda: self.set_order_custom(row_id, kind, rule), f"#{row_id} {kind.upper()} change"):
            return True
        st = self._bk(r)
        if st:                       # broker position: the new rule REPLACES the old one
            plan = st["plan"]
            if exit_rules.is_none(rule):
                rule = None
            trail_off = ""
            if kind == "sl" and rule and plan.get("trail") and st.get("fill") is not None:
                plan.update(trail=None, floor=None)       # most recent wins (1 Dec): a new SL ends the trail
                plan.pop("sl_prev", None)
                trail_off = "; the trailing SL is switched off (turn it on again to trail from this SL)"
            elif kind == "sl" and not rule:
                plan.pop("sl_prev", None)
            if rule and rule["type"] in ("CANDLE", exit_rules.TOUCH):
                r["c_" + kind] = json.dumps({**rule, "set_at": _stamp()})
                plan[kind] = None
                r.pop("_touchwarn", None)
                if kind == "sl":
                    cfg = config.AUTO_ORDER[r["index"]]
                    # the app exits on the close; the exchange safety SL-M at level - max_sl (user, 3 Dec)
                    ref = bool(exit_rules.ref_of(rule))   # decision 96: level is on another strike
                    plan.update(max_sl=self.candle_safety_pts(cfg), c_lvl=None if ref else float(rule["value"]),
                                c_safe=True, c_ref=ref)
            else:
                r["c_" + kind] = ""
                plan[kind] = {"type": rule["type"], "value": float(rule["value"])} if rule else None
                if kind == "sl":
                    plan["c_lvl"] = None                     # no candle level in charge any more
                    plan["c_ref"] = False
            if kind == "sl":
                positions.PositionManager.reset_sl(st)      # move / place the exchange SL on the next tick
            what = "SL" if kind == "sl" else "Target"
            self.log(f"{r['index']} {r['strike']}{r['opt']} #{r['id']}: {what} "
                     + (f"changed to {exit_rules.describe(rule)}" if rule else "removed")
                     + (" (the exchange SL is moved)" if kind == "sl" and rule and rule["type"] != "CANDLE" else "")
                     + trail_off)
            self._rewrite_orders_file()
            self.bump("orders", "watch")
            return True
        return False


engine = Engine()
