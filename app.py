"""
app.py - NiceGUI screens for the BEP Support monitor (single-page app).

Layout: a fixed header (NIFTY LTP, status, connection, Dry run / LIVE, Pause buttons, theme) and a left navigation
drawer with pages served by ui.sub_pages (no full page reloads):
  Dashboard . BEP Support . Black-Scholes (Strike calculator) . Order Management (group: Pair & \u2b50 . Manual Entry) . Order Details
  . Setup (once a day) . Logs
All trading logic runs once in the background engine (engine.py); pages only read its state and redraw when the
matching version number changes.
"""
import json
import os
import time
import weakref
from datetime import datetime, timedelta

from fastapi import Request
from fastapi.responses import RedirectResponse
from nicegui import app, background_tasks, run, ui
from starlette.middleware.base import BaseHTTPMiddleware

import auth
import bep
import brokers
from brokers import base as bk
import bs_pages
import common_float
import common_pages
import level_pages
import gift_pages
import near_bep
import near_float
import sniper_float
import meeting
import meeting_float
import sr_float
import sr_levels
import meeting_chart
import support_chart
import ticker
import page_memory
import pnl_pages
import config
import exit_rules
import export_utils
import market_utils
import positions
import settings_store
import themes
import trade_tracker
from common_watch import CommonWatch
from engine import engine

BOARD_COLUMNS = [
    {"name": "strike", "label": "Strike", "field": "strike", "align": "left"},
    {"name": "ltp", "label": "LTP", "field": "ltp", "align": "right"},
    {"name": "bep", "label": "BEP", "field": "bep", "align": "right"},
    {"name": "time", "label": "Time", "field": "time", "align": "right"},
    {"name": "tf", "label": "TF", "field": "tf", "align": "right"},
]
ORDER_COLUMNS = [
    {"name": "time", "label": "Time", "field": "time", "align": "left"},
    {"name": "index", "label": "Index", "field": "index", "align": "left"},
    {"name": "opt", "label": "Type", "field": "opt", "align": "left"},
    {"name": "strike", "label": "Strike", "field": "strike", "align": "left"},
    {"name": "kind", "label": "Order", "field": "kind", "align": "left"},
    {"name": "bep", "label": "BEP", "field": "bep", "align": "left"},
    {"name": "ltp", "label": "Signal LTP", "field": "ltp", "align": "left"},
    {"name": "entry", "label": "Entry", "field": "entry", "align": "left"},
    {"name": "exit", "label": "Exit", "field": "exit", "align": "left"},
    {"name": "ltp_live", "label": "LTP", "field": "ltp_live", "align": "left"},
    {"name": "points", "label": "Captured Points", "field": "points", "align": "left"},
    {"name": "pnl", "label": "P&L ₹", "field": "pnl", "align": "left"},
    {"name": "status", "label": "Status", "field": "status", "align": "left"},
    {"name": "rules", "label": "SL / Target", "field": "rules_text", "align": "left"},
    {"name": "action", "label": "Action", "field": "sq_text", "align": "left"},
]
# The Detail text is not a table column (user, 1 Dec: the Log has it): an ⓘ next to the order name shows it, and
# the CSV / XLSX downloads keep it as a column.
ORDER_EXPORT_COLUMNS = [(c["field"], c["label"]) for c in ORDER_COLUMNS if c["name"] != "action"] + \
    [("detail", "Detail"), ("sq", "Square-off"), ("payload", "JSON")]
BEP_EXPORT_COLUMNS = [
    ("index", "Index"), ("opt", "Type"), ("strike", "Strike"), ("first", "First of day"),
    ("bep", "BEP"), ("time", "Support time"), ("tf", "Timeframe"), ("setup", "Setup"), ("fail_level", "Fail level"),
    ("status", "Status"), ("fail_time", "Failed at"), ("fail_close", "Fail close"), ("ltp", "LTP"),
]
CROSS_EXPORT_COLUMNS = [
    ("index", "Index"), ("time", "Signal candle"), ("direction", "Signal"), ("nifty", "NIFTY close"),
    ("atm", "ATM"), ("up_leg", "Buy leg (closed above BEP)"), ("up_bep", "Buy leg BEP"), ("up_close", "Buy leg close"),
    ("dn_leg", "Opponent (closed below BEP)"), ("dn_bep", "Opponent BEP"), ("dn_close", "Opponent close"),
    ("best_up", "Buy leg best move (pts)"), ("status", "Status"), ("fail_why", "Failed because"), ("also", "Also"),
]
CROSS_COLUMNS = [
    {"name": "time", "label": "Candle", "field": "time", "align": "left"},
    {"name": "dir", "label": "Signal", "field": "dir", "align": "left"},
    {"name": "atm", "label": "NIFTY · ATM", "field": "atm", "align": "left"},
    {"name": "up", "label": "Buy leg (closed above BEP)", "field": "up", "align": "left"},
    {"name": "dn", "label": "Opponent (closed below BEP)", "field": "dn", "align": "left"},
    {"name": "ltp", "label": "LTP buy · opponent", "field": "ltp", "align": "right"},
    {"name": "pts", "label": "Buy leg pts since", "field": "pts", "align": "right"},
    {"name": "best", "label": "Buy leg best", "field": "best", "align": "right"},
    {"name": "status", "label": "Status", "field": "status", "align": "left"},
    {"name": "also", "label": "Also", "field": "also", "align": "left"},
]
CROSS_HELD = ("rgba(34,197,94,0.14)", "var(--bep-pos)")      # colours by theme (themes.py)
SUPPORT_HELD = ("", "")                                   # default table colours (white text in dark mode)
SUPPORT_RED = ("rgba(239,68,68,0.16)", "var(--bep-neg)")

OM_ROOT = "/order-management"
# Order Management sub-pages: (path, icon, label, row kind). Add a tuple here (and a page builder) for a new one.
OM_SUB = [
    (OM_ROOT + "/pair-star", "compare_arrows", "Pair & \u2b50", "pairstar"),   # Pair, BEP cross and \u2b50 cards
    (OM_ROOT + "/manual-entry", "edit_note", "Manual Entry", "manual"),
]
SUPPORT_ROOT = "/support"
# BEP Support sub-pages: (path, icon, label, badge key).
SUPPORT_SUB = [
    (SUPPORT_ROOT + "/board", "stacked_line_chart", "Support board", "board"),
    (SUPPORT_ROOT + "/pair-cross", "call_split", "BEP Pair cross", "cross"),
    (SUPPORT_ROOT + "/near-bep", "my_location", "Near BEP", "near"),
    (SUPPORT_ROOT + "/meeting", "swap_calls", "CE / PE meeting", None),    # meeting.py (decision 99)
]
BS_ROOT = "/black-scholes"
# Black-Scholes sub-pages (read-only calculator, bs_pages.py): (path, icon, label, badge key; None = no badge).
BS_SUB = [
    (BS_ROOT + "/strike", "calculate", "Strike calculator", None),
    (common_pages.PATH, "join_inner", "Common price", None),     # CE = PE price per strike (common_pages.py)
    (level_pages.PATH, "horizontal_rule", "Levels", None),        # Level → CE / PE (level_pages.py, decision 81)
]
NAV = [
    ("/", "space_dashboard", "Dashboard"),
    (SUPPORT_ROOT, "stacked_line_chart", "Strike Signals"),    # expandable group of SUPPORT_SUB
    (BS_ROOT, "functions", "Black-Scholes"),                # expandable group of BS_SUB
    (gift_pages.PATH, "public", "GIFT → NIFTY"),            # GIFT level <-> NIFTY level (gift_pages.py)
    (OM_ROOT, "tune", "Order Management"),             # expandable group of OM_SUB
    ("/order-details", "receipt_long", "Order Details"),
    ("/setup", "settings", "Setup"),
    ("/logs", "article", "Logs"),
]
ORDER_DONE = ("SENT", "DRY RUN", "sending")

CSS = """
<style>
  body.body--dark { background: #0b1220; }
  .bep-logo { width: 28px; height: 28px; object-fit: contain; flex: none; }
  .body--dark .bep-logo { filter: invert(1); }
  .body--dark .q-drawer { background: #0f172a; }
  .body--dark .q-card { background: #111a2e; border: 1px solid #1e293b; }
  .body--dark .q-table__card { background: #111a2e; }
  .q-card { border-radius: 12px; }
  .nav-item { border-radius: 8px; margin: 2px 8px; }
  /* alerts (PR #36): small toasts top-right, below the header */
  .q-notifications__list--top.items-end { top: 60px; }
  .om-trig { border: 2px solid #22c55e !important; background: rgba(34,197,94,0.13) !important;
             animation: om-glow 1.6s ease-in-out infinite; }
  @keyframes om-glow { 0%, 100% { box-shadow: 0 0 0 0 rgba(34,197,94,0); }
                       50% { box-shadow: 0 0 16px 4px rgba(34,197,94,0.75); } }
  .om-fail { border: 2px solid #b91c1c !important; }
  /* narrow window: tighter header, then only the logo, so every icon stays on screen (decision 123) */
  @media (min-width: 600px) and (max-width: 1365px) { .bep-hrow { gap: 6px; } }
  @media (min-width: 600px) and (max-width: 1100px) { .bep-hname { display: none; } }
  .bep-toast { max-width: 360px; min-width: 0; font-size: 13px; white-space: pre-line; padding: 4px 10px; }
  .bep-toast .q-notification__actions .q-btn { color: #fff !important; min-height: 0; padding: 0 4px; }
  .nav-sub { margin-left: 24px; min-height: 36px; white-space: nowrap; }
  .stat-label { font-size: 12px; opacity: .65; text-transform: uppercase; letter-spacing: .04em; }
  .stat-value { font-size: 22px; font-weight: 700; }
  .mono { font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; }
</style>
"""


def when_changed(keys, fn, interval: float = 1.0):
    """Calls fn() now and again whenever one of the engine's version counters in `keys` changes."""
    last = {"v": None}

    def tick():
        v = tuple(engine.versions[k] for k in keys)
        if v != last["v"]:
            last["v"] = v
            fn()
    ui.timer(interval, tick)


AUTO_TIP = (f"Auto order. 09:15 rule (from the legs' 09:15 open): a leg that OPENED above its price is ordered at its "
            f"first timeframe close above, when the LTP is within the Setup max ('09:15 Pair Auto order: max points') of the price; further above "
            f"it waits up to {config.PAIR_OPEN_WAIT_MIN} min for the LTP to come within it. Both opened below: the "
            f"first leg whose timeframe candle closes above by {config.PAIR_OPEN_B_END[:5]} (LTP within the max). "
            f"Both opened above: no 09:15 order. After {config.PAIR_AUTO_TO[:5]} until the exit time: the normal Pair rule "
            f"(opponent below price - buffer) places the order by itself. No \u26a1, no popups.")


def om_rows(kind, name=None):
    """Order Management rows of one kind ("pair" / "star" / "manual"; "pairstar" = Pair + ⭐) for one index, or for
    every index with cards (NIFTY + the Manual-Entry-only SENSEX, decision 75)."""
    out = []
    for n in ([name] if name else engine.card_indexes()):
        for r in engine.watches[n].rows:
            src = r.get("source")
            k = src if src in ("pair", "star", "manual") else "same"
            if k == kind or (kind == "pairstar" and k in ("pair", "star")):
                out.append(r)
    return out


def card_title(text, icon=None):
    with ui.row().classes("items-center gap-2"):
        if icon:
            ui.icon(icon).classes("text-xl text-blue-5")
        ui.label(text).classes("text-md font-bold sec-title")


def setup_section(title, icon=None, classes="flex-1 min-w-[320px]"):
    """A bordered Setup section with a title row; use as `with setup_section(...):`."""
    card = ui.card().props("flat bordered").classes(f"{classes} gap-2")
    with card:
        card_title(title, icon)
    return card


# ====================================================================== themes (user, 2 Dec: themes.py)
# (before the catch-all page route, else "/{_:path}" answers /static/...)
app.add_static_files("/static", os.path.join(os.path.dirname(os.path.abspath(__file__)), "static"))   # themes font
_DARK_MODE = weakref.WeakValueDictionary()             # client id -> its ui.dark_mode element


def theme_name() -> str:
    """This browser's theme (Setup › Appearance; Dark until chosen)."""
    return themes.normal(app.storage.user.get("theme"))


def apply_theme(name):
    """Show `name` in this tab and remember it for this browser (the light / dark button and Setup)."""
    name = themes.normal(name)
    app.storage.user["theme"] = name
    if not themes.is_dark(name):
        app.storage.user["light_theme"] = name
    cid = ui.context.client.id
    dm = _DARK_MODE.get(cid)
    if dm is None:
        dm = ui.dark_mode(themes.is_dark(name))
        _DARK_MODE[cid] = dm
    else:
        dm.set_value(themes.is_dark(name))
    ui.query("body").classes(remove=themes.ALL_BODY_CLASSES, add=themes.body_classes(name))
    return name


# ====================================================================== login (PR 5)
def logged_in() -> bool:
    """True when no password is set, or this browser logged in (with the current password) within 30 days."""
    if not auth.enabled():
        return True
    u = app.storage.user
    return u.get("auth_until", 0) > time.time() and u.get("auth_epoch") == auth.epoch()


class AuthMiddleware(BaseHTTPMiddleware):
    """Every page except /login needs the login once a password is set (auth.py). NiceGUI's own files and its
    websocket (/_nicegui...) stay open, as in NiceGUI's authentication example."""
    async def dispatch(self, request: Request, call_next):
        path = request.url.path
        if not path.startswith("/_nicegui") and path != "/login" and not logged_in():
            return RedirectResponse("/login")
        return await call_next(request)


app.add_middleware(AuthMiddleware)


@ui.page("/login")
def login_page():
    if logged_in():
        ui.navigate.to("/")
        return
    ui.add_head_html(themes.css() + "<style>.bep-logo{width:28px;height:28px;object-fit:contain;flex:none}"
                     ".body--dark .bep-logo{filter:invert(1)}</style>")
    apply_theme(theme_name())
    client_ip = ui.context.client.request.client.host if ui.context.client.request.client else ""

    def try_login():
        ok, msg = auth.check(pw.value, client_ip)
        if ok:
            app.storage.user.update(auth_until=time.time() + auth.REMEMBER_DAYS * 86400, auth_epoch=auth.epoch())
            engine.log(f"Login from {client_ip or 'a browser'}.")
            ui.navigate.to("/")
        else:
            engine.log(f"Login failed from {client_ip or 'a browser'}: {msg}")
            err.set_text(msg)
            pw.set_value("")
    with ui.card().classes("absolute-center w-80 gap-3"):
        with ui.row().classes("items-center gap-2 no-wrap"):
            ui.image("/static/logo.png").classes("bep-logo")
            ui.label(config.APP_NAME).classes("text-xl font-bold")
        pw = ui.input("Password", password=True, password_toggle_button=True).classes("w-full") \
            .on("keydown.enter", try_login)
        err = ui.label("").classes("text-sm text-red-5")
        ui.button("Log in", icon="login", on_click=try_login).classes("w-full")
        ui.label(f"This browser stays logged in for {auth.REMEMBER_DAYS} days.").classes("text-xs opacity-60")


def logout():
    app.storage.user.pop("auth_until", None)
    ui.navigate.to("/login")


# Enter in a dialog presses its default button (user, 17 Dec). The default is the button made with enter_btn().
# Not for a multi-line box, a dropdown or a focused button; a held key (repeat) never fires twice.
# The Live-switch dialogs (Yes, live / Yes, start in Live / Place live order) have no default: click only.
ENTER_JS = """<script>
document.addEventListener('keydown', function (e) {
  if (e.key !== 'Enter' || e.repeat || e.isComposing || e.shiftKey || e.ctrlKey || e.altKey || e.metaKey) return;
  const t = e.target;
  if (!t || !t.closest) return;
  if (t.closest('textarea, button, a, .q-select, .q-menu, [role=listbox], [contenteditable=true]')) return;
  const dlgs = document.querySelectorAll('.q-dialog');
  if (!dlgs.length) return;
  const top = dlgs[dlgs.length - 1];
  if (!top.contains(t) && t !== document.body) return;
  const btn = top.querySelector('button.enter-default:not([disabled]):not(.disabled)');
  if (!btn) return;
  e.preventDefault();
  btn.click();
}, true);
</script>"""


def enter_btn(*args, **kwargs):
    """A dialog's default button: Enter presses it (ENTER_JS)."""
    return ui.button(*args, **kwargs).classes("enter-default")


# Header clock (user, 1 Dec): the app server's IST time, ticking in the browser and re-synced from the server
# every minute (CLOCK_SYNC_SECONDS), so a device whose clock is off still shows the server's time.
CLOCK_SYNC_SECONDS = 60
CLOCK_JS = """<script>
window.bepClock = window.bepClock || {off: 0, t: null,
  sync(ms) { this.off = ms - Date.now(); if (!this.t) { this.t = setInterval(() => this.draw(), 200); } this.draw(); },
  draw() {
    const el = document.getElementById('bep-clock'); if (!el) return;
    const d = new Date(Date.now() + this.off + 19800000), p = n => String(n).padStart(2, '0');
    const h = p(d.getUTCHours()) + ':' + p(d.getUTCMinutes()) + ':<b>' + p(d.getUTCSeconds()) + '</b>';
    if (el.innerHTML !== h) el.innerHTML = h;
    this.bars(d, p);
  },
  bars(d, p) {   // Order Management cards: countdown to the bar close (bars from 09:15, last close 15:30)
    const now = d.getUTCHours() * 3600 + d.getUTCMinutes() * 60 + d.getUTCSeconds(), open = 33300, last = 55800;
    document.querySelectorAll('.bep-bar').forEach(b => {
      const tf = parseInt(b.dataset.tf || '0'); let t = '', warn = false;
      if (tf > 0 && now >= open && now < last) {
        const end = Math.min(open + (Math.floor((now - open) / tf) + 1) * tf, last), left = end - now;
        const name = tf % 60 ? tf + 's' : (tf / 60) + 'm';
        t = '\u23f1 ' + name + ' bar closes in ' + p(Math.floor(left / 60)) + ':' + p(left % 60)
          + ' (' + p(Math.floor(end / 3600)) + ':' + p(Math.floor(end / 60) % 60) + (end % 60 ? ':' + p(end % 60) : '') + ')';
        warn = left <= 30;
      }
      if (b.textContent !== t) b.textContent = t;
      b.style.display = t ? '' : 'none';
      b.style.color = warn ? 'var(--bep-warn)' : 'var(--bep-muted)';
    });
  }};
</script>"""


def clock_sync_js(now_ms=None) -> str:
    return f"window.bepClock && window.bepClock.sync({int(now_ms if now_ms is not None else time.time() * 1000)})"


def clock_tip(now=None) -> str:
    now = now or datetime.now(market_utils.IST)
    return (f"{now.strftime('%a %d %b %Y')} · IST (app server time) · market "
            + ("open" if market_utils.is_market_open(now) else "closed"))


# ====================================================================== shell: header + navigation
def ticker_entries():
    """The header ticker's entries now (ticker.py): NIFTY, GIFT NIFTY + gap, then Setup › Ticker items."""
    names = engine.active()
    n = names[0] if names else None
    q = getattr(engine, "ticker_quotes", {})
    nq = q.get(config.INDEXES[n]["index_key"]) if n else None          # 5 s quote, else the scan's LTP
    n_ltp = (nq or {}).get("ltp", engine.ltp.get(n) if n else None)
    n_chg = (nq or {}).get("net_change") if nq else (engine.index_change(n) or (None,))[0] if n else None
    g = engine.gift
    gch = g.change()
    return ticker.entries(n_ltp, n_chg, g.ltp, gch[0] if gch else None, g.gap(n_ltp) if n_ltp else None,
                          config.TICKER_ITEMS, q)


def ticker_bar():
    """The ticker row under the header (user, 2 Dec, like Dext T3): scrolling; ‖ pause, ⚙ Setup › Ticker,
    ✕ hide in this browser (Setup › Ticker shows it again)."""
    row = ui.element("div").classes("bep-ticker")
    with row:
        ui.html('<div class="bep-tick-view"><div id="bep-tick-track" class="bep-tick-track"></div></div>',
                sanitize=False).classes("min-w-0").style("flex:1;min-width:0")
        st = {"paused": False, "html": None}

        def pause():
            st["paused"] = not st["paused"]
            ui.run_javascript(f"window.bepTickerPause({'true' if st['paused'] else 'false'})")
            pbtn.props("icon=" + ("play_arrow" if st["paused"] else "pause"))
        pbtn = ui.button(icon="pause", on_click=pause, color=None).props("flat round dense size=sm") \
            .tooltip("Pause / play the scrolling")
        ui.button(icon="settings", on_click=lambda: ui.navigate.to("/setup#ticker"), color=None) \
            .props("flat round dense size=sm").tooltip("Add / remove ticker items (Setup › Ticker)")

        def hide():
            app.storage.user["ticker_hidden"] = True
            row.set_visibility(False)
            ui.notify("Ticker hidden in this browser: Setup › Ticker shows it again.")
        ui.button(icon="close", on_click=hide, color=None).props("flat round dense size=sm") \
            .tooltip("Hide the ticker in this browser")

    def push():
        if not row.visible:
            return
        h = ticker.html_of(ticker_entries())
        if h != st["html"]:
            st["html"] = h
            ui.run_javascript(f"window.bepTicker({json.dumps(h)})")
    row.set_visibility(not app.storage.user.get("ticker_hidden"))
    ui.timer(2.0, push)
    ui.timer(0.3, push, once=True)
    return row


@ui.page("/")
@ui.page("/{_:path}")
def root():
    ui.add_head_html(CSS + themes.css() + CLOCK_JS + ENTER_JS + near_float.CSS + common_float.CSS + ticker.CSS)
    ui.colors(primary="#3b82f6")                         # the themes set --q-primary on <body> (themes.py)
    apply_theme(theme_name())
    ui.run_javascript('if (Notification.permission === "default") { Notification.requestPermission(); }')
    nav_items = {}
    nav_state = {"path": None}
    groups = {}                                          # root path -> its ui.expansion

    def set_active(path):
        nav_state["path"] = path
        for p, item in nav_items.items():
            item.classes(remove="nav-active")
            if p == path:
                item.classes(add="nav-active")
        for root_path, exp in groups.items():
            inside = path.startswith(root_path)
            if inside and not exp.value:
                exp.set_value(True)
            exp.props("header-class=" + ("nav-group-active" if inside else '""'))

    with ui.header().classes("no-wrap p-0 bep-header"), ui.column().classes("w-full gap-0"):
      with ui.row().classes("w-full items-center no-wrap gap-3 px-4 py-1 bep-hrow"):
        ui.button(icon="menu", on_click=lambda: drawer.toggle(), color=None).props("flat round dense")
        ui.image("/static/logo.png").classes("bep-logo")      # the user's logo (static/logo.png, 2 Dec)
        ui.label(config.APP_NAME).classes("text-lg font-bold tracking-wide whitespace-nowrap bep-hname")
        with ui.row().classes("items-center no-wrap bep-hchip rounded px-2 py-1") as clock_chip:
            ui.html('<span id="bep-clock" class="text-sm tabular-nums">--:--:--</span>', sanitize=False)
            clock_tt = ui.tooltip("")
        # market open / closed (user, 2 Dec: a tick or a cross; the hours and the app status in the tooltip)
        with ui.badge("").props("rounded").classes("text-sm px-2 py-1") as market_badge:
            market_tip = ui.tooltip("")
        # P&L chips (decision 118): today's total + the open trades, fixed widths so growing numbers never shift
        # the bar; one 👁 shared with the Dashboard P&L card
        with ui.row().classes("items-center no-wrap gap-2 gt-xs"):
            with ui.row().classes("items-center no-wrap gap-1 bep-hchip rounded px-2 py-1"):
                pl_day_tag = ui.label("Today").classes("text-xs opacity-70 whitespace-nowrap").style("min-width:62px")
                pl_day = ui.label("--").classes("text-sm font-bold tabular-nums text-right whitespace-nowrap") \
                    .style("min-width:104px")
                pl_day_tip = ui.tooltip("").classes("whitespace-pre-line")
            with ui.row().classes("items-center no-wrap gap-1 bep-hchip rounded px-2 py-1") as pl_open_chip:
                pl_open_tag = ui.label("Open").classes("text-xs opacity-70 whitespace-nowrap").style("min-width:92px")
                pl_open = ui.label("--").classes("text-sm font-bold tabular-nums text-right whitespace-nowrap") \
                    .style("min-width:104px")
                pl_open_tip = ui.tooltip("").classes("whitespace-pre-line")
            with ui.button(icon="visibility", on_click=lambda: toggle_pnl_hidden(), color=None) \
                    .props("flat round dense size=sm") as pl_eye:
                pl_eye_tip = ui.tooltip("Hide the P&L amounts")
        # shortcut to the Manual Entry page from any page (decision 123), same icon as in the left nav
        ui.button(icon="edit_note", on_click=lambda: ui.navigate.to(OM_ROOT + "/manual-entry"), color=None) \
            .props("flat round dense aria-label='Open Manual Entry'").tooltip("Open Manual Entry")
        ui.space()
        with ui.icon("circle").classes("text-sm") as conn_dot:      # Upstox: green / red light, name in the tooltip
            conn_tip = ui.tooltip("")
        with ui.icon("bolt").classes("text-lg") as feed_dot:        # live feed
            feed_tip = ui.tooltip("")
        mode_badge = ui.badge("").props("rounded")
        app_sl_badge = ui.badge("").props("rounded color=red-9").classes("text-sm px-2 py-1")
        app_sl_badge.tooltip("Limit / Stop-limit entries waiting at the exchange (nothing filled yet)")
        other_badge = ui.badge("").props("rounded color=red-9").classes("text-sm px-2 py-1 cursor-pointer")
        other_badge.tooltip("Positions placed in another order mode are not managed now (no trailing, target or "
                            "exit-time exit; only their exchange SL). Switch the mode on Setup › Broker orders.")
        other_badge.on("click", lambda: ui.navigate.to("/setup"))
        loss_badge = ui.badge("").props("rounded color=red-9").classes("text-sm px-2 py-1")
        loss_badge.tooltip("Max loss per day (this mode's orders, closed + open P&L): new orders ask first; an "
                           "order nobody clicks is not placed; open positions are left alone")
        trades_badge = ui.badge("").props("rounded color=amber-9").classes("text-sm px-2 py-1")
        trades_badge.tooltip("Max trades/day reached (Setup › Trading): new orders ask first; an order nobody "
                             "clicks is not placed")
        with ui.button(on_click=engine.toggle_alerts, color=None).props("flat round dense") as alert_btn:
            alert_tip = ui.tooltip("")
        if auth.enabled():
            ui.button(icon="logout", on_click=logout, color=None).props("flat round dense").tooltip("Log out")
        ui.button(icon="my_location", on_click=lambda: float_toggle(), color=None) \
            .props("flat round dense").tooltip("Near BEP mini panel (open / close): floats above every page")
        ui.button(icon="join_inner", on_click=lambda: common_float_toggle(), color=None) \
            .props("flat round dense").tooltip("Near common price panel (open / close): legs near their common "
                                               "price at each 5-min close; opens by itself only with Near alerts ON")
        ui.button(icon="gps_fixed", on_click=lambda: sniper_float_toggle(), color=None) \
            .props("flat round dense").tooltip("Sniper Levels panel (open / close): CE / PE nearest their strike's "
                                               "Sniper Level = (PDC of the CE 2 strikes above + PDC of the PE 2 "
                                               "strikes below) / 2")
        ui.button(icon="handshake", on_click=lambda: meeting_float_toggle(), color=None) \
            .props("flat round dense").tooltip("Recent meetings panel (open / close): CE / PE meetings of the last "
                                               "5 minutes (box in the panel) at ATM -1 / ATM / ATM +1")
        ui.button(icon="height", on_click=lambda: sr_float_toggle(), color=None) \
            .props("flat round dense").tooltip("Support / resistance panel (open / close): option-price levels of ATM -1 / "
                                               "ATM / ATM +1 where the price turned back at least twice today")
        ui.button(icon="contrast", on_click=lambda: apply_theme(
            themes.toggled(theme_name(), app.storage.user.get("light_theme"))), color=None).props("flat round dense") \
            .tooltip("Light / dark (the light theme is chosen on Setup › Appearance)")
      ticker_bar()                                                 # the scrolling ticker (ticker.py)

    clock_state = {"synced": 0.0}
    ui.run_javascript(clock_sync_js())

    def refresh_header():
        if time.time() - clock_state["synced"] >= CLOCK_SYNC_SECONDS:
            clock_state["synced"] = time.time()
            ui.run_javascript(clock_sync_js())
        now_ist = datetime.now(market_utils.IST)
        is_open = market_utils.is_market_open(now_ist)
        clock_chip.classes(remove="bep-hchip bep-hchip-open", add="bep-hchip-open" if is_open else "bep-hchip")
        clock_tt.set_text(clock_tip(now_ist))
        names = engine.active()
        market_badge.set_text("✓ Open" if is_open else "✗ Closed")
        market_badge.props("color=" + ("green-8" if is_open else "red-8"))
        market_tip.set_text(f"Market {'open' if is_open else 'closed'} (Mon–Fri {config.MARKET_OPEN}–"
                            f"{config.MARKET_CLOSE} IST) · {engine.status}")
        conn_dot.classes(remove="text-green-5 text-red-5", add="text-green-5" if engine.connected else "text-red-5")
        conn_tip.set_text(f"Upstox connected · {engine.user_name}" if engine.connected else
                          "Upstox not connected: enter today's token on Setup")
        f = engine.feed                                              # Upstox WebSocket feed (market_feed.py)
        feed_dot.set_visibility(engine.connected and config.FEED_ENABLED)
        feed_dot.classes(remove="text-teal-5 text-grey-6", add="text-teal-5" if f.live() else "text-grey-6")
        feed_tip.set_text(("FEED ✓ " if f.live() else "FEED ✗ ") + ("Live feed: option LTPs pushed by Upstox; candle SL / Target decided about "
                           f"{config.FEED_CLOSE_GRACE_SEC:g} s after the close. " if f.live() else
                           "Live feed off: option LTPs from the 2 s Upstox call; candle SL / Target wait for "
                           f"Upstox's candle (~15 s). Runs on trading days {config.FEED_FROM}-{config.FEED_TO}. ")
                          + f"Status: {f.status_text()}"
                          + (f" · last LTPs from {engine.ltp_source}" if engine.ltp_source else ""))
        if config.AUTO_ORDER_PAUSED:
            mode_badge.set_text("ALGO PAUSED")
            mode_badge.props("color=grey-7")
        else:
            mode_badge.set_text({"dry": "DRY RUN", "sandbox": "SANDBOX", "live": "LIVE"}[config.BROKER_MODE])
            mode_badge.props("color=" + {"dry": "orange-8", "sandbox": "purple-6", "live": "red"}[config.BROKER_MODE])
        la = engine.limit_active()
        app_sl_badge.set_text(f"LIMIT OPEN ({la['waiting']})")
        app_sl_badge.set_visibility(bool(la["waiting"]))
        om = {m: n for m, n in engine.other_mode_open().items() if m != "dry"}
        other_badge.set_text(", ".join(f"{n} {brokers.MODE_LABELS.get(m, m).upper()}" for m, n in om.items())
                             + " NOT MANAGED · switch to " + "/".join(brokers.MODE_LABELS.get(m, m) for m in om))
        other_badge.set_visibility(bool(om))
        ml = engine.max_loss_state(names[0] if names else None)
        loss_badge.set_text(f"MAX LOSS ({brokers.MODE_LABELS.get(ml['mode'], ml['mode']).upper()}) "
                            f"₹{ml['loss']:,.0f} / {ml['limit']:,.0f}")
        loss_badge.set_visibility(ml["hit"])
        tr = engine.trades_state()
        trades_badge.set_text(f"TRADES {tr['count']}/{tr['limit']}")
        trades_badge.set_visibility(tr["hit"])
        alert_btn.props("icon=" + ("notifications_off color=red" if config.ALERTS_PAUSED else "notifications"))
        alert_tip.set_text("Alerts PAUSED: click to resume" if config.ALERTS_PAUSED else
                           "Pause alerts (toasts / notifications)")

    def toggle_pnl_hidden():                                       # the Dashboard P&L card's hide setting
        h = dict(app.storage.user.get("dash_hide") or {})
        h["pnl"] = not h.get("pnl")
        app.storage.user["dash_hide"] = h
        refresh_pnl_chips()

    def refresh_pnl_chips():
        hid = bool((app.storage.user.get("dash_hide") or {}).get("pnl"))
        hp = engine.header_pnl()
        tag = {"dry": "DRY ", "sandbox": "SBX "}.get(hp["mode"], "")
        pl_day_tag.set_text(tag + "Today")
        pl_day_tag.classes(remove="text-orange-8 text-purple-6", add={"dry": "text-orange-8",
                                                                   "sandbox": "text-purple-6"}.get(hp["mode"], ""))
        trades = hp["trades"]
        pl_open_chip.set_visibility(bool(trades))
        pl_open_tag.set_text(trades[0][0] if len(trades) == 1 else f"Open ({len(trades)})")
        for lbl, v in ((pl_day, hp["total"]), (pl_open, hp["open"])):
            colour = "" if hid else ("text-green-8" if v >= 0 else "text-red-7")
            lbl.classes(remove="text-green-8 text-red-7", add=colour)
            lbl.set_text("••••••" if hid else rupee(v))
        pl_day_tip.set_text("Hidden · 👁 to show" if hid else
                            f"Today's P&L, {brokers.MODE_LABELS.get(hp['mode'], hp['mode'])} orders: booked + open, "
                            "before charges" + (" (Upstox account figure)" if hp["mode"] == "live" else ""))
        pl_open_tip.set_text("Hidden · 👁 to show" if hid else
                             "\n".join(f"{n}: {rupee(v)}" for n, v in trades) or "No open trade")
        pl_eye.props(f"icon={'visibility_off' if hid else 'visibility'}")
        pl_eye_tip.set_text("Show the P&L amounts" if hid else "Hide the P&L amounts")

    ui.timer(1.0, refresh_header)
    ui.timer(1.0, refresh_pnl_chips)

    with ui.left_drawer(value=True, bordered=True).props("width=270").classes("pt-4") as drawer:
        om_badges, support_badges = {}, {}
        group_subs = {OM_ROOT: (OM_SUB, om_badges), SUPPORT_ROOT: (SUPPORT_SUB, support_badges), BS_ROOT: (BS_SUB, {})}
        for path, icon, label in NAV:
            if path in group_subs:
                subs, badges = group_subs[path]
                exp = ui.expansion(label, icon=icon).classes("nav-item").props("dense-toggle")
                groups[path] = exp

                def opened(ev, root_path=path, first=subs[0][0]):   # opening a group goes to its first sub-page
                    if ev.value and not (nav_state["path"] or "").startswith(root_path):
                        ui.navigate.to(first)
                exp.on_value_change(opened)
                with exp:
                    for sub_path, sub_icon, sub_label, kind in subs:
                        with ui.item(on_click=lambda p=sub_path: ui.navigate.to(p)) \
                                .classes("nav-item nav-sub cursor-pointer") as item:
                            with ui.item_section().props("avatar").classes("min-w-0 pr-2"):
                                ui.icon(sub_icon).classes("text-lg")
                            with ui.item_section():
                                ui.label(sub_label).classes("text-sm")
                            if kind:
                                with ui.item_section().props("side"):
                                    badges[kind] = ui.badge("0").props("rounded color=grey-7")
                        nav_items[sub_path] = item
                continue
            with ui.item(on_click=lambda p=path: ui.navigate.to(p)).classes("nav-item cursor-pointer") as item:
                with ui.item_section().props("avatar"):
                    ui.icon(icon)
                with ui.item_section():
                    ui.label(label)
            nav_items[path] = item
        ui.separator().classes("my-3")
        ui.label("Setup is needed once a day; it is saved for the next start.").classes("text-xs opacity-60 px-4")

    # alerts: every open tab shows each new engine event once (toast + browser notification)
    seen = {"seq": engine.event_seq}

    def pump_events():
        for seq, e in engine.events:
            if seq <= seen["seq"]:
                continue
            seen["seq"] = seq
            ui.notify(e["msg"], type=e["type"], position="top-right", timeout=8000,
                      close_button="✕", classes="bep-toast")
            if e.get("title"):
                ui.run_javascript(f'if (Notification.permission === "granted") '
                                  f'{{ new Notification({json.dumps(e["title"])}, {{ body: {json.dumps(e["msg"])} }}); }}')

    ui.timer(0.5, pump_events)

    om_tips = {}

    def refresh_om_badges():
        """Order Management nav badges (user, 8 Dec): only the CURRENT cards (the main list: not completed, expired
        or failed); green when one is TRIGGERED and waiting for \u26a1; hover = the full breakdown."""
        for kind, badge in om_badges.items():
            c = om_counts(om_rows(kind))
            text = str(c["current"])
            if badge.text != text:
                badge.set_text(text)
            badge.props("color=" + ("green-7" if c["ready"] else "grey-7"))
            badge.classes(replace="" if c["current"] else "opacity-50")
            tip = (f"{c['current']} current \u00b7 {c['ready']} waiting for \u26a1 \u00b7 {c['done']} completed \u00b7 "
                   f"{c['expired']} expired \u00b7 {c['failed']} failed")
            if kind not in om_tips:
                with badge:
                    om_tips[kind] = ui.tooltip(tip)
            elif om_tips[kind].text != tip:
                om_tips[kind].set_text(tip)
    ui.timer(1.0, refresh_om_badges)

    def refresh_support_badges():
        """Support board: rows today. BEP Pair cross: signals today; green while one is being watched."""
        mons = [engine.view_monitor(n) for n in engine.active()]
        support_badges["board"].set_text(str(sum(len(m.support["CE"]) + len(m.support["PE"]) for m in mons)))
        rows = [r for m in mons for r in m.cross.rows]
        support_badges["cross"].set_text(str(len(rows)))
        support_badges["cross"].props("color=" + ("green-7" if any(r["status"] == "watching" for r in rows)
                                                  else "grey-7"))
        near = sum(1 for n in engine.active() for r in (engine.near.get(n) or {}).get("rows", [])
                   if r.get("diff") is not None and abs(r["diff"]) <= near_bep.NEAR_PTS)
        support_badges["near"].set_text(str(near))
        support_badges["near"].props("color=" + ("green-7" if near else "grey-7"))
    ui.timer(1.0, refresh_support_badges)

    def page(path, builder):
        def build():
            set_active(path)
            with ui.column().classes("w-full p-4 gap-4"):
                builder()
        return build

    routes = {path: page(path, b) for path, b in (
        ("/", dashboard_page), (SUPPORT_SUB[0][0], support_page), (SUPPORT_SUB[1][0], pair_cross_page),
        (SUPPORT_SUB[2][0], near_bep_page), (SUPPORT_SUB[3][0], meeting_page),
        (BS_SUB[0][0], bs_pages.strike_page), (BS_SUB[1][0], common_pages.common_page),
        (BS_SUB[2][0], level_pages.levels_page),
        (OM_SUB[0][0], pair_star_page), (OM_SUB[1][0], manual_page),
        (gift_pages.PATH, gift_pages.gift_page),
        ("/order-details", orders_page), ("/setup", setup_page), ("/logs", logs_page))}
    for old in ("", "/pair", "/bep-star", "/same-strike"):        # old links (Same strike was removed): Pair & \u2b50
        routes[OM_ROOT + old] = page(OM_SUB[0][0], pair_star_page)
    routes[SUPPORT_ROOT] = page(SUPPORT_SUB[0][0], support_page)  # old link: opens the Support board
    for old in ("", "/chain"):                                    # the group link / the removed Option chain
        routes[BS_ROOT + old] = page(BS_SUB[0][0], bs_pages.strike_page)
    ui.sub_pages(routes).classes("w-full")
    FLOAT_TOGGLE[ui.context.client] = near_float.build(engine)   # the floating Near BEP panel (all pages)
    COMMON_TOGGLE[ui.context.client] = common_float.build(engine)  # Near common price panel (decision 73)
    SNIPER_TOGGLE[ui.context.client] = sniper_float.build(engine)  # Sniper Levels panel (decision 98)
    MEETING_TOGGLE[ui.context.client] = meeting_float.build(engine)  # Recent meetings panel (decision 101)
    SR_TOGGLE[ui.context.client] = sr_float.build(engine)            # Support / resistance panel (decision 108)


# ====================================================================== Dashboard
HIDDEN_MONEY = "₹ ••••••"


def rupee(v) -> str:
    """-458.5 -> '-₹458.50'."""
    return f"{'-' if v < 0 else ''}₹{abs(v):,.2f}"


def dashboard_page():
    ui.label("Dashboard").classes("text-2xl font-bold page-title")
    if not engine.connected:
        with ui.card().classes("w-full bg-orange-1"):
            with ui.row().classes("items-center gap-3"):
                ui.icon("warning").classes("text-2xl text-orange-8")
                ui.label("Not connected to Upstox. Open Setup to enter today's token and upload the BEP CSV.") \
                    .classes("text-orange-10")
                ui.button("Go to Setup", on_click=lambda: ui.navigate.to("/setup")).props("dense")

    hidden_keys = ("funds", "pnl")                     # 👁 cards (decision 58), remembered per browser

    def is_hidden(key) -> bool:
        return bool((app.storage.user.get("dash_hide") or {}).get(key))

    def toggle_hidden(key):
        h = dict(app.storage.user.get("dash_hide") or {})
        h[key] = not h.get(key)
        app.storage.user["dash_hide"] = h
        refresh_stats()

    def read_funds_now():
        engine._funds_at = -1e9                          # the next second reads the funds again
        refresh_stats()

    with ui.row().classes("w-full gap-4"):
        stats = {}
        # Funds and Today P&L side by side, only the amount on them; the details are in a hover tooltip
        # (user, 7 Dec). The other cards keep their line under the value.
        for key, label in (("funds", "Funds available ₹"), ("pnl", "Today P&L ₹"), ("window", "Strike window"),
                           ("points", "Captured points"), ("orders", "Orders today")):
            with ui.card().classes("flex-1 min-w-[170px]"):
                with ui.row().classes("items-center w-full no-wrap gap-0"):
                    ui.label(label).classes("stat-label")
                    if key in hidden_keys:
                        ui.space()
                        if key == "funds":
                            ui.button(icon="refresh", on_click=read_funds_now) \
                                .props("flat round dense size=sm").tooltip("Read the funds from Upstox again now")
                        with ui.button(icon="visibility", on_click=lambda k=key: toggle_hidden(k)) \
                                .props("flat round dense size=sm") as eye:
                            stats[key + "_tip"] = ui.tooltip("Hide")
                        stats[key + "_eye"], eye.hid = eye, False
                if key in hidden_keys:
                    with ui.row().classes("items-center no-wrap gap-1"):
                        with ui.label("--").classes("stat-value whitespace-nowrap") as val:
                            stats[key + "_info"] = ui.tooltip("").classes("whitespace-pre-line")
                        stats[key] = val
                        with ui.icon("error_outline").classes("text-base opacity-50") as warn:
                            stats[key + "_errtip"] = ui.tooltip("")
                        warn.set_visibility(False)
                        stats[key + "_err"] = warn
                else:
                    stats[key] = ui.label("--").classes("stat-value whitespace-nowrap")
                    stats[key + "_sub"] = ui.label("").classes("text-xs opacity-60")

    def put(el, text):                                   # send a text only when it changed
        if el.text != text:
            el.set_text(text)

    def show_err(key, err):
        put(stats[key + "_errtip"], err or "")
        if stats[key + "_err"].visible != bool(err):
            stats[key + "_err"].set_visibility(bool(err))

    def show_eye(key):
        hid, eye = is_hidden(key), stats[key + "_eye"]
        if hid != eye.hid:                               # change the icon / tooltip only when it flips
            eye.hid = hid
            eye.props(f"icon={'visibility_off' if hid else 'visibility'}")
            stats[key + "_tip"].set_text("Show" if hid else "Hide")
        return hid

    def refresh_stats():
        name = engine.active()[0] if engine.active() else None
        mon = engine.monitors[name] if name else None
        if engine.funds_due():
            background_tasks.create(engine.refresh_funds())
        f = getattr(engine, "funds", None) or {}
        show_err("funds", f.get("err"))
        if show_eye("funds"):
            put(stats["funds"], HIDDEN_MONEY)
            put(stats["funds_info"], "Hidden · 👁 to show")
        elif f.get("available") is not None:
            put(stats["funds"], f"{f['available']:,.2f}")
            at = f.get("at")
            put(stats["funds_info"], f"Used ₹{f.get('used') or 0:,.2f} · Pay-in ₹{f.get('payin') or 0:,.2f}"
                                     " · Upstox account" + (f" · read {at:%H:%M:%S}" if at else ""))
        else:
            put(stats["funds"], "--")
            put(stats["funds_info"], "Upstox account · reading…" if engine.connected else "Connect Upstox on Setup")
        stats["window"].set_text(f"{min(mon.strikes)}–{max(mon.strikes)}" if mon and mon.strikes else "--")
        mode = brokers.MODE_LABELS.get(config.BROKER_MODE, config.BROKER_MODE)
        mp = engine.mode_pnl()
        acct = getattr(engine, "acct_pnl", None) or {}
        live = config.BROKER_MODE == "live"
        app_line = f"{mode} orders in this app: {rupee(mp['total'])} (closed {rupee(mp['pnl'])}" \
                   f" · open {rupee(mp['open_pnl'])})"
        if live and acct.get("pnl") is not None:         # Live: Upstox's own figure, like the Upstox app
            total, at = acct["pnl"], acct.get("at")
            info = (f"Upstox account ({acct.get('n', 0)} position(s)" + (f", read {at:%H:%M:%S}" if at else "")
                    + ")\n" + app_line)
        else:                                            # Dry run / Sandbox, or Upstox not read: the app's
            total = mp["total"]
            info = app_line + ("\nUpstox account P&L not read yet" if live else "")
        show_err("pnl", acct.get("err") if live else None)
        hid = show_eye("pnl")
        colour = "" if hid else ("text-green-6" if total >= 0 else "text-red-6")
        if getattr(stats["pnl"], "colour", None) != colour:
            stats["pnl"].classes(remove="text-green-6 text-red-6", add=colour)
            stats["pnl"].colour = colour
        put(stats["pnl"], HIDDEN_MONEY if hid else f"{total:,.2f}")
        put(stats["pnl_info"], "Hidden · 👁 to show" if hid else info)
        s = engine.pnl_summary()
        stats["points"].set_text(f"{s['points']:+.2f}")
        stats["points_sub"].set_text(f"{s['wins']} of {s['closed']} closed trades won")
        stats["window_sub"].set_text(f"{len(mon.strikes)} strikes" if mon and mon.strikes else "")
        stats["orders"].set_text(str(s["orders"]))
        stats["orders_sub"].set_text(engine.order_counts_text())

    ui.timer(1.0, refresh_stats)

    pnl_pages.pnl_report_card()                          # P&L report between two dates (decision 84)

    for name in engine.active():
        mon = engine.monitors[name]
        cards = {}
        with ui.row().classes("w-full gap-4"):
            for key, title, colour in (("first_CE", "First CE", "green"), ("first_PE", "First PE", "red"),
                                       ("latest_CE", "Latest Support CE", "green"),
                                       ("latest_PE", "Latest Support PE", "red")):
                with ui.card().classes("flex-1 min-w-[220px]") as c:
                    with ui.row().classes("items-center justify-between w-full no-wrap"):
                        with ui.row().classes("items-center gap-2 no-wrap"):
                            ui.icon("circle", color=colour).classes("text-xl")
                            ui.label(title).classes("stat-label")
                        badge = ui.badge("--").props("color=grey")
                    nm = ui.label("--").classes("text-xl font-bold")
                    det = ui.label("").classes("text-sm opacity-70")
                cards[key] = {"card": c, "badge": badge, "name": nm, "detail": det}

        def fill(w, kind, leg, state_colours, name=name):
            w["card"].classes(remove="bg-green-10 bg-red-10")
            if not leg:
                w["name"].set_text(f"NO {kind}")
                w["detail"].set_text("Waiting for first candle" if state_colours is None else "")
                w["badge"].set_text("--")
                w["badge"].props("color=grey")
                return
            w["name"].set_text(f"{name} {leg['strike']}{kind}")
            ltp, level = leg.get("ltp"), leg.get("bep")
            w["detail"].set_text(f"BEP {level:.2f} · LTP {ltp:.2f}" if ltp is not None else f"BEP {level:.2f} · LTP --")
            if ltp is not None:
                gap = ltp - level
                w["badge"].set_text(f"{gap:+.2f}")
                w["badge"].props(f"color={'green' if gap >= 0 else 'red'}")
            if state_colours is not None and leg.get("state") == "red":
                w["card"].classes(add="bg-red-10")

        def refresh_cards(mon=mon, cards=cards, fill=fill):
            for kind in ("CE", "PE"):
                fill(cards[f"first_{kind}"], kind, (mon.first_view or {}).get(kind), None)
                fill(cards[f"latest_{kind}"], kind, (mon.latest_view or {}).get(kind), True)

        when_changed(["cards"], refresh_cards)

    with ui.card().classes("w-full"):
        card_title("Recent activity", "history")
        recent = ui.column().classes("w-full gap-0 mono text-xs")

        def refresh_recent():
            recent.clear()
            with recent:
                for line in engine.log_lines[-12:][::-1]:
                    ui.label(line).classes("whitespace-pre-wrap")
        when_changed(["log"], refresh_recent, 2.0)


# ====================================================================== BEP Support
def last_trading_day() -> str:
    d = datetime.now(market_utils.IST).date() - timedelta(days=1)
    while not market_utils.is_trading_day(market_utils.IST.localize(datetime(d.year, d.month, d.day, 12))):
        d -= timedelta(days=1)
    return d.isoformat()


def support_toolbar(title):
    """Title, Download XLSX (Support board + BEP Pair cross sheets) and the Replay bar of both BEP Support pages."""
    with ui.row().classes("w-full items-center justify-between"):
        ui.label(title).classes("text-2xl font-bold page-title")

        def download_bep_xlsx():
            board, cross = [], []
            for n in engine.active():
                mon = engine.view_monitor(n)
                board.extend(mon.export_rows())
                cross.extend(mon.cross.export_rows())
            if not board and not cross:
                ui.notify("No BEP Support rows to export yet", type="warning")
                return
            day = engine.replay_date or datetime.now().strftime('%Y-%m-%d')
            ui.download(export_utils.build_xlsx_sheets([("Support board", board, BEP_EXPORT_COLUMNS),
                                                         ("BEP Pair cross", cross, CROSS_EXPORT_COLUMNS)]),
                        f"bep_support_{day}{'_replay' if engine.replays else ''}.xlsx")
        ui.button("Download XLSX", icon="download", on_click=download_bep_xlsx).props("dense")

    with ui.card().classes("w-full py-2"):
        with ui.row().classes("w-full items-center gap-4"):
            ui.icon("history").classes("text-xl text-blue-5")
            ui.label("Replay a past day").classes("text-sm font-bold")
            r_date = ui.input("Date", value=engine.replay_date or last_trading_day()).props("dense type=date") \
                .classes("w-40")
            r_src = ui.toggle({"csv": "BEP: uploaded CSV", "calc": "BEP: calculated"},
                              value="csv" if bep.csv_strikes("NIFTY") else "calc").props("dense no-caps")
            r_src.tooltip("Uploaded CSV = upload THAT day's BEP file on Setup first. Calculated = (CE close + PE close) / 2 "
                          "of the day before (slower: 2 calls per strike).")

            async def go():
                run_btn.disable()
                err = await engine.run_replay(r_date.value or "", r_src.value)
                run_btn.enable()
                if err:
                    ui.notify(err, type="negative", multi_line=True)
                else:
                    ui.notify("Replay ready (no alerts, no orders).", type="positive")
            run_btn = ui.button("Replay", icon="play_arrow", on_click=go).props("dense no-caps")
            live_btn = ui.button("Back to live", icon="sensors", on_click=engine.stop_replay) \
                .props("dense no-caps color=green-8")
            r_info = ui.label("").classes("text-sm font-medium")
        ui.label("Rebuilds the Support board and BEP Pair cross of that day from Upstox historical candles. "
                 "No alerts, no ⭐ / Pair rows, no orders; the live scan keeps running. Only days since the last "
                 "expiry (older contracts are not listed).").classes("text-xs opacity-60")

        def refresh():
            busy = engine.replay_busy
            r_info.set_text("Replaying… (reading candles)" if busy else engine.replay_info or "Showing LIVE data")
            r_info.classes(remove="text-amber-5 text-green-5")
            r_info.classes(add="text-amber-5" if engine.replays or busy else "text-green-5")
            live_btn.set_visibility(bool(engine.replays))
        when_changed(["replay"], refresh, 0.5)


SUPPORT_TF_LABELS = {1: "1m", 3: "3m", 5: "5m"}


def support_tf_bar():
    """1m | 3m | 5m above the Support board (decision 59): the candles new supports are found on, from the
    moment it is changed (rows found before stay). Saved; the same for every browser."""
    with ui.row().classes("w-full items-center gap-3"):
        ui.label("Support candles").classes("text-sm font-bold")
        tog = ui.toggle(SUPPORT_TF_LABELS, value=config.SUPPORT_TF).props("dense no-caps")
        tog.tooltip("New supports are found on these candles from the moment you change it; rows found before "
                    "stay (TF column). Saved and the same on every device. ⭐ cards and alerts follow it; BEP Pair "
                    "cross and Near BEP stay on 5 min. A row fails when a candle of its own timeframe closes below "
                    "its fail level within 15 minutes. Replay uses this choice too.")
        note = ui.label("").classes("text-xs opacity-60")

        def changed(e):
            if engine.set_support_tf(e.value):
                ui.notify(f"BEP Support: {SUPPORT_TF_LABELS[e.value]} candles from now on (rows found before stay).",
                          type="info")

        def refresh():
            if tog.value != config.SUPPORT_TF:
                tog.set_value(config.SUPPORT_TF)
            log = config.SUPPORT_TF_LOG if isinstance(config.SUPPORT_TF_LOG, dict) else {}
            today = datetime.now(market_utils.IST).strftime("%Y-%m-%d")
            since = next((t for t, v in reversed(log.get("log") or []) if v == config.SUPPORT_TF), None) \
                if log.get("date") == today else None
            text = (f"since {since[:5]} today" if since and since != "00:00:00" else "all day") \
                + " · 1m: about a minute after the touch, more rows and failures · BEP Pair cross stays on 5m"
            if engine.replays:
                text = f"Replay uses {SUPPORT_TF_LABELS[config.SUPPORT_TF]} (run it again after a change)"
            if note.text != text:
                note.set_text(text)
        tog.on_value_change(changed)
        when_changed(["board", "replay"], refresh, 1.0)


ADD_CARDS_TEXT = {
    "star": ("Add ⭐ cards to Order Management",
             "ON: a first support (⭐) inside the ATM window adds a ⭐ card to Order Management › Pair & ⭐ (ready for ⚡). "
             "OFF: the board row, the alert and the Log line stay, but no card is added. Cards already there stay. "
             "Saved and the same on every device. Replay never adds cards."),
    "cross": ("Add BEP cross cards to Order Management",
              "ON: a live BEP Pair cross signal adds a TRIGGERED Pair card (prices = BEPs, buffer 0) to Order "
              "Management › Pair & ⭐ (ready for ⚡). OFF: the table row, the alert and the Log line stay, but no card "
              "is added. Cards already there stay. Saved and the same on every device. Replay never adds cards."),
}


def after_breakout_switch():
    """Decision 86: ON / OFF switch above the Support board, a retest right after a breakout candle counts."""
    with ui.row().classes("items-center gap-2"):
        sw = ui.switch("Count retest right after a breakout", value=bool(config.SUPPORT_AFTER_BREAKOUT)).props("dense")
        sw.tooltip("OFF (default): a candle that dips back to BEP right after a breakout candle (one that opened at / "
                   "below BEP and closed above it) gets no row, because the price was not yet clear above BEP. "
                   "ON: that first retest counts as a support (fail level = its own low). Applies to new candles; "
                   "Replay: run it again. Saved, the same on every device.")

        def changed(e):
            if engine.set_support_after_breakout(e.value):
                ui.notify(f"Retest after breakout: {'ON' if e.value else 'OFF'}", type="info")

        def refresh():
            if sw.value != bool(config.SUPPORT_AFTER_BREAKOUT):
                sw.set_value(bool(config.SUPPORT_AFTER_BREAKOUT))
        sw.on_value_change(changed)
        when_changed(["board"], refresh, 1.0)


def add_cards_switch(kind: str):
    """Decision 60: ON / OFF switch for the Order Management cards made by BEP Support ⭐ ("star") or BEP Pair cross
    ("cross") signals, above that page's table."""
    attr, _what, ver = engine.ADD_CARD_KINDS[kind]
    label, tip = ADD_CARDS_TEXT[kind]
    with ui.row().classes("items-center gap-2"):
        sw = ui.switch(label, value=getattr(config, attr, True)).props("dense")
        sw.tooltip(tip)
        note = ui.label("").classes("text-xs")

        def changed(e):
            if engine.set_add_cards(kind, e.value):
                ui.notify(f"{label}: {'ON' if e.value else 'OFF'}", type="info")

        def refresh():
            on = getattr(config, attr, True)
            if sw.value != on:
                sw.set_value(on)
            text = "" if on else "cards OFF: no new cards"
            if note.text != text:
                note.set_text(text)
                note.classes(replace="text-xs " + ("" if on else "text-amber-5"))
        sw.on_value_change(changed)
        refresh()
        when_changed([ver], refresh, 1.0)


ALERTS_TEXT = {
    "support": ("Alerts", "BEP Support / \u2b50 support alerts (toast + browser / phone notification). OFF: the board rows, "
                "\u2b50 cards (their own switch) and Log lines stay, only the alert is not shown. Order alerts are "
                "never muted here; the header bell still pauses every alert. Saved, the same on every device."),
    "cross": ("Alerts", "BEP Pair cross signal alerts (toast + browser / phone notification). OFF: the table rows, BEP "
              "cross cards (their own switch) and Log lines stay, only the alert is not shown. Order alerts are never "
              "muted here; the header bell still pauses every alert. Saved, the same on every device."),
    "pair": ("Alerts (card triggers)", "Pair card trigger alerts ('CE triggered \u2192 Place order'). OFF: the cards "
             "still turn TRIGGERED and the Log has the line, only the alert is not shown. Order alerts (placed, "
             "AUTO ORDER, exits, NO SL, expired, max loss / trades) are never muted here; the header bell still "
             "pauses every alert. Saved, the same on every device."),
}


def alerts_switch(kind: str):
    """Decision 64: a page's signal alerts ON / OFF (BEP Support, BEP Pair cross, Pair & \u2b50 triggers)."""
    attr, _what, ver = engine.ALERT_KINDS[kind]
    label, tip = ALERTS_TEXT[kind]
    with ui.row().classes("items-center gap-2"):
        sw = ui.switch(label, value=getattr(config, attr, True)).props("dense")
        sw.tooltip(tip)
        note = ui.label("").classes("text-xs")

        def changed(e):
            if engine.set_alerts(kind, e.value):
                ui.notify(f"{engine.ALERT_KINDS[kind][1]}: {'ON' if e.value else 'OFF'}", type="info")

        def refresh():
            on = getattr(config, attr, True)
            if sw.value != on:
                sw.set_value(on)
            text = "" if on else "alerts OFF: signals log only"
            if note.text != text:
                note.set_text(text)
                note.classes(replace="text-xs " + ("" if on else "text-amber-5"))
        sw.on_value_change(changed)
        refresh()
        when_changed([ver], refresh, 1.0)


def support_page():
    support_toolbar("Strike Signals — Support board")
    support_tf_bar()
    with ui.row().classes("w-full items-center gap-6"):
        add_cards_switch("star")
        after_breakout_switch()
        alerts_switch("support")
    ui.label("Each row = a candle (red or green) that touched BEP (low <= BEP) and closed above it, coming from above: the "
             "candle before it stayed clear above BEP (a breakout from below counts only after a pullback), or one "
             "candle dipped below BEP and the next closed back above. Red = a later candle of the row's timeframe "
             "closed below the fail level within 15 minutes. ⭐ = first support of the day for that strike, or the first new one after its earlier rows all failed (alerts, and is added to "
             "Order Management when inside the ATM window and the switch above is ON). Click a strike for its chart.").classes("text-xs opacity-70")

    for name in engine.active():
        tables = {}
        with ui.row().classes("w-full no-wrap items-start gap-4"):
            for opt in ("CE", "PE"):
                with ui.card().classes("flex-1 min-w-0"):
                    card_title(f"{name} — {opt}", "trending_up" if opt == "CE" else "trending_down")
                    t = ui.table(columns=BOARD_COLUMNS, rows=[], row_key="id").classes("w-full") \
                        .props("dense flat").style("max-height: 70vh; overflow-y: auto")
                    t.add_slot("body", """
                        <q-tr :props="props" :style="props.row.bg ? {backgroundColor: props.row.bg, color: props.row.fg} : {}">
                          <q-td key="strike" :props="props"><span class="text-weight-bold cursor-pointer" @click="$parent.$emit('chart', props.row)">{{ props.row.strike }}<q-icon name="candlestick_chart" size="15px" class="q-ml-xs opacity-60"/><q-tooltip>Open the chart of this option</q-tooltip></span><span v-if="props.row.first" style="margin-left:6px">⭐<q-tooltip>First support for this strike (or the first new one after its earlier rows failed): alerted</q-tooltip></span></q-td>
                          <q-td key="ltp" :props="props">{{ props.row.ltp }}</q-td>
                          <q-td key="bep" :props="props">{{ props.row.bep }}</q-td>
                          <q-td key="time" :props="props">{{ props.row.time }}</q-td>
                          <q-td key="tf" :props="props">{{ props.row.tf }}</q-td>
                        </q-tr>""")
                    t.on("chart", lambda e, name=name, opt=opt: support_chart.open_chart(
                        name, e.args.get("strike"), opt, (e.args.get("time") or "")[:5] or None, e.args.get("tf")))
                    tables[opt] = t

        def render(name=name, tables=tables):
            view = engine.view_monitor(name).board_view()
            for opt, table in tables.items():
                rows = []
                for r in view.get(opt, []):
                    row = dict(r)
                    row["bg"], row["fg"] = SUPPORT_HELD if r["kind"] == "green" else SUPPORT_RED
                    rows.append(row)
                table.rows = rows
                table.update()
        when_changed(["board", "replay"], render)


NEAR_COLUMNS = [
    {"name": "opt", "label": "Option", "field": "opt", "align": "left"},
    {"name": "side", "label": "LTP vs BEP", "field": "side", "align": "left"},
    {"name": "ltp", "label": "LTP", "field": "ltp", "align": "right"},
    {"name": "bep", "label": "BEP", "field": "bep", "align": "right"},
    {"name": "diff", "label": "LTP − BEP", "field": "diff", "align": "right"},
    {"name": "last", "label": "Last 5-min candle", "field": "last", "align": "left"},
    {"name": "forming", "label": "Forming 5-min candle", "field": "forming", "align": "left"},
]


FLOAT_TOGGLE = weakref.WeakKeyDictionary()               # browser tab (client) -> open / close its mini panel


COMMON_TOGGLE = weakref.WeakKeyDictionary()              # browser tab -> open / close its Near common price panel


SNIPER_TOGGLE = weakref.WeakKeyDictionary()              # browser tab -> open / close its Sniper Levels panel


MEETING_TOGGLE = weakref.WeakKeyDictionary()             # browser tab -> open / close its Recent meetings panel


SR_TOGGLE = weakref.WeakKeyDictionary()                  # browser tab -> open / close its Support / resistance panel


def sr_float_toggle():
    """Header height icon: opens / closes this tab's Support / resistance panel (sr_float.py, decision 108)."""
    SR_TOGGLE.get(ui.context.client, lambda: None)()


def meeting_float_toggle():
    """Header handshake icon: opens / closes this tab's Recent meetings panel (meeting_float.py, decision 101)."""
    MEETING_TOGGLE.get(ui.context.client, lambda: None)()


def sniper_float_toggle():
    """Header gps_fixed icon: opens / closes this tab's Sniper Levels panel (sniper_float.py, decision 98)."""
    SNIPER_TOGGLE.get(ui.context.client, lambda: None)()


def common_float_toggle():
    """Header ⊙ (join_inner): opens / closes this tab's Near common price panel (common_float.py, decision 73)."""
    COMMON_TOGGLE.get(ui.context.client, lambda: None)()


def float_toggle():
    """Header 📍 / Near BEP "Mini panel": opens / closes this tab's floating Near BEP panel (near_float.py)."""
    FLOAT_TOGGLE.get(ui.context.client, lambda: None)()


def near_rows(st):
    """Engine.near[name] -> table rows for BEP Support > Near BEP."""
    out = []
    best = {}
    for r in st.get("rows", []):
        if r.get("diff") is not None and (r["opt"] not in best or abs(r["diff"]) < abs(best[r["opt"]])):
            best[r["opt"]] = r["diff"]
    for i, r in enumerate(st.get("rows", [])):
        side = "Above BEP" if r["side"] == "above" else "Below BEP"
        if r.get("diff") is None:
            out.append({"id": i, "opt": f"-- {r['opt']}", "side": side, "ltp": "--", "bep": "--", "diff": "--",
                        "last": f"no {r['opt']} {'above' if r['side'] == 'above' else 'below'} its BEP in ATM ± {near_bep.each_side()}",
                        "forming": "", "near": False, "up": None})
            continue
        b, last, fm = r["bep"], r.get("last"), r.get("forming")
        lt = "--"
        if last:
            lt = (f"{last['start']:%H:%M}–{last['end']:%H:%M} close {last['c']:.2f} "
                  f"{'above' if last['c'] > b else 'below' if last['c'] < b else 'at'} BEP "
                  f"({last['c'] - b:+.2f})" + (" · feed" if last.get("feed") else ""))
        ft = (f"{fm['start']:%H:%M}– O {fm['o']:.2f} H {fm['h']:.2f} L {fm['l']:.2f} · LTP {r['ltp']:.2f}"
              + (" · touched BEP" if fm["l"] <= b <= fm["h"] else "")) if fm else "--"
        star = " ⭐" if best.get(r["opt"]) == r["diff"] else ""
        out.append({"id": i, "opt": f"{r['strike']} {r['opt']}{star}", "strike": r["strike"], "o": r["opt"],
                    "side": side, "ltp": f"{r['ltp']:.2f}",
                    "bep": f"{b:.2f}" + (" (calc)" if r.get("src") == "calc" else ""), "diff": f"{r['diff']:+.2f}",
                    "last": lt, "forming": ft, "near": abs(r["diff"]) <= near_bep.NEAR_PTS, "up": r["diff"] >= 0})
    return out


def near_bep_page():
    def set_strikes(e):
        if e.value in config.NEAR_BEP_CHOICES and e.value != config.NEAR_BEP_STRIKES:
            config.NEAR_BEP_STRIKES = e.value
            settings_store.save()
            engine.log(f"Near BEP: comparing {e.value} strikes (ATM ± {near_bep.each_side()}).")
    with ui.row().classes("w-full items-center justify-between"):
        ui.label("Strike Signals — Near BEP").classes("text-2xl font-bold page-title")
        ui.button("Mini panel", icon="picture_in_picture_alt", on_click=lambda: float_toggle()) \
            .props("dense flat no-caps").tooltip("Open / close the floating Near BEP panel (stays on every page; "
                                                 "also the 📍 icon in the header)")
        ui.select({n: f"{n} strikes (ATM ± {(n - 1) // 2})" for n in config.NEAR_BEP_CHOICES},
                  value=config.NEAR_BEP_STRIKES, label="Strikes to compare", on_change=set_strikes) \
            .classes("w-56").tooltip("How many strikes around ATM are compared (saved). The table still shows the "
                                     "4 closest: CE / PE above and below their BEP. Takes effect within ~2 s.")
    ui.label("From the live NIFTY LTP, the strikes around ATM (box on the right) are compared "
             "(CE and PE) with their BEP (uploaded CSV, else calculated). Shown: the CE and the PE trading closest ABOVE their BEP and "
             "closest BELOW it, with the last closed 5-min candle and the one forming, to check the candle before "
             f"placing. Highlighted = within ±{near_bep.NEAR_PTS} points of the BEP; ⭐ = the nearest CE / PE. "
             "Updates every 2 s from the same LTPs as the cards (live feed when connected); display only, no alerts, no "
             "orders.").classes("text-xs opacity-70")
    for name in engine.active():
        with ui.card().classes("w-full"):
            head = ui.label("").classes("text-md font-bold")
            t = ui.table(columns=NEAR_COLUMNS, rows=[], row_key="id").classes("w-full").props("dense flat")
            t.add_slot("body", """
                <q-tr :props="props" :style="props.row.near ? {backgroundColor: 'rgba(245,158,11,0.16)', boxShadow: 'inset 4px 0 0 #f59e0b'} : {}">
                  <q-td key="opt" :props="props"><span v-if="props.row.strike" class="text-weight-bold cursor-pointer" @click="$parent.$emit('chart', props.row)">{{ props.row.opt }}<q-icon name="candlestick_chart" size="15px" class="q-ml-xs opacity-60"/><q-tooltip>Open the chart of this option</q-tooltip></span><span v-else class="text-weight-bold">{{ props.row.opt }}</span></q-td>
                  <q-td key="side" :props="props">{{ props.row.side }}</q-td>
                  <q-td key="ltp" :props="props">{{ props.row.ltp }}</q-td>
                  <q-td key="bep" :props="props">{{ props.row.bep }}</q-td>
                  <q-td key="diff" :props="props" :class="props.row.up === null ? '' : (props.row.up ? 'text-green-5 text-weight-bold' : 'text-red-5 text-weight-bold')">{{ props.row.diff }}</q-td>
                  <q-td key="last" :props="props">{{ props.row.last }}</q-td>
                  <q-td key="forming" :props="props">{{ props.row.forming }}</q-td>
                </q-tr>""")
            t.on("chart", lambda e, name=name: support_chart.open_chart(name, e.args.get("strike"), e.args.get("o")))
            note = ui.label("").classes("text-xs opacity-60")

        def render(name=name, head=head, t=t, note=note):
            st = engine.near.get(name) or {}
            if not st:
                head.set_text(f"{name} — waiting for NIFTY, the option LTPs and the BEPs"
                              + ("" if engine.connected else " (connect on Setup)"))
                t.rows = []
                t.update()
                return
            ks = st["strikes"]
            head.set_text(f"{name} {st['nifty']:,.2f} · ATM {st['atm']} · strikes {ks[0]}–{ks[-1]} · "
                          f"updated {st['at']:%H:%M:%S}")
            t.rows = near_rows(st)
            t.update()
            note.set_text("" if market_utils.is_market_open() else "Market closed: the last values are shown.")
        render()
        ui.timer(2.0, render)


MEETING_COLUMNS = [
    {"name": "time", "label": "Met at", "field": "time", "sortable": True, "align": "left"},
    {"name": "strike", "label": "Strike", "field": "strike", "sortable": True, "align": "left"},
    {"name": "price", "label": "Meeting price", "field": "price_n", "sortable": True, "align": "right"},
    {"name": "move", "label": "Crossing", "field": "move", "sortable": True, "align": "left"},
    {"name": "nth", "label": "# today", "field": "nth", "sortable": True, "align": "right"},
    {"name": "note", "label": "", "field": "note", "align": "left"},
]
MEETING_GROUP_COLUMNS = [
    {"name": "strike", "label": "Strike", "field": "strike", "sortable": True, "align": "left"},
    {"name": "price", "label": "Meeting price", "field": "price_n", "sortable": True, "align": "right"},
    {"name": "count", "label": "Meetings", "field": "count", "sortable": True, "align": "right"},
    {"name": "span", "label": "First \u2192 latest", "field": "last_t", "sortable": True, "align": "left"},
    {"name": "move", "label": "Last crossing", "field": "move", "sortable": True, "align": "left"},
]
MEETING_SUM_COLUMNS = [
    {"name": "strike", "label": "Strike", "field": "strike", "sortable": True, "align": "left"},
    {"name": "last", "label": "Latest meeting", "field": "last_t", "sortable": True, "align": "left"},
    {"name": "count", "label": "Meetings today", "field": "count", "sortable": True, "align": "right"},
    {"name": "now", "label": "CE / PE now", "field": "now", "sortable": True, "align": "left"},
    {"name": "trend", "label": "After the meeting", "field": "trend", "sortable": True, "align": "left"},
    {"name": "side", "label": "Market", "field": "side", "sortable": True, "align": "left"},
]


SR_COLUMNS = [
    {"name": "who", "label": "Strike", "field": "who", "sortable": True, "align": "left"},
    {"name": "level", "label": "Level", "field": "level_n", "sortable": True, "align": "right"},
    {"name": "type", "label": "Support / resistance", "field": "type", "sortable": True, "align": "left"},
    {"name": "touches", "label": "Touches", "field": "touches", "sortable": True, "align": "right"},
    {"name": "times", "label": "Last touch", "field": "times", "sortable": True, "align": "left"},
    {"name": "status", "label": "Status", "field": "status", "sortable": True, "align": "left"},
    {"name": "now", "label": "Price now", "field": "now_n", "sortable": True, "align": "right"},
    {"name": "tag", "label": "", "field": "tag", "align": "left"},
]


def sorted_table(columns, sort_by):
    """A table whose headings sort it; opens sorted by the time column, newest on top (the pager stays hidden; the
    sort the user clicks stays while the rows refresh)."""
    return ui.table(columns=columns, rows=[], row_key="id",
                    pagination={"rowsPerPage": 0, "sortBy": sort_by, "descending": True}, pagination_controls=False)


SR_BODY = """
                <q-tr :props="props" :class="props.row.broken ? 'opacity-60' : ''">
                  <q-td key="who" :props="props" class="text-weight-bold">{{ props.row.who }}</q-td>
                  <q-td key="level" :props="props">{{ props.row.level }}</q-td>
                  <q-td key="type" :props="props" :class="props.row.role === 'S' ? 'text-green-5 text-weight-bold' : (props.row.role === 'R' ? 'text-red-5 text-weight-bold' : '')">{{ props.row.type }}</q-td>
                  <q-td key="touches" :props="props">{{ props.row.touches }}<q-tooltip>{{ props.row.hits }}</q-tooltip></q-td>
                  <q-td key="times" :props="props">{{ props.row.times }}</q-td>
                  <q-td key="status" :props="props">{{ props.row.status }}</q-td>
                  <q-td key="now" :props="props">{{ props.row.now }}</q-td>
                  <q-td key="tag" :props="props" class="text-amber-5 text-weight-bold">{{ props.row.tag }}</q-td>
                </q-tr>"""


def sr_rows(st, main=True):
    """Engine.srlevels[name] -> table rows for the CE / PE meeting page: main=True = the one support and one resistance of
    each option (most touches) and the levels touched in the last 30 minutes; main=False = the Earlier levels (weaker, older, broken, or a strike that was in range earlier today). Sorted strike, CE first."""
    rows = []
    for i, r in enumerate([r for r in st.get("rows", []) if bool(r["main"] or r.get("fresh")) == main]):
        kind = sr_levels.label(r)
        status = r["status"] + (f" at {r['at']}" if r["at"] else "")
        if r["status"] == "Flipped" and r.get("prior"):
            status += (f" (was {'resistance' if r['prior_role'] == 'R' else 'support'}, {r['prior']} "
                       f"touch{'es' if r['prior'] != 1 else ''})")
        if r["status"] == "Broken":
            kind += " (broken)"
        if r.get("early"):
            status = "Forming ? (candle not closed yet)"
        if r.get("old"):
            status += " \u00b7 strike out of range now"
        since = (st.get("since") or {}).get(r["strike"])
        if since:                                      # joined later: its earlier levels come from the day's candles (decision 122)
            status += f" (came in range at {since})" if r.get("old") else f" \u00b7 came in range at {since}"
        rows.append({"id": i, "who": f"{r['strike']} {r['opt']}", "level": f"{r['price']:.2f}", "level_n": r["price"], "type": kind,
                     "role": r["role"] or "", "touches": r["touches"], "times": r["last"],
                     "hits": "Touches: " + " \u00b7 ".join(f"{t} at {p:.2f}" for t, p in r["hits"]),
                     "status": status, "now": "--" if r["ltp"] is None else f"{r['ltp']:.2f}", "now_n": r["ltp"],
                     "tag": "CE / PE agree" if r["agree"] else "", "broken": r["status"] == "Broken"})
    return rows


def meeting_rows(st):
    """Engine.meeting[name] -> (summary rows, meeting log rows) for the CE / PE meeting page."""
    summ = []
    for r in st.get("summary", []):
        last = r["last"]
        tr = {"up": "NIFTY moving UP (CE above)", "down": "NIFTY moving DOWN (PE above)"}.get(r["trend"], "--")
        summ.append({"id": r["strike"], "strike": r["strike"],
                     "last": f"{last['price']:.2f} at {last['time']}" if last else "no meeting yet",
                     "last_t": last["time"] if last else "",
                     "count": r["count"],
                     "now": f"{r['ce']:.2f} / {r['pe']:.2f}" if r["ce"] is not None and r["pe"] is not None else "--",
                     "trend": tr if last else "--", "tcls": r["trend"] or "",
                     "side": "Sideways?" if r["sideways"] else "", })
    log = []
    for i, r in enumerate(st.get("log", [])):
        mv = f"{r['from']} above \u2192 {r['to']} above" if r["from"] and r["to"] else "CE = PE exactly"
        log.append({"id": i, "time": r["time"], "strike": r["strike"], "price": f"{r['price']:.2f}", "price_n": r["price"], "move": mv,
                    "nth": r["nth"], "note": "latest" if r["latest"] else "", "latest": r["latest"]})
    return summ, log


def meeting_group_rows(st):
    """Engine.meeting[name]["log"] -> one row per strike and meeting price (meeting.group): count, first -> latest time."""
    rows = []
    for i, g in enumerate(meeting.group(st.get("log", []), config.SR_TOL, config.SR_TOL_PCT)):
        price = f"{g['price']:.2f}" + (f"  ({g['lo']:.2f}\u2013{g['hi']:.2f})" if g["hi"] > g["lo"] else "")
        mv = f"{g['from']} above \u2192 {g['to']} above" if g["from"] and g["to"] else "CE = PE exactly"
        rows.append({"id": i, "strike": g["strike"], "price": price, "price_n": g["price"], "count": g["count"],
                     "last_t": g["last"],
                     "span": g["last"] if g["first"] == g["last"] else f"{g['first']} \u2192 {g['last']}", "move": mv,
                     "tcls": {"CE": "up", "PE": "down"}.get(g["to"], "")})
    return rows


def meeting_page():
    def set_cfg(attr, key, lo, hi):
        def f(e):
            try:
                v = int(e.value)
            except (TypeError, ValueError):
                return
            if lo <= v <= hi and v != getattr(config, attr):
                setattr(config, attr, v)
                settings_store.save()
                engine.log(f"CE / PE meeting: sideways tag = {config.MEETING_SIDEWAYS_N} meetings within "
                           f"{config.MEETING_SIDEWAYS_MIN} min.")
                engine._meeting_slot.clear()          # rebuild at the next second
        return f
    def set_strikes(e):
        try:
            v = int(e.value)
        except (TypeError, ValueError):
            return
        if 0 <= v <= config.MEETING_STRIKES_MAX and v != config.MEETING_STRIKES:
            config.MEETING_STRIKES = v
            settings_store.save()
            engine.log(f"CE / PE meeting: checking ATM \u00b1{v} strike(s).")
            engine._meeting_slot.clear()              # rebuild at the next second
    ui.label("Strike Signals — CE / PE meeting").classes("text-2xl font-bold page-title")
    with ui.row().classes("w-full items-center gap-4"):
        ui.number("Strikes each side of ATM", value=config.MEETING_STRIKES, min=0, max=config.MEETING_STRIKES_MAX,
                  step=1, format="%d", on_change=set_strikes).classes("w-48") \
            .tooltip("Default 1 = ATM -1, ATM, ATM +1. 2 = five strikes, up to 5 (saved). Each strike reads two "
                     "candle sets a minute, so more strikes = more Upstox calls. Also used by the Recent meetings panel.")
        ui.number("Sideways: meetings", value=config.MEETING_SIDEWAYS_N, min=2, max=20, step=1, format="%d",
                  on_change=set_cfg("MEETING_SIDEWAYS_N", "n", 2, 20)).classes("w-40") \
            .tooltip("Default 3. The Market column shows 'Sideways?' when a strike met this many times ... (saved)")
        ui.number("Sideways: within minutes", value=config.MEETING_SIDEWAYS_MIN, min=2, max=120, step=1, format="%d",
                  on_change=set_cfg("MEETING_SIDEWAYS_MIN", "min", 2, 120)).classes("w-40") \
            .tooltip("Default 15. ... within this many minutes of each other (saved)")
    def set_sr(attr, lo, hi, cast):
        def f(e):
            try:
                v = cast(e.value)
            except (TypeError, ValueError):
                return
            if lo <= v <= hi and v != getattr(config, attr):
                setattr(config, attr, v)
                settings_store.save()
                engine.log(f"Support / resistance levels: within {config.SR_TOL:g} points or {config.SR_TOL_PCT:g} %, {config.SR_MIN_TOUCHES} touches, "
                           f"{config.SR_GAP_MIN} min apart.")
                engine._meeting_slot.clear()          # rebuild at the next second
        return f
    with ui.row().classes("w-full items-center gap-4"):
        ui.number("Level: within points", value=config.SR_TOL, min=0.5, max=20, step=0.5, format="%.1f",
                  on_change=set_sr("SR_TOL", 0.5, 20.0, float)).classes("w-44") \
            .tooltip("Default 3. How close a candle's high (resistance) or low (support) must come to the level to count "
                     "as a touch; a close more than this beyond the level breaks it (saved)")
        ui.number("Level: or % of price", value=config.SR_TOL_PCT, min=0, max=10, step=0.5, format="%.1f",
                  on_change=set_sr("SR_TOL_PCT", 0.0, 10.0, float)).classes("w-40") \
            .tooltip("Default 1.5. The 'within points' distance grows to this % of the level for dearer options "
                     "(3 points is tight at 240; 1.5 % = 3.6). Prices inside it count as one level (saved)")
        ui.number("Level: touches", value=config.SR_MIN_TOUCHES, min=1, max=10, step=1, format="%d",
                  on_change=set_sr("SR_MIN_TOUCHES", 1, 10, int)).classes("w-32") \
            .tooltip("Default 2. Touches (turns) a price needs to be listed as a level (saved)")
        ui.number("Level: minutes apart", value=config.SR_GAP_MIN, min=1, max=120, step=1, format="%d",
                  on_change=set_sr("SR_GAP_MIN", 1, 120, int)).classes("w-40") \
            .tooltip("Default 5. Two touches count only when they are at least this many minutes apart; 5 = back-to-back candles count (saved)")
    with ui.expansion("How to use \u00b7 the rule", icon="help_outline").classes("w-full"):
        ui.markdown(
            "- **Support / resistance levels (table at the bottom, small card on Manual Entry, header height icon):** for the CE "
            "and PE of the same strikes, the closed 5-minute candles are scanned for prices the option was rejected from again and again. "
            "A **touch is a turn**: a candle whose high (resistance) or low (support) lies beyond the bodies of the 2 candles "
            "before and after it (a spike next to it doesn't hide it), so ordinary wicks on a trending option are not touches. "
            "Turns within 'Level' points (or '% of price' when more) of one price are one level. A touch whose "
            "candle closed back from its tip by that distance counts at once (before its close the level shows with a **?** and can still disappear); a slower turn counts 2 candles later. "
            "The price must have pulled away from the level by two of those distances since the previous touch and 'minutes apart' have passed. "
            "A price with at least 'touches' touches is listed. A close more than that distance beyond it = **Broken**; "
            "a later retest from the other side that holds = **Flipped** (old resistance acting as support, or the reverse): "
            "the count starts again in the new role (the old count is shown as 'was resistance, 5 touches'), and the level is listed "
            "again once it has 'touches' touches in its new role. Hover the touches number to see each touch's time and price. "
            "**CE / PE agree** = the CE and PE of one strike have opposite levels at the same price (CE support + PE resistance). "
            "One support and one resistance per option: the one with the most touches, less the candles that went past it since its first touch (a CE / PE agree level first); a new touch "
            "near it adds to its count and updates its last touch time. Levels touched in the last 30 minutes show next to them. The other levels (weaker or broken) are in the folded "
            "'Earlier levels', together with the levels of strikes that were in range earlier today (old ATMs), until the end of the day. "
            "**Came in range at 13:20** = the strike came near ATM only then; its earlier touches were filled in from the day's candles, so the app could not show them at the time. The small Manual Entry table shows only those levels, newest last touch first (6 rows). "
            "Display only, no alerts.\n"
            "- **Meeting point** = the price at which the CE and PE of one strike become equal (NIFTY is near that strike).\n"
            "- **Strikes:** ATM and N strikes above and below (box above, default 1, 0\u20135, saved). ATM = the strike nearest NIFTY's live price (it moves only once NIFTY is 10 points past the midpoint); every strike shows its meetings from 09:15 "
            "(the same strikes whenever the app starts; today's candles are read again, so a late start loses nothing).\n"
            "- **Detection:** on every 1-minute close, Gap = CE \u2212 PE. A change of sign = they met. "
            "Meeting price = CE0 + (CE1 \u2212 CE0) \u00d7 Gap0 / (Gap0 \u2212 Gap1), 0 = the minute before, 1 = after. "
            "Gap exactly 0 = they met at that price. A minute where a leg has no candle is skipped.\n"
            "- **Reading it:** after the meeting, CE above the meeting price = NIFTY moving up; PE above = moving down. "
            "Use the latest meeting of a strike. It is not known in the morning; some days a strike never meets.\n"
            "- **Sideways?** = several meetings close together (boxes above, defaults 3 within 15 min).\n"
            "- **Recent meetings panel:** the handshake icon in the header opens a floating panel with only the meetings of "
            "the last 5 minutes (box in the panel, saved), newest first.\n"
            "- **Not the same as Common price:** Common price is the Black-Scholes forecast of this price; "
            "this table is what actually happened. Updates once a minute (3 s after the close). Display only: "
            "no alerts, no orders.\n"
            "- **Chart:** click a strike or a row to open that strike's chart: the CE candles above the PE "
            "candles, a candle-size box (1 / 3 / 5 min, opens on 5), a Met dot on both at each meeting, a line at the "
            "meeting price, the O / H / L / C of both under the mouse, wheel to zoom, Reset chart.").classes("text-sm")
    for name in engine.active():
        with ui.card().classes("w-full"):
            head = ui.label("").classes("text-md font-bold")
            ts = sorted_table(MEETING_SUM_COLUMNS, "last").classes("w-full").props("dense flat")
            ts.add_slot("body", """
                <q-tr :props="props" :style="props.row.side ? {backgroundColor: 'rgba(245,158,11,0.16)'} : {}">
                  <q-td key="strike" :props="props"><span class="text-weight-bold cursor-pointer" @click="$parent.$emit('chart', props.row)">{{ props.row.strike }}<q-icon name="candlestick_chart" size="15px" class="q-ml-xs opacity-60"/><q-tooltip>Open the chart with this strike's meeting points</q-tooltip></span></q-td>
                  <q-td key="last" :props="props">{{ props.row.last }}</q-td>
                  <q-td key="count" :props="props">{{ props.row.count }}</q-td>
                  <q-td key="now" :props="props">{{ props.row.now }}</q-td>
                  <q-td key="trend" :props="props" :class="props.row.tcls === 'up' ? 'text-green-5 text-weight-bold' : (props.row.tcls === 'down' ? 'text-red-5 text-weight-bold' : '')">{{ props.row.trend }}</q-td>
                  <q-td key="side" :props="props" class="text-amber-5 text-weight-bold">{{ props.row.side }}</q-td>
                </q-tr>""")
            ui.label("Meetings today: one row per strike and meeting price, newest first").classes("text-sm font-bold q-mt-md")
            tg = sorted_table(MEETING_GROUP_COLUMNS, "span").classes("w-full").props("dense flat")
            tg.add_slot("body", """
                <q-tr :props="props" class="cursor-pointer" @click="$parent.$emit('chart', props.row)">
                  <q-td key="strike" :props="props" class="text-weight-bold">{{ props.row.strike }}</q-td>
                  <q-td key="price" :props="props">{{ props.row.price }}</q-td>
                  <q-td key="count" :props="props">{{ props.row.count }}</q-td>
                  <q-td key="span" :props="props">{{ props.row.span }}</q-td>
                  <q-td key="move" :props="props" :class="props.row.tcls === 'up' ? 'text-green-5' : (props.row.tcls === 'down' ? 'text-red-5' : '')">{{ props.row.move }}</q-td>
                </q-tr>""")
            with ui.expansion("Show every meeting", icon="list").classes("w-full").props("dense"):
                tl = sorted_table(MEETING_COLUMNS, "time").classes("w-full").props("dense flat")
                tl.add_slot("body", """
                    <q-tr :props="props" :class="props.row.latest ? 'text-weight-bold cursor-pointer' : 'cursor-pointer'" @click="$parent.$emit('chart', props.row)">
                      <q-td key="time" :props="props">{{ props.row.time }}</q-td>
                      <q-td key="strike" :props="props">{{ props.row.strike }}</q-td>
                      <q-td key="price" :props="props">{{ props.row.price }}</q-td>
                      <q-td key="move" :props="props">{{ props.row.move }}</q-td>
                      <q-td key="nth" :props="props">{{ props.row.nth }}</q-td>
                      <q-td key="note" :props="props">{{ props.row.note }}</q-td>
                    </q-tr>""")
            note = ui.label("").classes("text-xs opacity-60")
            ui.label("Support / resistance levels of the option prices today (5-minute candles)").classes("text-sm font-bold q-mt-md")
            sr_t = sorted_table(SR_COLUMNS, "times").classes("w-full").props("dense flat")
            sr_t.add_slot("body", SR_BODY)
            sr_note = ui.label("").classes("text-xs opacity-60")
            sr_exp = ui.expansion("Earlier levels", icon="history").classes("w-full").props("dense")
            with sr_exp:
                sr_t2 = sorted_table(SR_COLUMNS, "times").classes("w-full").props("dense flat")
                sr_t2.add_slot("body", SR_BODY)

        def open_meeting_chart(e, name=name):
            k = e.args.get("strike")
            meeting_chart.open_chart(name, k, meets=lambda: [
                m for m in (engine.meeting.get(name) or {}).get("log", []) if m["strike"] == int(k)])
        ts.on("chart", open_meeting_chart)
        tl.on("chart", open_meeting_chart)
        tg.on("chart", open_meeting_chart)

        def render_sr(name=name, sr_t=sr_t, sr_t2=sr_t2, sr_exp=sr_exp, sr_note=sr_note):
            st = engine.srlevels.get(name) or {}
            sr = sr_rows(st)
            sr_t.rows = sr
            sr_t.update()
            old = sr_rows(st, main=False)
            sr_t2.rows = old
            sr_t2.update()
            sr_exp._props["label"] = f"Earlier levels ({len(old)}): weaker, broken, or strikes out of range now"
            sr_exp.update()
            sr_note.set_text("" if sr else "No price has turned back often enough yet today at these strikes.")
        render_sr()
        when_changed(["srlevels"], render_sr, 2.0)

        def render(name=name, head=head, ts=ts, tl=tl, tg=tg, note=note):
            st = engine.meeting.get(name) or {}
            if not st:
                head.set_text(f"{name} — waiting for the 09:15 candle and the minute candles"
                              + ("" if engine.connected else " (connect on Setup)"))
                ts.rows, tl.rows, tg.rows = [], [], []
                ts.update()
                tl.update()
                tg.update()
                return
            ks = st["strikes"]
            head.set_text(f"{name} · strikes {', '.join(str(k) for k in ks)} (ATM {st['atm']}, follows live NIFTY) · "
                          f"updated {st['at']:%H:%M:%S}")
            summ, log = meeting_rows(st)
            ts.rows, tl.rows, tg.rows = summ, log, meeting_group_rows(st)
            ts.update()
            tl.update()
            tg.update()
            note.set_text("" if log else "No CE / PE meeting yet today at these strikes."
                          if market_utils.is_market_open() else "Market closed: the last values are shown.")
        render()
        when_changed(["meeting"], render, 2.0)


def pair_cross_page():
    support_toolbar("Strike Signals — BEP Pair cross")
    tol, n_touch = getattr(config, "BEP_CROSS_TOUCH_TOL", 1.0), getattr(config, "BEP_CROSS_TOUCH_CANDLES", 3)
    itm = getattr(config, "BEP_CROSS_ITM_STRIKES", 2)
    ui.label(f"5-min candles, ATM = strike nearest NIFTY's close. A row = on this candle one leg closed ABOVE its BEP (the "
             f"one to BUY) and the opponent closed BELOW its BEP, for the first time (either leg may have crossed first). "
             f"Buy CE: the CE at ATM or up to {itm} strikes ITM, the opponent PE at ATM ±1 strike; Buy PE the other way. "
             f"Both legs must have touched their "
             f"BEP (±{tol:g}) on this candle or the {n_touch - 1} before. Watched 30 min: FAILED if the leg above closes "
             f"below its BEP or the leg below closes above its BEP, else HELD. Live signals alert and are added to "
             f"Order Management > Pair & ⭐ (prices = BEPs, buffer 0) while the switch above the table is ON. Independent of the Support board / ⭐.") \
        .classes("text-xs opacity-70")
    for name in engine.active():
        step = config.INDEXES[name]["strike_interval"]
        with ui.card().classes("w-full py-2"):
            with ui.row().classes("items-end gap-4"):
                ui.icon("help_outline").classes("text-xl text-blue-5 self-center")
                ui.label("Why no row?").classes("text-sm font-bold self-center")
                w_ce = ui.number("CE strike", value=centre_strike(name), step=step, precision=0).classes("w-28")
                w_pe = ui.number("PE strike", value=centre_strike(name), step=step, precision=0).classes("w-28")
                w_t = ui.input("Candle (HH:MM)", value="09:40").classes("w-32")
                for el, key in ((w_ce, "ce"), (w_pe, "pe"), (w_t, "t")):          # remembered until a restart
                    page_memory.keep(el, f"cross_check:{name}", key)

                async def check(name=name, w_ce=w_ce, w_pe=w_pe, w_t=w_t):
                    try:
                        ce, pe = int(w_ce.value), int(w_pe.value)
                    except (TypeError, ValueError):
                        ui.notify("Enter the CE and PE strikes.", type="negative")
                        return
                    lines = await engine.explain_cross(name, ce, pe, w_t.value or "")
                    day = engine.replay_date or "today"
                    with ui.dialog() as dlg, ui.card().classes("min-w-[560px]"):
                        ui.label(f"{ce}CE / {pe}PE · {w_t.value} candle · {day}").classes("text-md font-bold")
                        for ok, text in lines:
                            icon, colour = {True: ("check_circle", "text-green-5"), False: ("cancel", "text-red-5")} \
                                .get(ok, ("info", "text-blue-5"))
                            with ui.row().classes("items-start gap-2 no-wrap"):
                                ui.icon(icon).classes(f"text-lg {colour}")
                                ui.label(text).classes("text-sm")
                        ui.button("Close", on_click=dlg.close).props("flat")
                    dlg.open()
                ui.button("Check", icon="search", on_click=check).props("dense no-caps")
                ui.label("Checks one CE / PE pair on one candle of the day shown (today or the replayed day) "
                         "against every rule.").classes("text-xs opacity-60 self-center")
        with ui.row().classes("w-full items-center gap-6"):
            add_cards_switch("cross")
            alerts_switch("cross")
        with ui.card().classes("w-full"):
            card_title(f"{name} — BEP Pair cross", "call_split")
            t = ui.table(columns=CROSS_COLUMNS, rows=[], row_key="id").classes("w-full").props("dense flat") \
                .style("max-height: 75vh; overflow-y: auto")
            t.add_slot("body", """
                <q-tr :props="props" :style="props.row.bg ? {backgroundColor: props.row.bg, color: props.row.fg} : {}">
                  <q-td v-for="col in props.cols" :key="col.name" :props="props">
                    <q-badge v-if="col.name === 'dir'" :color="props.row.buy === 'CE' ? 'green-8' : 'red-8'">{{ col.value }}</q-badge>
                    <span v-else-if="col.name === 'up' || col.name === 'dn'" class="cursor-pointer" @click="$parent.$emit('chart', {strike: props.row[col.name + '_k'], opt: props.row[col.name + '_o']})">{{ col.value }}<q-icon name="candlestick_chart" size="15px" class="q-ml-xs opacity-60"/><q-tooltip>Open the chart of this option</q-tooltip></span>
                    <span v-else :class="col.name === 'status' || col.name === 'up' ? 'text-weight-bold' : ''">{{ col.value }}</span>
                    <q-tooltip v-if="col.name === 'status' && props.row.why">{{ props.row.why }}</q-tooltip>
                  </q-td>
                </q-tr>""")
            t.on("chart", lambda e, name=name: support_chart.open_chart(name, e.args.get("strike"), e.args.get("opt")))

        def render(name=name, t=t):
            mon = engine.view_monitor(name)
            live = not engine.replays
            rows = []
            for r in reversed(mon.cross.rows):
                up, dn = r["up"], r["dn"]
                lu = engine.option_ltp.get((name, up["strike"], up["opt"])) if live and r["status"] == "watching" else None
                ld = engine.option_ltp.get((name, dn["strike"], dn["opt"])) if live and r["status"] == "watching" else None
                pu = (lu if lu is not None else up["last"]) - up["close"]
                bg, fg = {"failed": SUPPORT_RED, "held": CROSS_HELD}.get(r["status"], SUPPORT_HELD)
                rows.append({
                    "id": r["id"], "time": r["time"], "dir": f"Buy {up['opt']}", "buy": up["opt"],
                    "atm": f"{r['nifty']:.2f} · {r['atm']}" if r["nifty"] is not None else f"-- · {r['atm']}",
                    "up": f"{up['strike']}{up['opt']}  BEP {up['bep']:.2f} · {up['close']:.2f}",
                    "dn": f"{dn['strike']}{dn['opt']}  BEP {dn['bep']:.2f} · {dn['close']:.2f}",
                    "up_k": up["strike"], "up_o": up["opt"], "dn_k": dn["strike"], "dn_o": dn["opt"],
                    "ltp": (f"{lu:.2f} · {ld:.2f}" if lu is not None and ld is not None
                            else f"close {up['last']:.2f} · {dn['last']:.2f}"),
                    "pts": f"{pu:+.2f}", "best": f"{r['best_up']:+.2f}",
                    "status": mon.cross.status_text(r), "why": r.get("fail_why") or "",
                    "also": ", ".join(r["also"]), "bg": bg, "fg": fg,
                })
            t.rows = rows
            t.update()
        when_changed(["cross", "replay"], render)

        def tick(name=name, render=render):              # live LTP of watched rows (2 s batch)
            if not engine.replays and any(r["status"] == "watching" for r in engine.view_monitor(name).cross.rows):
                render()
        ui.timer(2.0, tick)


# ====================================================================== Order Management (common price + stars)
def rule_dialog(title, kind, current, on_save, on_cancel=None, allow_none=False):
    """Popup to set an SL / Target rule: Type LTP / POINT / CANDLE, Time frame (CANDLE), Value.
    allow_none (Target only, PR #48): adds Type "None" = no target for this order (Setup default unchanged).
    Created on the page layout (not inside the row) so a row redraw during a scan cannot close it."""
    with ui.context.client.layout, ui.dialog() as dlg, ui.card().style("width: 380px"):
        ui.label(title).classes("text-lg font-bold")
        types = {t: t for t in exit_rules.TYPES}
        if allow_none and kind == "tgt":
            types[exit_rules.NONE] = "None"
        if kind == "sl":                              # decision 96: exit on ANOTHER strike's candle close
            types["OTHER"] = "Other strike (candle close above)"
        if kind == "tgt":                             # decision 104: exit when ANOTHER strike's price touches a level
            types[exit_rules.TOUCH] = "Other strike (touch)"
        cur_type = (current or {}).get("type", "CANDLE")
        cur_ref = exit_rules.ref_of(current)
        if cur_ref and not exit_rules.is_touch(current):
            cur_type = "OTHER"
        typ = ui.select(types, value=cur_type if cur_type in types else "CANDLE",
                        label="Type").classes("w-full")
        ref_strike = ui.number("Other strike", value=cur_ref[0] if cur_ref else None, min=0, step=1,
                               format="%.0f").classes("w-full")
        ref_opt = ui.select(["CE", "PE"], value=cur_ref[1] if cur_ref else "PE", label="CE / PE").classes("w-full")
        for el in (ref_strike, ref_opt):
            el.bind_visibility_from(typ, "value", lambda v: v in ("OTHER", exit_rules.TOUCH))
        if exit_rules.is_touch(current):
            ref_strike.set_value(cur_ref[0])
            ref_opt.set_value(cur_ref[1])
        direction = ui.select(exit_rules.TOUCH_DIRS,
                              value=exit_rules.norm_dir((current or {}).get("dir")), label="Touches").classes("w-full")
        direction.bind_visibility_from(typ, "value", lambda v: v == exit_rules.TOUCH)
        tf = ui.select({1: "1 Min", 3: "3 Min", 5: "5 Min"}, value=(current or {}).get("tf") or 5,
                       label="Time frame").classes("w-full")
        tf.bind_visibility_from(typ, "value", lambda v: v in ("CANDLE", "OTHER"))
        tf_touch = ui.select({1: "1 Min", 3: "3 Min", 5: "5 Min"}, value=(current or {}).get("tf") or 5,
                             label="Candle").classes("w-full")          # decision 116: a Close above / below touch

        def sync_tf_touch(_=None):
            tf_touch.set_visibility(typ.value == exit_rules.TOUCH and exit_rules.is_close_dir(direction.value))
        typ.on_value_change(sync_tf_touch)
        direction.on_value_change(sync_tf_touch)
        sync_tf_touch()
        val = ui.number("Value", value=(current or {}).get("value") if cur_type != exit_rules.NONE else None,
                        min=0, step=0.05).classes("w-full")
        val.bind_visibility_from(typ, "value", lambda v: v != exit_rules.NONE)
        hint = ui.label("").classes("text-xs opacity-70")

        def explain(_=None):
            side = "below" if kind == "sl" else "above"
            sign = "entry \u2212 value" if kind == "sl" else "entry + value"
            hint.set_text({exit_rules.TOUCH: ("Exit the whole trade at market when a candle of the OTHER strike "
                                              f"CLOSES {direction.value[6:]} the value (candle = {tf_touch.value} min; "
                                              "only candles closing after you set this count)."
                                              if exit_rules.is_close_dir(direction.value) else
                                              "Exit the whole trade at market the moment the OTHER strike's price "
                                              "touches the value (no candle close). If it is already past the value, "
                                              "the exit is at once."),
                           "OTHER": f"Exit when a {tf.value}-min candle of the OTHER strike CLOSES ABOVE the value (this "
                                    "option's own price does not decide; the exchange safety SL-M stays).",
                           "CANDLE": f"Exit when a {tf.value}-min candle CLOSES {side} the value (a wick does not exit).",
                           "LTP": "The value is a price; exit when the price touches it.",
                           "POINT": f"The value is points from entry ({sign}).",
                           exit_rules.NONE: "No target for this order: it exits by the SL, the trailing SL, a manual "
                                            "square-off or the exit time. The Setup default target is not changed."
                           }[typ.value])
        typ.on_value_change(explain)
        tf.on_value_change(explain)
        direction.on_value_change(explain)
        tf_touch.on_value_change(explain)
        explain()

        def save():
            if typ.value == exit_rules.NONE:
                on_save(exit_rules.make_rule(kind, exit_rules.NONE, 0))
                dlg.close()
                return
            if val.value is None or float(val.value) <= 0:
                ui.notify("Value must be above 0.", type="negative")
                return
            if typ.value == exit_rules.TOUCH:
                if not ref_strike.value or float(ref_strike.value) <= 0:
                    ui.notify("Enter the other strike.", type="negative")
                    return
                on_save(exit_rules.make_rule(kind, exit_rules.TOUCH, float(val.value),
                                             ref={"strike": int(ref_strike.value), "opt": ref_opt.value},
                                             direction=direction.value, tf=tf_touch.value))
            elif typ.value == "OTHER":
                if not ref_strike.value or float(ref_strike.value) <= 0:
                    ui.notify("Enter the other strike.", type="negative")
                    return
                on_save(exit_rules.make_rule(kind, "CANDLE", float(val.value), tf.value,
                                             ref={"strike": int(ref_strike.value), "opt": ref_opt.value}))
            else:
                on_save(exit_rules.make_rule(kind, typ.value, float(val.value), tf.value))
            dlg.close()

        def cancel():
            dlg.close()
            if on_cancel:
                try:
                    on_cancel()
                except Exception:                      # the row was redrawn meanwhile; nothing to reset
                    pass
        with ui.row().classes("w-full justify-end gap-2"):
            ui.button("Close", on_click=cancel).props("color=red")
            enter_btn("Add" if not current else "Save", on_click=save)
    dlg.props("persistent")
    dlg.open()


def rule_toggle(label, kind, current, default_text, locked, on_set, allow_none=False):
    """Switch + summary. ON opens the popup; OFF goes back to the default. Click the summary to edit."""
    rule = exit_rules.parse(current)
    with ui.row().classes("items-center gap-1 no-wrap"):
        sw = ui.switch(label, value=bool(rule)).props("dense")
        summary = ui.label(exit_rules.describe(rule) if rule else default_text).classes(
            "text-xs " + ("text-blue-4 cursor-pointer underline" if rule and not locked else "opacity-60"))

        def changed(ev):
            if ev.value and not exit_rules.parse(current):
                rule_dialog(f"Add {'StopLoss' if kind == 'sl' else 'Target'}", kind, None, on_set,
                            on_cancel=lambda: sw.set_value(False), allow_none=allow_none)
            elif not ev.value and exit_rules.parse(current):
                on_set(None)
        sw.on_value_change(changed)
        if rule and not locked:
            summary.on("click", lambda: rule_dialog(f"Edit {'StopLoss' if kind == 'sl' else 'Target'}", kind, rule, on_set,
                                                    allow_none=allow_none))
        if locked:
            sw.disable()


def sl_tgt_cell(name, r):
    """Order Management row: its own SL / Target (popup); OFF = Setup SL / the row's default target."""
    locked = r.get("order_status") in ("SENT", "DRY RUN", "sending")
    cfg = config.AUTO_ORDER[name]
    t_type, t_val = engine.row_target(name, r)

    def setter(kind):
        def on_set(rule):
            if engine.watches[name].set_custom(r["id"], kind, rule):
                engine.log(f"{name} Order Management row {r['id']}: {'SL' if kind == 'sl' else 'Target'} "
                           + (f"set to {exit_rules.describe(rule)}" if rule else "back to default"))
                engine.bump("watch")
        return on_set
    with ui.column().classes("gap-0"):
        rule_toggle("SL", "sl", r.get("c_sl"), f"Setup {cfg['sl']:g} {cfg['sl_type']}", locked, setter("sl"))
        rule_toggle("Target", "tgt", r.get("c_tgt"), f"Default {t_val:g} {t_type}", locked, setter("tgt"),
                    allow_none=True)


def section(title, icon, rows, empty_text, place, name):
    """One block of Order Management rows (Common Price or BEP Support \u2b50)."""
    card_title(title, icon)
    if not rows:
        ui.label(empty_text).classes("text-sm opacity-70")
        return
    with ui.grid(columns="90px 80px 50px 90px 60px 140px 1fr 130px 230px 200px").classes("w-full items-center gap-x-3 gap-y-1"):
        for head in ("Source", "Strike", "Type", level_name(rows[0]), "TF", "Last close", "Status", "Order",
                     "SL / Target", ""):
            ui.label(head).classes("stat-label")
        for r in rows:
            bg = {"triggered": "bg-green-10 text-green-2", "failed": "bg-red-10 text-red-2"}.get(r["status"], "")
            src = f"\u2b50 {r['trig_time']}" if r.get("source") == "star" else "Manual"
            level = manual_type(r) if r.get("source") == "manual" else f"{r['price']:g}"
            cells = [src, str(r["strike"]), r["opt"], level, CommonWatch.tf_label(r) + (" · LTP" if r.get("trig_on") == "ltp" else ""),
                     (f"{r['last_close']:.2f} ({r['last_time']})" if r["last_close"] is not None else "--"),
                     CommonWatch.status_text(r)]
            for txt in cells:
                ui.label(txt).classes(f"text-sm px-2 py-1 rounded {bg}")
            order_type_cell(name, r)
            sl_tgt_cell(name, r)
            with ui.row().classes("gap-1 no-wrap"):
                done = r["order_status"] in ("SENT", "DRY RUN", "sending")
                b = ui.button(f"Ordered ({r['order_status']})" if done else "Place order",
                              on_click=lambda _e, i=r["id"]: place(i)).props("dense size=sm color=green")
                b.set_enabled(r["status"] == "triggered" and not done)
                delete_button(name, r, "delete", "dense flat size=sm color=grey-6")


LEVEL_NAME = {"star": "BEP", "pair": "Pair price", "manual": "Order type"}


def level_name(r) -> str:
    """Heading of a card's level box: Common price (Same strike) / Pair price / BEP (\u2b50) / Order type (Manual)."""
    if r.get("auto") == "cross":                       # BEP Pair cross row: the Pair prices are the legs' BEPs
        return "BEP"
    return LEVEL_NAME.get(r.get("source"), "Common price")


def manual_type(r) -> str:
    """Manual Entry card's order type: Limit / Price (app waits for the price, then market) / Market."""
    if r.get("entry_trigger"):
        return "Stop-limit"
    return "Limit" if r.get("entry_mode") == "limit" else ("Price" if r.get("entry_price") else "Market")


def card_mode(r) -> str:
    """strategy / limit / stoplimit (toggle value)."""
    return "stoplimit" if engine.is_stop(r) else "limit" if r.get("entry_mode") == "limit" else "strategy"


def order_type_text(r) -> str:
    if r.get("entry_mode") != "limit":
        return "Strategy"
    if engine.is_stop(r):
        t, p = engine.stop_prices(r)
        return f"Stop {t:g} \u2192 {p:g}" if t else "Stop @ leg price"
    p = engine.limit_price(r)
    return f"Limit @ {p:g}" if p else "Limit @ leg price"


def order_type_editable(r) -> bool:
    return (r.get("source") != "manual" and r["status"] not in ("failed", "exited")
            and (r.get("order_status") or "") not in ORDER_DONE + ("PENDING",))


def order_type_cell(name, r):
    """Compact view: the row's order type; click to change it (until ordered)."""
    lbl = ui.label(order_type_text(r)).classes(
        "text-sm px-2 py-1 rounded " + ("text-amber-5" if r.get("entry_mode") == "limit" else ""))
    if order_type_editable(r):
        lbl.classes("cursor-pointer underline decoration-dotted")
        lbl.on("click", lambda: order_type_dialog(name, r))
        lbl.tooltip("Click to choose Strategy, Limit or Stop-limit")


def stoplimit_dialog(name, r, on_cancel=None):
    """Stop-limit trigger / limit popup for a Same strike / Pair / \u2b50 card (PR #45). The trigger must be above
    the live LTP; it starts at the card's level (BEP) only when that is above the LTP. A Pair that has not fired
    may stay empty = the fired leg's price at \u26a1."""
    pair_unfired = r.get("kind") == "pair" and not r.get("opt")
    ltp = None if pair_unfired else engine.row_live_ltp(name, r)
    level = None if pair_unfired else (float(r["price"]) if r.get("price") else None)
    t0, p0 = engine.stop_prices(r) if engine.is_stop(r) else (None, None)
    if t0 is None and level is not None and (ltp is None or level > ltp):
        t0 = level
    if t0 is not None and p0 is None:
        p0 = round(t0 + config.STOP_LIMIT_GAP, 2)
    state = {"saved": False}
    with ui.context.client.layout, ui.dialog() as dlg, ui.card().style("width: 400px"):
        what = CommonWatch.pair_title(r) if r.get("kind") == "pair" else f"{r['strike']}{r['opt']}"
        ui.label(f"Stop-limit \u2014 {what}").classes("text-lg font-bold")
        ui.label(("LTP " + (f"{ltp:.2f}" if ltp is not None else "--")) +
                 (f" \u00b7 {level_name(r)} {level:.2f}" if level is not None else "")).classes("text-sm")
        trg = ui.number("Trigger (LTP rises to)", value=t0, min=0, step=0.05).classes("w-full")
        lim = ui.number("Limit price (most you pay)", value=p0, min=0, step=0.05).classes("w-full")
        if pair_unfired:
            note = "Not fired yet: leave both empty to use the fired leg's price (trigger) + " \
                   f"{config.STOP_LIMIT_GAP:g} (limit) at \u26a1."
        elif ltp is not None:
            note = f"The trigger must be above the LTP {ltp:.2f}" + (
                f" (the {level_name(r)} {level:.2f} is already below it)." if level is not None and level <= ltp else ".")
        else:
            note = "No live LTP yet: the trigger is checked against the LTP again at \u26a1."
        ui.label(note).classes("text-xs text-amber-5")
        err = ui.label("").classes("text-xs text-red-5")

        def trigger_set(_e=None):
            if trg.value:
                lim.set_value(round(float(trg.value) + config.STOP_LIMIT_GAP, 2))
        trg.on("blur", trigger_set)

        def save():
            if pair_unfired and trg.value is None and lim.value is None:
                engine.set_watch_mode(name, r["id"], "stoplimit")
            else:
                try:
                    t, p = float(trg.value), float(lim.value)
                except (TypeError, ValueError):
                    err.set_text("Enter the trigger and the limit price.")
                    return
                if t <= 0 or p < t:
                    err.set_text("The limit must be at or above the trigger (both above 0).")
                    return
                if ltp is not None and t <= ltp:
                    err.set_text(f"The trigger must be above the LTP {ltp:.2f}.")
                    return
                if not engine.is_stop(r):
                    engine.set_watch_mode(name, r["id"], "stoplimit")
                engine.set_stoplimit(name, r["id"], t, p)
            state["saved"] = True
            dlg.close()

        def cancel():
            dlg.close()
        with ui.row().classes("w-full justify-end gap-2"):
            ui.button("Cancel", on_click=cancel).props("flat")
            enter_btn("Save", on_click=save)
    dlg.on("hide", lambda: (on_cancel() if on_cancel and not state["saved"] else None))
    dlg.open()


def order_type_dialog(name, r):
    """Strategy (strategy_order) or Limit (limit_order at a price; SL / Target watched by the app)."""
    pair_unfired = r.get("kind") == "pair" and not r.get("opt")
    with ui.context.client.layout, ui.dialog() as dlg, ui.card().style("width: 380px"):
        ui.label("Order type").classes("text-lg font-bold")
        mode = ui.toggle({"strategy": "Strategy", "limit": "Limit", "stoplimit": "Stop-limit"}, value=card_mode(r)).props("no-caps")
        price = ui.number("Limit price" + (" (empty = the fired leg's price)" if pair_unfired else " (empty = the level)"),
                          value=r.get("entry_price") if r.get("entry_mode") == "limit" else r.get("price"),
                          min=0, step=0.05).classes("w-full")
        price.bind_visibility_from(mode, "value", lambda v: v == "limit")
        ui.label("Strategy = market BUY. Limit = a LIMIT BUY at the price or cheaper (fills at once if the LTP is "
                 "already below it). Stop-limit = an SL BUY that waits at the exchange until the LTP RISES to the "
                 "trigger (asked next, above the LTP), then a limit at the limit price. After the fill every type "
                 "gets the SL at the exchange (SL-M), trailing moves it, the target is watched by the app. An "
                 "unfilled order is cancelled (by its ID) if the card fails, at the exit time or when deleted.") \
            .classes("text-xs opacity-70")

        def save():
            limit = mode.value == "limit"
            if limit and price.value is not None and float(price.value) <= 0:
                ui.notify("The limit price must be above 0.", type="negative")
                return
            if mode.value == "stoplimit":              # trigger / limit popup (PR #45)
                dlg.close()
                stoplimit_dialog(name, r)
                return
            engine.set_watch_mode(name, r["id"], mode.value if mode.value != "strategy" else None)
            if limit and price.value:
                engine.set_watch_entry(name, r["id"], float(price.value))
            dlg.close()
        with ui.row().classes("w-full justify-end gap-2"):
            ui.button("Close", on_click=dlg.close).props("flat")
            enter_btn("Save", on_click=save)
    dlg.open()


def order_mode_toggle():
    """Add forms: Order type toggle (Strategy default)."""
    with ui.column().classes("gap-0"):
        ui.label("Order").classes("text-xs opacity-70")
        return ui.toggle({"strategy": "Strategy", "limit": "Limit", "stoplimit": "Stop-limit"}, value="strategy").props("dense no-caps")


# ---------------------------------------------------------------------- Order Management cards
OM_VIEW = {"compact": False}                      # Cards / Compact (table) view, shared by every tab
CHIP = {"WAITING": "grey-7", "TRIGGERED": "green-7", "SENDING": "blue-7", "ORDERED": "blue-7",
        "EXITED": "purple-6", "FAILED": "red-7", "ORDER FAILED": "red-7", "BLOCKED": "orange-8", "PENDING": "amber-9",
        "SQUARING OFF": "deep-orange-8", "SQUARE-OFF FAILED": "red-7", "LIMIT OPEN": "amber-9", "FILLED": "blue-7",
        "CANCELLING": "deep-orange-8", "CANCEL FAILED": "red-7", "CANCELLED": "grey-7", "REJECTED": "red-7",
        "NO SL": "red-7", "EXIT FAILED": "red-7", "EXITING": "deep-orange-8", "STOP": "amber-9"}


def is_expired(r, order=None) -> bool:
    """Pair & \u2b50 card expired (Engine.expire_cards): not placed / not filled in time, and nothing filled since."""
    if not r.get("expired"):
        return False
    st = engine._bk(order) if order else None
    return not (st and st.get("fill") is not None)


def card_state(r, order=None) -> str:
    """Card status chip: WAITING / TRIGGERED / SENDING / ORDERED · SENT|DRY RUN / EXITED / FAILED / ORDER FAILED."""
    os_ = r.get("order_status") or ""
    if is_expired(r, order):
        return "EXPIRED"
    if os_ == "PENDING" and r.get("pending"):
        p = r["pending"]
        if p.get("watch") and p.get("wait"):               # decision 120: closed too far past, waits for the pullback
            w = p["watch"]
            return f"PENDING \u00b7 waiting {w['strike']}{w['opt']} " + ("\u2264 " if p["dir"] == "close_above" else "\u2265 ") \
                + f"{p['wait']['to']:g}"
        if p.get("watch"):                                 # decision 114
            w = p["watch"]
            return f"PENDING \u00b7 {w['strike']}{w['opt']} " + exit_rules.touch_text(p["dir"], p.get("tf")) + f"{p['price']:g}"
        return f"PENDING @ {p['price']:.2f} " + ("\u2193" if p["dir"] == "below" else "\u2191")
    if os_ == "sending":
        return "SENDING"
    if os_ in ("SENT", "DRY RUN"):
        st = engine._bk(order) if order else None
        if st:                                             # broker position (positions.py)
            if st.get("exit") is not None or (order and trade_tracker._f(order.get("exit")) is not None):
                return f"EXITED · {st.get('exit_reason') or 'Exit'}"
            if st.get("unsure"):                         # no reply from Upstox: looking for it (decision 40)
                return f"NO REPLY · checking {st['unsure']['what']}"
            if st.get("alert"):
                return st["alert"]
            if st.get("exit_req"):
                return f"EXITING · {st['exit_req']}"
            et = positions.entry_text(st)               # Limit / Stop-limit waiting or partly filled (PR 4)
            if et and (st.get("fill") is None or not st.get("sl_id")):
                return et
            if st.get("fill") is None:
                return f"ORDERED · {os_} · waiting for the fill"
            if st.get("sl_trg") is not None and st.get("sl_id"):
                return f"ORDERED · SL {st['sl_trg']:.2f}"
            return f"ORDERED · {os_}"
        exited = r["status"] == "exited" or (order is not None and trade_tracker._f(order.get("exit")) is not None)
        sq = str((order or {}).get("sq") or "")
        if exited:
            return "EXITED · Manual" if engine.squared_off(order or {}) else "EXITED"
        if sq.startswith("SENT"):
            return "SQUARING OFF"
        if sq.startswith("FAILED"):
            return "SQUARE-OFF FAILED"
        return f"ORDERED · {os_}"
    if r["status"] == "failed":
        return "FAILED"
    if r["status"] == "exited":
        return "EXITED"
    if r["status"] == "triggered":
        return {"FAILED": "ORDER FAILED", "BLOCKED": "BLOCKED", "CANCELLED": "CANCELLED"}.get(os_, "TRIGGERED")
    return "WAITING"


def _chip_colour(state):
    return CHIP.get(state.split(" ·")[0].split(" @")[0], "blue-7")


def bar_tf_sec(r, o) -> int:
    """Seconds of the bar the card counts down to (user, 1 Dec): the CANDLE SL's timeframe (the close that can
    exit the order), else the CANDLE Target's, else the Pair card's own timeframe (10 / 15 / 30 s only while they
    work, else 1 min), else 5 min. 0 = no countdown: nothing sent to the exchange yet, or already exited."""
    st = engine._bk(o) if o else None
    if not st or st.get("closed") or st.get("exit") is not None or not (st.get("entry_id") or st.get("unsure")):
        return 0
    for k in ("c_sl", "c_tgt"):
        rule = exit_rules.parse((o or {}).get(k)) or exit_rules.parse(r.get(k))
        if rule and rule.get("type") == "CANDLE":
            return int(rule.get("tf") or 5) * 60
    if r.get("kind") == "pair":
        if r.get("tf_sec") and CommonWatch.sec_tf_ok(r.get("auto_open")):
            return int(r["tf_sec"])
        return int(r.get("tf") or 5) * 60
    return 300


def exit_text(o) -> str:
    """Card footer (user, 1 Dec): when and why the order exited, e.g. "Exited 14:58:12 · SL @ 88.20"; partial
    exits first ("Partial 1 lot @ 109.10 at 14:40:05"); "Exit requested 14:58:10 · Target" until the exit fills."""
    st = engine._bk(o) if o else None
    if not st:
        return ""
    lot = int(config.INDEXES.get(o.get("index"), {}).get("lot_size", 1) or 1)
    bits = [f"Partial {int(p['qty']) // lot} lot @ {float(p['price']):.2f}" + (f" at {p['time']}" if p.get("time") else "")
            for p in st.get("parts") or []]
    if st.get("exit") is not None:
        bits.append(f"Exited {st.get('exit_time') or o.get('exit_time') or ''} \u00b7 "
                    f"{st.get('exit_reason') or 'Exit'} @ {float(st['exit']):.2f}")
    elif st.get("exit_req") and not st.get("closed"):
        bits.append(f"Exit requested {st.get('exit_req_time') or ''} \u00b7 {st['exit_req']}")
    return " \u00b7 ".join(bits)


def _num_text(v, fmt="{:.2f}"):
    f = trade_tracker._f(v)
    return fmt.format(f) if f is not None else "--"


def card_symbol(name, r) -> str:
    exp = engine.monitors[name].expiry
    if r.get("kind") == "pair":
        if r.get("opt"):                             # a side fired: show the leg that is ordered / orderable
            return market_utils.option_symbol(name, exp, r["strike"], r["opt"])
        return f"{market_utils.option_symbol(name, exp, r['ce_strike'], 'CE')} / {r['pe_strike']}PE"
    return market_utils.option_symbol(name, exp, r["strike"], r["opt"])


def card_ltp_text(name, r) -> str:
    lt = engine.option_ltp
    if r.get("kind") == "pair":
        ce, pe = lt.get((name, r["ce_strike"], "CE")), lt.get((name, r["pe_strike"], "PE"))
        if r.get("opt"):                             # a leg fired: only that leg (the opponent is hidden)
            v = ce if r["opt"] == "CE" else pe
            return f"{r['opt']} {v:.2f}" if v is not None else f"{r['opt']} --"
        return " · ".join(f"{o} {v:.2f}" if v is not None else f"{o} --" for o, v in (("CE", ce), ("PE", pe)))
    v = lt.get((name, int(r["strike"]), r["opt"]))
    if v is None and r.get("last_close") is not None:
        return f"{r['last_close']:.2f}*"            # * = last candle close until a live LTP arrives
    return f"{v:.2f}" if v is not None else "--"


def opp_text(name, r):
    """Fired Pair card not placed yet: the opponent leg, its live LTP and the line its candle close must stay below
    (else FAILED). Once placed there is no opponent exit (decision 45), so nothing is shown. Returns (text,
    past_line) or None."""
    ol = CommonWatch.opp_leg(r)
    if not ol or r["status"] not in ("triggered",) or CommonWatch.placed(r):
        return None
    opp, strike, line = ol
    v = engine.option_ltp.get((name, strike, opp))
    gap = f" ({v - line:+.2f})" if v is not None else ""
    return (f"Opp {strike}{opp} {v:.2f}" if v is not None else f"Opp {strike}{opp} --") \
        + f" \u00b7 FAILED if a {r['tf']} min close \u2265 {line:.2f}" + gap, v is not None and v >= line


def cross_bep_gaps(name, r):
    """BEP cross Pair card: live LTP minus BEP for the CE and the PE leg (None until an LTP arrives)."""
    lt = engine.option_ltp
    out = []
    for opt, strike, bep_ in (("CE", r["ce_strike"], r["ce_price"]), ("PE", r["pe_strike"], r["pe_price"])):
        v = lt.get((name, int(strike), opt))
        out.append((opt, None if v is None else round(v - bep_, 2)))
    return out


def card_box(title, icon=None):
    """One box of the card body (title on top, content below)."""
    col = ui.column().classes("items-center justify-start gap-0 px-2 py-1 min-w-[120px] flex-1 "
                              "border-r border-slate-700 last:border-r-0")
    with col:
        with ui.row().classes("items-center gap-1 no-wrap"):
            if icon:
                ui.icon(icon).classes("text-sm text-amber-5")
            ui.label(title).classes("text-sm opacity-60")
    return col


def exchange_sl_text(st):
    """The broker position's exchange SL for the card's Stoploss box (user, 1 Dec: a trailed SL was only shown in
    the Trailing box): ("Exchange SL-M 167.55 · trailed from 151.55", colour class) or None."""
    if not st:
        return None
    plan = st.get("plan") or {}
    candle = (plan.get("c_lvl") is not None or plan.get("c_ref")) and not plan.get("sl")
    if st.get("sl_trg") is None:
        if candle and not plan.get("max_sl") and st.get("fill") is not None and not st.get("closed"):
            return ("No exchange SL (safety SL-M OFF on Setup): only the candle close exits", "text-amber-5")
        return None
    trg, first = float(st["sl_trg"]), st.get("sl_first")
    trailed = positions.sl_reason({**st, "closed": ""}) == "Trailing SL" and first is not None \
        and trg > float(first) + 1e-9
    safety = candle and not trailed
    head = f"{st.get('sl_kind') or 'SL-M'} " + ("was " if st.get("closed") else "") + f"{trg:.2f}"
    return ("Exchange " + ("safety " if safety else "") + head
            + (f" \u00b7 trailed from {float(first):.2f}" if trailed else "")
            + (" (crash / app-down cover)" if safety and not st.get("closed") else "")
            + ("" if st.get("closed") or st.get("sl_id") else " \u00b7 not placed"),
            "text-green-5" if trailed else "text-blue-4")


def card_rule_box(name, r, kind, locked):
    """Target / Stoploss box: value of the row's own rule (click to edit, x to clear) or 'Set ...' link."""
    what = "Target" if kind == "tgt" else "Stoploss"
    rule = exit_rules.parse(r.get("c_" + kind))
    cfg = config.AUTO_ORDER[name]
    if kind == "tgt":
        d_type, d_val = engine.row_target(name, r)
    else:
        d_type, d_val = cfg["sl_type"], cfg["sl"]
    order = engine.row_order(r) if locked else None
    if order:                                         # show what was actually sent with the order
        prm = trade_tracker._params(order)
        if prm.get(kind) is not None:
            d_type, d_val = prm[kind + "_type"], prm[kind]
    sent_none = bool(order) and kind == "tgt" and exit_rules.is_none(rule)   # PR #48: sent with no target

    def on_set(new_rule):
        if engine.watches[name].set_custom(r["id"], kind, new_rule):
            engine.log(f"{name} Order Management row {r['id']}: {'SL' if kind == 'sl' else 'Target'} "
                       + (f"set to {exit_rules.describe(new_rule)}" if new_rule else "back to default"))
            engine.bump("watch")

    if order is not None:                             # ordered: the rule now in charge (an edit replaces it)
        o_rule = engine.order_rule(order, kind)
        editable = engine.order_rule_editable(order)

        def on_order_set(new_rule, oid=order["id"], entry=trade_tracker._f(order.get("entry"))):
            def apply(rule):
                engine.set_order_custom(oid, kind, rule)
                engine.bump("watch")
            guarded_sl_set(kind, new_rule, entry, apply)
        src = engine.sl_source(order) if kind == "sl" else None
        if src:                                       # the trailing SL is in charge (most recent setting, 1 Dec)
            st_b = engine._bk(order) or {}
            with card_box(what, "edit" if editable else None):
                with ui.row().classes("items-center gap-1 no-wrap"):
                    ui.icon("trending_up").classes("text-sm text-green-5")
                    v = ui.label(f"{st_b['sl_trg']:.2f}" if st_b.get("sl_trg") is not None else "--") \
                        .classes("text-lg font-bold")
                    if editable:
                        v.classes("cursor-pointer").tooltip("Set a new SL: it replaces the trailing SL")
                        v.on("click", lambda: rule_dialog(f"{what} (replaces the trailing SL)", kind, None,
                                                          on_order_set))
                ui.label(f"Trailing SL (set {src['since'][:5]}) \u00b7 exchange "
                         + (st_b.get("sl_kind") or "SL-M")).classes("text-xs font-bold text-green-5")
                if src["replaced"]:
                    ui.label(f"replaced: {src['replaced']}").classes("text-xs opacity-50 line-through")
            return
        with card_box(what, "edit" if editable else None):
            with ui.row().classes("items-center gap-1 no-wrap"):
                if o_rule:
                    ui.icon("candlestick_chart" if o_rule["type"] == "CANDLE" else "trending_flat").classes("text-sm")
                v = ui.label(f"{o_rule['value']:.2f}" if o_rule else
                             ("None" if sent_none else f"{d_val:g} {d_type}")) \
                    .classes("text-lg font-bold")
                if editable:
                    v.classes("cursor-pointer")
                    v.on("click", lambda: rule_dialog(f"{what} (app-watched)", kind, o_rule, on_order_set,
                                                      allow_none=True))
                    if o_rule:
                        ui.button(icon="close", on_click=lambda: on_order_set(None)) \
                            .props("flat dense round size=xs color=red") \
                            .tooltip("Remove the app rule")
            ui.label(exit_rules.describe(o_rule) + " \u00b7 app" if o_rule else
                     ("no target (trail / SL only)" if sent_none else "as sent")
                     + (" \u00b7 click to add an app rule" if editable else "")) \
                .classes("text-xs " + ("text-amber-5" if o_rule else "opacity-60"))
            if kind == "sl":
                exch = exchange_sl_text(engine._bk(order))
                if exch:
                    ui.label(exch[0]).classes("text-xs font-bold " + exch[1])
        return

    with card_box(what, "edit" if rule and not locked else None):
        if rule:
            with ui.row().classes("items-center gap-1 no-wrap"):
                ui.icon("block" if exit_rules.is_none(rule) else
                        "candlestick_chart" if rule["type"] == "CANDLE" else "trending_flat").classes("text-sm")
                v = ui.label("None" if exit_rules.is_none(rule) else f"{rule['value']:.2f}").classes("text-lg font-bold")
                if not locked:
                    v.classes("cursor-pointer")
                    v.on("click", lambda: rule_dialog(f"Edit {what}", kind, rule, on_set, allow_none=True))
                    ui.button(icon="close", on_click=lambda: on_set(None)) \
                        .props("flat dense round size=xs color=red").tooltip("Back to default")
            ui.label(exit_rules.describe(rule)).classes("text-xs text-amber-5")
        else:
            if locked:
                ui.label(f"{d_val:g} {d_type}").classes("text-lg font-bold")
                ui.label("as sent" if order else "Setup").classes("text-xs opacity-60")
            else:
                ui.label(f"Set {what}").classes("text-blue-5 font-medium cursor-pointer") \
                    .on("click", lambda: rule_dialog(f"Add {what}", kind, None, on_set, allow_none=True))
                ui.label(f"Default {d_val:g} {d_type} (Setup)").classes("text-xs opacity-60")


def trail_dialog(name, r, cur=None, on_save=None, note=None):
    """Trailing SL popup: ON/OFF, Type, Trigger, Point, Gap. Default: the card's own (before ordering). With
    on_save: a placed order's app-watched trailing SL (cur = its values)."""
    order_mode = on_save is not None
    cur = cur or engine.row_trail(name, r)
    with ui.context.client.layout, ui.dialog() as dlg, ui.card().style("width: 380px"):
        ui.label("App trailing SL for this order" if order_mode else "Trailing SL for this card").classes("text-lg font-bold")
        on = ui.switch("Trailing SL", value=cur["on"])
        with ui.column().classes("w-full gap-1") as fields:
            typ = ui.select(["LTP", "POINT"], value=cur["type"], label="Trail type").classes("w-full")
            with ui.row().classes("w-full no-wrap gap-2"):
                trig = ui.number("Trigger", value=cur["trigger"], min=0, step=1).classes("flex-1")
                point = ui.number("Point", value=cur["point"], min=0, step=1).classes("flex-1")
                gap = ui.number("Gap", value=cur["gap"], min=0, step=1).classes("flex-1")
            ui.label("Once the high reaches entry + Trigger, SL = high \u2212 Gap (in steps of Point); it never moves "
                     "down. Gap = Trigger moves the SL to cost at the trigger.").classes("text-xs opacity-70")
        fields.bind_visibility_from(on, "value")
        ui.label(note or "Moves this order's exchange SL up (modify), checked on the live LTP every 2 s.") \
            .classes("text-xs opacity-70")

        def save():
            if on.value:
                try:
                    t, pt, g = float(trig.value), float(point.value), float(gap.value)
                except (TypeError, ValueError):
                    ui.notify("Enter Trigger, Point and Gap.", type="negative")
                    return
                if min(t, pt, g) <= 0:
                    ui.notify("Trigger, Point and Gap must be above 0.", type="negative")
                    return
                if g > t:
                    ui.notify("Gap must not be larger than Trigger.", type="negative")
                    return
                trail = {"on": True, "type": typ.value, "trigger": t, "point": pt, "gap": g}
            else:
                trail = {**cur, "on": False}
            if order_mode:
                on_save(trail)
            else:
                engine.set_watch_trail(name, r["id"], trail)
            dlg.close()

        def use_setup():
            if order_mode:
                on_save(None)
            else:
                engine.set_watch_trail(name, r["id"], None)
            dlg.close()
        with ui.row().classes("w-full justify-between"):
            if order_mode:
                ui.button("Remove", on_click=use_setup).props("flat" + ("" if cur.get("on") else " disable"))
            else:
                ui.button("Use Setup", on_click=use_setup).props("flat" + ("" if r.get("c_trail") else " disable"))
            with ui.row().classes("gap-2"):
                ui.button("Close", on_click=dlg.close).props("color=red")
                enter_btn("Save", on_click=save)
    dlg.props("persistent")
    dlg.open()


def card_trail_box(name, r, locked):
    """Trailing box: the card's own trailing SL or Setup's; click to change until ordered. With a CANDLE SL the
    trail moves the exchange SL order. Once ordered: the trail can be added / changed while the order is open."""
    sl_rule = exit_rules.parse(r.get("c_sl"))
    order = engine.row_order(r) if locked else None
    own = bool(r.get("c_trail"))
    with card_box("Trailing", "edit" if not locked and own else None):
        if order:                                     # app trail if set, else what was actually sent
            prm = trade_tracker._params(order)
            st_o = engine._bk(order)                  # broker position: the trail lives in its plan (moves the SL)
            t = engine.order_trail(order)
            editable = engine.order_rule_editable(order)
            if t and st_o:
                v = ui.label(f"{t['trigger']:g} / {t['gap']:g}").classes("text-lg font-bold")
                lvl = positions.trail_level(t, st_o.get("fill"), st_o.get("high"))
                ui.label("moves the exchange SL" + (f" \u00b7 SL {lvl:g}" if lvl is not None else
                                                    f" \u00b7 step {t.get('step', 1):g}")
                         + (" \u00b7 click to change" if editable else "")).classes("text-xs text-amber-5")
            elif prm["trail"] and prm["is_sl"]:
                v = ui.label(f"{prm['trigger']:g} / {prm['gap']:g}").classes("text-lg font-bold")
                ui.label(f"as sent \u00b7 step {prm['step']:g}").classes("text-xs opacity-60")
            else:
                v = ui.label("OFF").classes("text-lg font-bold opacity-70")
                ui.label("as sent" + (" \u00b7 click to add" if editable else "")).classes("text-xs opacity-60")
            if editable:
                cur = {"on": True, "type": "LTP", "trigger": t["trigger"], "point": t.get("step", 1), "gap": t["gap"]} if t \
                    else {**engine.row_trail(name, r), "on": True}
                v.classes("cursor-pointer")
                v.on("click", lambda _e=None, cur=cur: trail_dialog(
                    name, r, cur=cur, on_save=lambda tr: engine.set_order_trail(order["id"], tr),
                    note="Replaces this order's trailing SL: it moves the exchange SL order (never down)."))
            return
        candle_sl = bool(sl_rule and sl_rule["type"] == "CANDLE")
        tr = engine.row_trail(name, r)
        src = "this card" if own else "Setup"
        if tr["on"]:
            v = ui.label(f"{tr['trigger']:g} / {tr['gap']:g}").classes("text-lg font-bold")
            sub = f"{src} \u00b7 {tr['type']} \u00b7 step {tr['point']:g}" + (" \u00b7 app (CANDLE SL)" if candle_sl else "")
        else:
            v = ui.label("OFF" if own or locked else "Set Trailing").classes(
                "text-lg font-bold opacity-70" if own or locked else "text-blue-5 font-medium")
            sub = f"{src}" + ("" if own else " (OFF)")
        if not locked:
            v.classes("cursor-pointer")
            v.on("click", lambda: trail_dialog(name, r))
        with ui.row().classes("items-center gap-1 no-wrap"):
            ui.label(sub).classes("text-xs " + ("text-amber-5" if own else "opacity-60"))
            if own and not locked:
                ui.button(icon="close", on_click=lambda: engine.set_watch_trail(name, r["id"], None)) \
                    .props("flat dense round size=xs color=red").tooltip("Back to Setup")


def edit_dialog(name, r):
    """Edit a WAITING row: level(s) and timeframe (pair: CE price, PE price, buffer)."""
    pair = r.get("kind") == "pair"
    with ui.context.client.layout, ui.dialog() as dlg, ui.card().style("width: 360px"):
        ui.label("Edit " + (CommonWatch.pair_title(r) if pair else f"{r['strike']} {r['opt']}")).classes("text-lg font-bold")
        price = ui.number("CE price" if pair else "Common price", value=r["ce_price"] if pair else r["price"],
                          min=0, step=0.05).classes("w-full")
        pe_price = ui.number("PE price", value=r.get("pe_price"), min=0, step=0.05).classes("w-full")
        buffer = ui.number("Buffer", value=r.get("buffer"), min=0, step=0.05).classes("w-full")
        pe_price.set_visibility(pair)
        buffer.set_visibility(pair)
        auto_on = bool(r.get("auto_open")) and r.get("auto") != "cross"
        tf = tf_radio(pair, auto_on, f"{r['tf_sec']}s" if r.get("tf_sec") else r["tf"])
        if pair and r.get("tf_sec") and not CommonWatch.sec_tf_ok(auto_on):
            ui.label(f"{r['tf_sec']} s works only with Auto order ON before {config.PAIR_AUTO_TO[:5]}: "
                     "1 min is selected.").classes("text-xs text-amber-5")
        trig = trig_toggle(r.get("trig_on") or "close")
        ui.label("Saving restarts the check from the candles before the row was added (arming starts again)."
                 ).classes("text-xs opacity-70")

        def save():
            try:
                p = float(price.value)
                pp = float(pe_price.value) if pair and pe_price.value else p
                b = float(buffer.value or 0) if pair else None
            except (TypeError, ValueError):
                ui.notify("Enter the price.", type="negative")
                return
            if p <= 0 or pp <= 0 or (b is not None and b < 0):
                ui.notify("Prices above 0; buffer 0 or more.", type="negative")
                return
            tf_min, tf_sec = tf_split(tf.value, auto_on)
            if engine.edit_watch(name, r["id"], tf_min, p, pp, b, trig.value, tf_sec):
                dlg.close()
            else:
                ui.notify("Only a WAITING row can be edited.", type="warning")
                dlg.close()
        with ui.row().classes("w-full justify-end gap-2"):
            ui.button("Close", on_click=dlg.close).props("color=red")
            enter_btn("Save", on_click=save)
    dlg.open()


LIVE_TIP = "Order open: square off or cancel it first"


def delete_button(name, r, icon, props):
    """The card's Delete button: locked while its order is live (user, 9 Dec: a card was deleted by accident with
    its order open)."""
    live = engine.row_order_live(r)
    b = ui.button(icon=icon, on_click=lambda _e, r=r: confirm_delete(name, r)).props(props)
    b.tooltip(LIVE_TIP if live else "Delete row")
    b.set_enabled(not live)
    return b


def confirm_delete(name, r):
    if engine.row_order_live(r):
        ui.notify(LIVE_TIP + " (then the card can be deleted).", type="warning")
        return
    order = engine.row_order(r)
    with ui.context.client.layout, ui.dialog() as dlg, ui.card().style("width: 440px"):
        ui.label("Delete this row?").classes("text-lg font-bold")
        if r.get("order_status") == "PENDING":
            ui.label("Its pending entry stops (nothing was sent yet).").classes("text-sm opacity-70")
        if order is not None:
            ui.label("Its order stays in Order Details.").classes("text-sm opacity-70")

        async def go():
            dlg.close()
            if not await engine.delete_watch(name, r["id"]):
                ui.notify(LIVE_TIP + ".", type="warning")
        with ui.row().classes("w-full justify-end gap-2"):
            ui.button("Cancel", on_click=dlg.close).props("flat")
            enter_btn("Delete", on_click=go).props("color=red")
    dlg.open()


def cancel_limit_dialog(order_id):
    """Confirm cancelling this order's unfilled Limit / Stop-limit entry (by its order ID)."""
    o = next((x for x in engine.order_log if x["id"] == order_id), None)
    if o is not None and engine._bk(o):
        cancel_entry_dialog(o)


def modify_entry_dialog(order_id):
    """Modify a waiting broker Limit / Stop-limit entry in place: lots, trigger (Stop-limit not triggered yet),
    limit price. Same checks as at the place button; a plain Limit above the LTP asks first."""
    o = next((x for x in engine.order_log if x["id"] == order_id), None)
    if not o or not engine.entry_modifiable(o):
        ui.notify("This order can't be modified any more.", type="warning")
        return
    st = engine._bk(o)
    lot = int(config.INDEXES.get(o["index"], {}).get("lot_size", 1) or 1)
    stop = st.get("etype") == bk.SL
    trig_on = stop and not st.get("triggered")
    ltp = engine.option_ltp.get(engine._opt_key(o))
    cur_lots = int(trade_tracker._f(o.get("qty")) or 0) or int(st.get("units", 0)) // lot
    sym = market_utils.option_symbol(o["index"], o.get("expiry") or engine.monitors[o["index"]].expiry,
                                     o["strike"], o["opt"])
    with ui.context.client.layout, ui.dialog() as dlg, ui.card().style("width: 440px"):
        ui.label("Modify order " + sym).classes("text-lg font-bold")
        ui.label(f"{positions.entry_text(st)} · LTP {ltp:.2f}" if ltp is not None else
                 positions.entry_text(st)).classes("text-sm")
        if st.get("fill") is not None:
            ui.label(f"{st['fill_qty'] // lot} lot(s) already filled at {st['fill']:.2f}: lots can't go below that.") \
                .classes("text-sm text-amber-5")
        lots = ui.number("Lots", value=cur_lots, min=1, step=1, precision=0).classes("w-full")
        with ui.row().classes("w-full no-wrap gap-2"):
            trig = ui.number("Trigger (LTP rises to)", value=st.get("etrig") or None, step=0.05, format="%.2f") \
                .classes("flex-1") if trig_on else None
            limit = ui.number("Limit price", value=st.get("eprice") or None, step=0.05, format="%.2f").classes("flex-1")
        if stop and not trig_on:
            ui.label("Already triggered: it is now a limit order, so only the limit and lots can change.") \
                .classes("text-xs opacity-70")
        ui.label("Changes this order in place by its order ID (broker modify). If the broker refuses, the old order "
                 "stays as it was.").classes("text-xs opacity-70")
        msg = ui.label("").classes("text-sm text-red-5")

        async def send():
            res_ok, text = await engine.modify_entry(o["id"], lots.value, trig.value if trig else None, limit.value)
            if res_ok:
                dlg.close()
            else:
                msg.set_text(text)

        async def save():
            why = engine.check_modify(o, lots.value, trig.value if trig else None, limit.value, ltp)
            if why:
                msg.set_text(why)
                return
            if not stop and ltp is not None and float(limit.value) > ltp:
                with ui.dialog() as warn, ui.card():
                    ui.label("This limit fills immediately").classes("text-lg font-bold")
                    ui.label(f"A BUY limit {float(limit.value):.2f} is above the LTP {ltp:.2f}: it buys at once, at the "
                             f"market price or better.").classes("text-sm")

                    async def anyway():
                        warn.close()
                        await send()
                    with ui.row().classes("w-full justify-end gap-2"):
                        ui.button("Cancel", on_click=warn.close).props("flat")
                        enter_btn("Send anyway", on_click=anyway).props("color=orange-9")
                warn.open()
                return
            await send()
        with ui.row().classes("w-full justify-end gap-2"):
            ui.button("Close", on_click=dlg.close).props("flat")
            enter_btn("Modify", icon="edit_note", on_click=save).props("color=primary")
    dlg.open()


def cancel_entry_dialog(o):
    """Confirm the cancel of a broker Limit / Stop-limit entry (PR 4): by its order ID, this order only."""
    st = engine._bk(o)
    if not engine.entry_cancellable(o):
        return
    sym = market_utils.option_symbol(o["index"], o.get("expiry") or engine.monitors[o["index"]].expiry, o["strike"], o["opt"])
    with ui.context.client.layout, ui.dialog() as dlg, ui.card().style("width: 440px"):
        ui.label("Cancel order " + sym).classes("text-lg font-bold")
        ui.label(f"{positions.entry_text(st)} \u00b7 {engine.order_label(o)} \u00b7 {o.get('status')}").classes("text-sm")
        if st.get("fill") is not None:
            ui.label(f"{st['fill_qty']} already filled at {st['fill']:.2f}: only the rest is cancelled; the filled part "
                     "keeps its exchange SL.").classes("text-sm text-amber-5")
        ui.label("Cancels this order by its order ID within about 2 s. Other orders on this option are not touched.") \
            .classes("text-xs opacity-70")

        async def go():
            dlg.close()
            await engine.cancel_limit(o["id"])
        with ui.row().classes("w-full justify-end gap-2"):
            ui.button("Close", on_click=dlg.close).props("flat")
            enter_btn("Cancel order", icon="cancel", on_click=go).props("color=orange-9")
    dlg.open()


def square_off_dialog(order_id):
    """Confirm a manual square-off; lists every open order on the same option (closed together)."""
    o = next((x for x in engine.order_log if x["id"] == order_id), None)
    if not o:
        return
    retry = str(o.get("sq") or "").startswith("FAILED")
    lots = engine.open_lots(o) or trade_tracker._f(o.get("qty")) or 1       # after partial exits: what stays
    units = lots * config.INDEXES.get(o["index"], {}).get("lot_size", 1)
    entry, ltp = trade_tracker._f(o.get("entry")), trade_tracker._f(o.get("ltp_live"))
    pnl = (ltp - entry) * units if entry is not None and ltp is not None else None
    sym = market_utils.option_symbol(o["index"], o.get("expiry") or engine.monitors[o["index"]].expiry, o["strike"], o["opt"])
    with ui.context.client.layout, ui.dialog() as dlg, ui.card().style("width: 440px"):
        ui.label(("Retry square off " if retry else "Square off ") + sym).classes("text-lg font-bold")
        with ui.grid(columns=2).classes("w-full gap-x-6 gap-y-1 text-sm"):
            for k, v in (("Order", engine.order_label(o)), ("Mode", o.get("status")), ("Quantity", f"{lots:g} lot(s)"),
                         ("Entry", f"{entry:.2f}" if entry is not None else "--"),
                         ("LTP", f"{ltp:.2f}" if ltp is not None else "--"),
                         ("Approx. P&L", f"\u20b9{pnl:,.2f}" if pnl is not None else "--")):
                ui.label(k).classes("opacity-60")
                ui.label(str(v)).classes("font-medium")
        ui.label("Exits THIS order only: its exchange SL order becomes MARKET (or a market SELL without one) within "
                 "about 2 s. Other orders on the same option stay. Not blocked by Pause algo, max trades or max loss."
                 + (" Dry run: the paper broker fills it at the LTP." if o.get("status") == "DRY RUN" else "")
                 ).classes("text-xs opacity-70")

        async def go():
            dlg.close()
            await engine.square_off(o["id"])
        with ui.row().classes("w-full justify-end gap-2"):
            ui.button("Cancel", on_click=dlg.close).props("flat")
            enter_btn("Retry square off" if retry else "Square off", icon="logout", on_click=go).props("color=red")
    dlg.open()


def closed_outside_dialog(order_id):
    """Decision 71: the position was closed in the Upstox app; close the order here WITHOUT sending a SELL."""
    o = next((x for x in engine.order_log if x["id"] == order_id), None)
    if not o or not engine.outside_closable(o):
        ui.notify("This order is not open.", type="warning")
        return
    st = engine._bk(o) or {}
    same_mode = st.get("mode") == config.BROKER_MODE
    found = engine.outside_fill_price(o)
    ltp = engine.option_ltp.get(engine._opt_key(o))
    if ltp is None:
        ltp = trade_tracker._f(o.get("ltp_live"))
    start = found if found is not None else ltp
    sym = market_utils.option_symbol(o["index"], o.get("expiry") or engine.monitors[o["index"]].expiry, o["strike"], o["opt"])
    with ui.context.client.layout, ui.dialog() as dlg, ui.card().style("width: 460px"):
        ui.label("Closed in Upstox " + sym).classes("text-lg font-bold")
        ui.label(f"{engine.order_label(o)} · {engine.open_lots(o) or '?'} lot(s) held by the app · entry "
                 f"{st.get('fill') if st.get('fill') is not None else '--'}").classes("text-sm")
        price = ui.number("Exit price (your SELL in Upstox)", value=start, min=0, step=0.05, format="%.2f") \
            .classes("w-full")
        ui.label(("Your SELL in the Upstox order book: avg " + f"{found:.2f}" if found is not None
                  else "No SELL of yours found in the last Upstox order book read: LTP shown, type your fill price.")
                 ).classes("text-xs opacity-70")
        ui.label("Use this when you sold this position in the Upstox app. NO SELL is sent: "
                 + ("the app cancels its exchange SL order (by order ID) on the next tick and marks the order "
                    "EXITED · Closed in Upstox." if same_mode else
                    f"this is a {str(st.get('mode', '?')).upper()} order and the app is in another mode, so it "
                    "can't cancel its SL: cancel that SL order in the Upstox app yourself.")
                 + " If you did NOT close it in Upstox, use Square off instead.").classes("text-xs opacity-70")

        def go():
            why = engine.close_outside(o["id"], price.value)
            if why:
                ui.notify(f"Not marked: {why}", type="negative")
                return
            dlg.close()
            ui.notify(f"{sym}: marked Closed in Upstox - no SELL sent", type="positive")
        with ui.row().classes("w-full justify-end gap-2"):
            ui.button("Cancel", on_click=dlg.close).props("flat")
            enter_btn("Mark closed (no SELL)", icon="task_alt", on_click=go).props("color=blue-grey-8")
    dlg.open()


def partial_exit_dialog(order_id):
    """Sell part of an open order's lots now (BEP Upstox): market SELL, the exchange SL is lowered first."""
    o = next((x for x in engine.order_log if x["id"] == order_id), None)
    if not o or not engine.partial_exitable(o):
        ui.notify("Partial exit needs an open order with 2 or more lots and nothing else running.", type="warning")
        return
    held = engine.open_lots(o)
    lot = config.INDEXES.get(o["index"], {}).get("lot_size", 1)
    entry = (engine._bk(o) or {}).get("fill")
    if entry is None:
        entry = trade_tracker._f(o.get("entry"))
    sym = market_utils.option_symbol(o["index"], o.get("expiry") or engine.monitors[o["index"]].expiry, o["strike"], o["opt"])
    with ui.context.client.layout, ui.dialog() as dlg, ui.card().style("width: 440px"):
        ui.label("Partial exit " + sym).classes("text-lg font-bold")
        lots = ui.number(f"Lots to close (1 to {held - 1}; {held} open)", value=1, min=1, max=held - 1, step=1,
                         precision=0).classes("w-full")
        info = ui.label("").classes("text-sm")

        def refresh(_e=None):
            ltp = engine.option_ltp.get(engine._opt_key(o))
            if ltp is None:
                ltp = trade_tracker._f(o.get("ltp_live"))
            n = int(lots.value or 0)
            pnl = (ltp - entry) * n * lot if entry is not None and ltp is not None and n else None
            info.set_text(f"Entry {entry if entry is not None else '--'} · LTP {ltp if ltp is not None else '--'} · "
                          f"close {n} lot(s), {held - n} stay · approx. P&L of the closed part "
                          + (f"\u20b9{pnl:,.2f}" if pnl is not None else "--"))
        lots.on_value_change(refresh)
        refresh()
        ui.label("Sends a MARKET SELL for these lots (this order only). The exchange SL's quantity is lowered to "
                 "what stays FIRST, so it can never sell more than you hold. Target / trail / SL then act on the "
                 "lots that stay. Not blocked by Pause algo, max trades or max loss."
                 + (" Dry run: the paper broker fills it at the LTP." if o.get("status") == "DRY RUN" else "")
                 ).classes("text-xs opacity-70")

        def go():
            try:
                n = int(lots.value)
            except (TypeError, ValueError):
                ui.notify("Enter the lots to close.", type="negative")
                return
            if not 1 <= n < held:
                ui.notify(f"Choose 1 to {held - 1} lots (Square off closes all {held}).", type="negative")
                return
            why = engine.partial_exit(o["id"], n)
            if why:
                ui.notify(f"Partial exit not sent: {why}", type="negative")
                return
            dlg.close()
            ui.notify(f"Partial exit: selling {n} lot(s) of {sym}; {held - n} stay.", type="positive")
        with ui.row().classes("w-full justify-end gap-2"):
            ui.button("Cancel", on_click=dlg.close).props("flat")
            enter_btn("Close these lots", icon="content_cut", on_click=go).props("color=deep-orange-8")
    dlg.open()


def square_off_all_dialog():
    opens = [o for o in engine.order_log if engine.is_open(o)]
    with ui.context.client.layout, ui.dialog() as dlg, ui.card().style("width: 440px"):
        ui.label("Square off ALL open orders").classes("text-lg font-bold")
        if not opens:
            ui.label("No open orders.").classes("text-sm opacity-70")
            ui.button("Close", on_click=dlg.close).props("flat")
            dlg.open()
            return
        for o in opens:
            ui.label(f"\u2022 {o['index']} {o['strike']}{o['opt']} \u2014 {engine.order_label(o)} ({o['status']})") \
                .classes("text-sm")
        ui.label("One squareoff_position per option. Not blocked by Pause algo, max trades or max loss.") \
            .classes("text-xs opacity-70")

        async def go():
            dlg.close()
            res = await engine.square_off_all()
            ui.notify(f"Square off all: {len(res)} option(s) sent.", type="warning")
        with ui.row().classes("w-full justify-end gap-2"):
            ui.button("Cancel", on_click=dlg.close).props("flat")
            enter_btn("Square off all", icon="logout", on_click=go).props("color=red")
    dlg.open()


def confirm_same_option(name, r, then):
    """Warn before ordering an option that already has an open order (one square-off closes both)."""
    if r.get("kind") == "pair" and not r.get("opt"):
        return then()
    opens = engine.open_on_option(name, r.get("strike"), r.get("opt"))
    if not opens:
        return then()
    with ui.context.client.layout, ui.dialog() as dlg, ui.card().style("width: 420px"):
        ui.label(f"{r['strike']}{r['opt']} is already open").classes("text-lg font-bold")
        for o in opens:
            ui.label("\u2022 " + engine.order_label(o)).classes("text-sm")
        ui.label("Each order keeps its own SL and exits on its own.").classes("text-sm opacity-70")

        async def go():
            dlg.close()
            res = then()
            if hasattr(res, "__await__"):
                await res
        with ui.row().classes("w-full justify-end gap-2"):
            ui.button("Cancel", on_click=dlg.close).props("flat")
            enter_btn("Continue", on_click=go).props("color=orange-9")
    dlg.open()


def entry_price_box(name, r, pending):
    """Entry Price before ordering: empty = market at the click; a price = wait for the LTP (arrow = direction)."""
    price, direction = r.get("entry_price"), r.get("entry_dir")
    if pending:
        p = r["pending"]
        if p.get("watch"):                                # decision 114: market order when another strike touches
            w = p["watch"]
            if p.get("wait"):                              # decision 120: late close, waiting for the pullback
                sign = "\u2264 " if p["dir"] == "close_above" else "\u2265 "
                ui.label(f"{w['strike']}{w['opt']} closed {p['wait']['close']:g}: too far past {p['price']:g}") \
                    .classes("text-sm font-bold text-amber-5")
                ui.label(f"waiting for it to come back to {sign}{p['wait']['to']:g}, then market order") \
                    .classes("text-xs text-amber-5")
                return
            ui.label(f"waits for {w['strike']}{w['opt']} " + exit_rules.touch_text(p["dir"], p.get("tf"))
                     + f"{p['price']:g}").classes("text-sm font-bold text-amber-5")
            ui.label(f"market order \u00b7 armed {p['armed_at']}").classes("text-xs text-amber-5")
            return
        with ui.row().classes("items-center gap-1 no-wrap"):
            ui.label(f"{p['price']:.2f}").classes("text-lg font-bold text-amber-5")
            ui.icon("south" if p["dir"] == "below" else "north").classes("text-amber-5")
        ui.label(f"waiting \u00b7 armed {p['armed_at']}").classes("text-xs text-amber-5")
        return
    if r.get("source") != "manual":                   # Same strike / Pair / \u2b50: Strategy or Limit
        tg = ui.toggle({"strategy": "Strategy", "limit": "Limit", "stoplimit": "Stop-limit"}, value=card_mode(r)).props("dense no-caps size=sm")
        def mode_changed(e, tg=tg):
            if e.value == card_mode(r):
                return
            if e.value == "stoplimit":                # ask the trigger / limit first (PR #45)
                stoplimit_dialog(name, r, on_cancel=lambda: tg.set_value(card_mode(r)))
                return
            engine.set_watch_mode(name, r["id"], e.value if e.value != "strategy" else None)
        tg.on_value_change(mode_changed)
    w = r.get("entry_watch")
    if w:                                             # decision 114: market entry when another strike touches
        ui.label(f"{w['strike']}{w['opt']} " + exit_rules.touch_text(w["dir"], w.get("tf")) + f"{w['level']:g}") \
            .classes("text-lg font-bold text-amber-5")
        ui.label("market order when it touches, armed by \u26a1").classes("text-xs text-amber-5")
        return
    if engine.is_stop(r):                             # stop-limit (SL BUY at the exchange): trigger + limit
        t0, p0 = engine.stop_prices(r)
        lbl = ui.label(f"{t0:.2f} \u2192 {p0:.2f}" if t0 else "leg \u2192 +%g" % config.STOP_LIMIT_GAP) \
            .classes("text-base font-bold cursor-pointer underline decoration-dotted whitespace-nowrap") \
            .tooltip("Click to change the trigger / limit")
        lbl.on("click", lambda: stoplimit_dialog(name, r))
        ui.label("STOP-LIMIT at \u26a1: trigger \u2192 limit" if t0 else "STOP-LIMIT at the fired leg's price") \
            .classes("text-xs text-amber-5")
        return
    if r.get("entry_mode") == "limit":                # limit order: a price, no direction
        manual = r.get("source") == "manual"
        inp = ui.number(value=price, min=0.05, step=0.05, placeholder="" if manual else "level") \
            .props("dense borderless input-class=text-center").classes("w-20 text-lg font-bold")

        def save_limit(_e=None):
            if not engine.set_watch_entry(name, r["id"], inp.value):
                ui.notify("A limit card needs a price above 0.", type="warning")
                inp.set_value(r.get("entry_price"))
        inp.on("blur", save_limit)
        inp.on("keydown.enter", save_limit)
        ui.label("LIMIT order at \u26a1" if price or manual else "LIMIT at the fired leg's price") \
            .classes("text-xs text-amber-5")
        return
    if not direction and price:
        ltp = engine.row_live_ltp(name, r)
        direction = ("below" if price <= ltp else "above") if ltp is not None else None
    with ui.row().classes("items-center gap-0 no-wrap"):
        inp = ui.number(value=price, min=0, step=0.05, placeholder="Market") \
            .props("dense borderless input-class=text-center").classes("w-20 text-lg font-bold")

        def save(_e=None):
            engine.set_watch_entry(name, r["id"], inp.value, r.get("entry_dir"))
        inp.on("blur", save)
        inp.on("keydown.enter", save)
        if price:
            def flip():
                engine.set_watch_entry(name, r["id"], price, "above" if direction == "below" else "below")
            ui.button(icon="south" if direction == "below" else "north" if direction == "above" else "swap_vert",
                      on_click=flip).props("flat dense round size=sm color=amber") \
                .tooltip("At or below (dip) / at or above (breakout). Click to flip." +
                         ("" if r.get("entry_dir") else " Automatic from the LTP."))
    sign = {"below": "\u2264 ", "above": "\u2265 "}.get(direction, "")
    ui.label("market at \u26a1" if not price else f"wait LTP {sign}price, then market").classes("text-xs opacity-60")


def order_card(name, r, place, live, note=None):
    """One Order Management row as a card. `live` collects callbacks that refresh LTP / Entry / P&L / status."""
    order = engine.row_order(r)
    state = card_state(r, order)
    done = (r.get("order_status") or "") in ORDER_DONE
    pending = r.get("order_status") == "PENDING"
    locked = done
    glow = {"TRIGGERED": "om-trig", "FAILED": "om-fail"}.get(state, "")   # TRIGGERED: waiting for \u26a1 (pulses)
    with ui.card().classes("w-full gap-2 " + glow):
        with ui.row().classes("w-full items-center justify-between no-wrap"):
            with ui.row().classes("items-center gap-2"):
                fired = r.get("kind") == "pair" and r.get("opt")   # a Pair leg fired: only that leg is shown
                ui.label(card_symbol(name, r)).classes("mono font-bold " + ("text-xl" if fired else "text-md"))
                ui.badge("Buy").props("color=green-9 text-color=green-2")
                if r.get("product") == "D":                       # decision 77
                    ui.badge("DELIVERY" + (" · carried" if r.get("carried") else "")).props("color=deep-purple-7") \
                        .tooltip("Held overnight: the exchange SL is placed again each morning at its last level; "
                                 f"on its expiry day it exits at {config.EOD_EXIT_TIME} like Intraday.")
                else:
                    ui.badge("INTRADAY").props("color=grey-8")
                if r.get("source") != "manual":
                    ui.badge(CommonWatch.tf_badge(r)).props("color=grey-8").tooltip(TF_TIP)
                if r.get("source") == "star":
                    ui.badge(f"\u2b50 {r.get('trig_time', '')}").props("color=amber-9")
                if r.get("source") == "manual":
                    ui.badge("Manual entry").props("color=indigo-7")
                bar = ui.element("span").classes("bep-bar text-sm font-medium mono")   # text drawn by bepClock.bars
                bar.props("data-tf=0").tooltip("Countdown to the close of the bar that decides a CANDLE SL / Target "
                                               "(else the card's timeframe, else 5 min); bars from 09:15, amber "
                                               "in the last 30 s")
                if r.get("kind") == "pair" and r.get("opt"):
                    ol = CommonWatch.opp_leg(r)
                    ui.badge(f"{r['opt']} fired" + (f" \u00b7 opp {ol[1]}{ol[0]}" if ol else "")).props("color=grey-8") \
                        .tooltip(f"{CommonWatch.pair_title(r)} \u00b7 the other leg is still watched for the "
                                 "opponent rule before \u26a1 (FAILED); after the order only its own SL / Target / trail")
                if r.get("kind") == "pair" and r.get("auto") != "cross":
                    ui.badge("Pair").props("color=blue-grey-7")
                if note:
                    ui.badge(note).props("color=orange-9").tooltip(
                        "A \u2b50 card and a Pair card are on the same option: placing both buys it twice "
                        "(the 'option already open' check still asks at \u26a1).")
                if r.get("auto") == "cross":
                    ui.badge(f"BEP cross {r.get('trig_time', '')}").props("color=teal-8") \
                        .tooltip("Added automatically by BEP Support > BEP Pair cross (prices = BEPs, buffer 0)")
                if r.get("trig_how") == "auto" or r.get("auto_fire"):
                    how = (" \u00b7 opened above" if r.get("auto_how") == "opened" else
                           " \u00b7 near price" if r.get("auto_how") == "near" else
                           f" \u00b7 {r.get('auto_tf')} close" if r.get("auto_how") == "close" else
                           " \u00b7 Pair rule" if r.get("auto_fire") else " \u00b7 LTP")
                    ui.badge(f"AUTO {r.get('trig_time', '')}{how}").props("color=deep-orange-8") \
                        .tooltip("Ordered by itself: " + CommonWatch.auto_why(r))
                elif r.get("kind") == "pair" and r.get("auto") != "cross" and r["status"] == "watching":
                    ui.switch("Auto order", value=bool(r.get("auto_open")),
                              on_change=lambda e, rid=r["id"]: engine.set_watch_auto(name, rid, e.value)) \
                        .props("dense color=deep-orange").classes("text-xs").tooltip(AUTO_TIP)
            with ui.row().classes("items-center gap-2 no-wrap"):
                chip = ui.badge(state).props(f"color={_chip_colour(state)}").classes("text-sm px-2 py-1")
                if order is not None and (engine.is_open(order) or str(order.get("sq") or "").startswith("FAILED")) \
                        and r["status"] != "exited":
                    retry = str(order.get("sq") or "").startswith("FAILED")
                    ui.button("Retry square off" if retry else "Square off", icon="logout",
                              on_click=lambda: square_off_dialog(order["id"])) \
                        .props("dense unelevated no-caps color=red-8").tooltip("Exit this position now (market)")
                    if engine.partial_exitable(order):
                        ui.button("Partial exit", icon="content_cut",
                                  on_click=lambda: partial_exit_dialog(order["id"])) \
                            .props("dense unelevated no-caps color=deep-orange-8") \
                            .tooltip("Close some of the lots now (market); the rest stays with its SL")
                    if engine.outside_closable(order):
                        ui.button("Closed in Upstox", icon="task_alt",
                                  on_click=lambda: closed_outside_dialog(order["id"])) \
                            .props("dense flat no-caps color=blue-grey-5") \
                            .tooltip("You sold it in the Upstox app: close it here without a SELL (the app's "
                                     "exchange SL is cancelled)")
                if order is not None and engine.entry_modifiable(order):
                    ui.button("Modify", icon="edit_note", on_click=lambda: modify_entry_dialog(order["id"])) \
                        .props("dense unelevated no-caps color=primary") \
                        .tooltip("Change the lots / trigger / limit of this waiting order (in place)")
                if order is not None and engine.entry_cancellable(order):
                    ui.button("Cancel order",
                              icon="cancel", on_click=lambda: cancel_limit_dialog(order["id"])) \
                        .props("dense unelevated no-caps color=orange-9") \
                        .tooltip("Cancel this order's unfilled Limit / Stop-limit entry (by its order ID)")
                if pending:
                    ui.button("Cancel pending", icon="block",
                              on_click=lambda: engine.cancel_watch_entry(name, r["id"])) \
                        .props("dense unelevated no-caps color=orange-9").tooltip("Stop waiting for the entry price")
                else:
                    can_place = r["status"] == "triggered" and not done
                    b = ui.button(icon="bolt", on_click=lambda _e, i=r["id"]: place(i)) \
                        .props("dense unelevated color=" + ("green" if can_place else "grey-8"))
                    b.tooltip("Send a STOP-LIMIT order: trigger %.2f, limit %.2f" % engine.stop_prices(r)
                              if engine.stop_prices(r)[0] else
                              f"Send a LIMIT order at {engine.limit_price(r):.2f}" if r.get("entry_mode") == "limit"
                              and engine.limit_price(r) else "Send a LIMIT order" if r.get("entry_mode") == "limit" else
                              f"Arm: send when LTP reaches {r['entry_price']:.2f}" if r.get("entry_price")
                              else "Place order now (market)")
                    b.set_enabled(can_place)
                delete_button(name, r, "close", "dense unelevated color=red")
                can_edit = r["status"] == "watching" and r.get("source") != "star" and not r.get("order_status")
                e = ui.button(icon="edit", on_click=lambda: edit_dialog(name, r)) \
                    .props("dense unelevated color=" + ("primary" if can_edit else "grey-8"))
                e.tooltip("Edit level / timeframe")
                e.set_enabled(can_edit)

        with ui.row().classes("w-full no-wrap items-stretch overflow-x-auto"):
            entry_lbl = None
            editable = not done and not pending and r["status"] not in ("failed", "exited", "expired")
            entry_sub = None
            ev0 = positions.entry_view(engine._bk(order)) if done and order is not None else None
            with card_box("Entry" if ev0 and not ev0["filled"] else "Entry (filled)" if done else "Entry Price",
                          "edit" if editable else None):
                if done or r["status"] in ("failed", "exited", "expired"):
                    entry_lbl = ui.label("--").classes("text-lg font-bold whitespace-nowrap")
                    entry_sub = ui.label("").classes("text-xs opacity-70")
                else:
                    entry_price_box(name, r, pending)
            with card_box("Quantity"):
                if locked:
                    q_all = int(trade_tracker._f(order.get("qty")) or 0) if order else engine.row_qty(name, r)
                    st_o = engine._bk(order) if order else None
                    if st_o and st_o.get("out_qty") and engine.is_open(order):   # after partial exits
                        ui.label(f"{q_all} → {engine.open_lots(order)}").classes("text-lg font-bold")
                        ui.label("lots open").classes("text-xs opacity-60")
                    else:
                        ui.label(str(q_all)).classes("text-lg font-bold")
                else:
                    q = ui.number(value=engine.row_qty(name, r), min=1, step=1, precision=0) \
                        .props("dense borderless input-class=text-center").classes("w-16 text-lg font-bold")
                    q.on("blur", lambda _e, q=q: q.value and engine.set_watch_qty(name, r["id"], int(q.value)))
                    q.on("keydown.enter", lambda _e, q=q: q.value and engine.set_watch_qty(name, r["id"], int(q.value)))
                if not (locked and order and (engine._bk(order) or {}).get("out_qty") and engine.is_open(order)):
                    ui.label("lots").classes("text-xs opacity-60")
            with card_box("P&L"):
                pnl_lbl = ui.label("--").classes("text-lg font-bold")
                pts_lbl = ui.label("").classes("text-xs opacity-70 whitespace-pre-line")
            with card_box("LTP"):
                ltp_lbl = ui.label("--").classes("text-lg font-bold whitespace-pre-line text-center leading-tight")
                opp_lbl = ui.label("").classes("text-xs text-center leading-tight")
                opp_lbl.set_visibility(CommonWatch.opp_leg(r) is not None and r["status"] == "triggered")
            gap_row = None
            if r.get("source") == "manual":
                with card_box(level_name(r)):
                    mt = manual_type(r)
                    ui.label(mt).classes("text-lg font-bold")
                    ui.label({"Limit": "SL / Target by the app",
                              "Stop-limit": f"at LTP \u2265 {r.get('entry_trigger') or 0:.2f}, limit "
                                            f"{r.get('entry_price') or 0:.2f} \u00b7 SL / Target by the app",
                              "Price": "waits for the price, then market",
                              "Market": "market order at \u26a1"}[mt]).classes(
                        "text-xs " + ("text-amber-5" if mt in ("Limit", "Stop-limit") else "opacity-60"))
            elif r.get("auto") == "cross":                 # BEP Pair cross row: each leg's BEP and live LTP - BEP
                with card_box("BEP"):
                    gap_row = []
                    for o in ((r["opt"],) if r.get("opt") else ("CE", "PE")):
                        with ui.row().classes("items-center gap-2 no-wrap"):
                            ui.label(f"{o} {r[o.lower() + '_price']:.2f}").classes("text-base font-bold whitespace-nowrap")
                            gap_row.append(ui.label("").classes("text-xs font-bold whitespace-nowrap"))
                    ui.label(f"{r['opt']} closed above · {CommonWatch.tf_badge(r)} · buffer {r['buffer']:g}").classes("text-xs opacity-60")
            else:
                with card_box(level_name(r)):
                    with ui.row().classes("items-center gap-1 no-wrap"):
                        ui.icon("show_chart").classes("text-sm")
                        if r.get("kind") == "pair" and r.get("opt") and r["pe_price"] != r["ce_price"]:
                            ui.label(f"{r['opt']} {r[r['opt'].lower() + '_price']:g}") \
                                .classes("text-lg font-bold whitespace-nowrap")
                        elif r.get("kind") == "pair" and r["pe_price"] != r["ce_price"]:
                            ui.label(f"CE {r['ce_price']:g} · PE {r['pe_price']:g}") \
                                .classes("text-base font-bold whitespace-nowrap")
                        else:
                            ui.label(f"{(r['ce_price'] if r.get('kind') == 'pair' else r['price']):.2f}") \
                                .classes("text-lg font-bold")
                        ui.icon("arrow_upward").classes("text-sm")
                    ui.label(("LTP above (live)" if r.get("trig_on") == "ltp" else "close above") + f" · {CommonWatch.tf_badge(r)}"
                             + (f" · buffer {r['buffer']:g}" if r.get("kind") == "pair" else "")).classes("text-xs opacity-60")
            card_rule_box(name, r, "tgt", locked)
            card_rule_box(name, r, "sl", locked)
            card_trail_box(name, r, locked)

        ui.separator()
        with ui.row().classes("w-full items-center gap-6 text-sm"):
            with ui.row().classes("items-center gap-1 no-wrap"):
                ui.icon("schedule").classes("text-blue-5")
                try:
                    created = datetime.fromisoformat(r["added_at"]).strftime("%Y-%m-%d %H:%M:%S")
                except (KeyError, ValueError):
                    created = "--"
                ui.label(f"Created {created}").classes("opacity-80")
            ui.label(CommonWatch.status_text(r)).classes("opacity-80")
            if r.get("order_status"):
                ui.label(f"Order: {r['order_status']}" + (f" · {order.get('time', '')}" if order else "")).classes("opacity-80")
            exit_lbl = ui.label("").classes("font-medium")

    def refresh():
        o = engine.row_order(r)
        ltp_lbl.set_text(card_ltp_text(name, r).replace(" · ", "\n"))   # pair: CE and PE on two lines
        ot = opp_text(name, r)
        if ot:
            opp_lbl.set_text(ot[0])
            opp_lbl.classes(replace="text-xs text-center leading-tight " + ("text-red-4" if ot[1] else "opacity-70"))
        if gap_row is not None:
            gaps = [g for g in cross_bep_gaps(name, r) if not r.get("opt") or g[0] == r["opt"]]
            for lbl, (opt, gap) in zip(gap_row, gaps):
                lbl.set_text("--" if gap is None else f"{gap:+.2f} {'above' if gap >= 0 else 'below'}")
                lbl.classes(remove="text-green-5 text-red-5 opacity-60")
                lbl.classes(add="opacity-60" if gap is None else ("text-green-5" if gap >= 0 else "text-red-5"))
        if entry_lbl is not None:
            entry = o.get("entry") if o else None
            bst = engine._bk(o) if o else None
            if trade_tracker._f(entry) is None and bst and bst.get("fill") is not None:
                entry = bst["fill"]
            ev = positions.entry_view(bst)
            if ev and not ev["filled"]:                  # the typed limit price before the fill (user, 3 Dec)
                entry_lbl.set_text(ev["main"] or "--")
            else:
                entry_lbl.set_text(_num_text(entry) if o else "--")
            if entry_sub is not None:
                entry_sub.set_text(ev["sub"] if ev else "")
                entry_sub.classes(replace="text-xs " + ("text-amber-5" if ev and ev["waiting"] else "opacity-70"))
        pnl = trade_tracker._f(o.get("pnl")) if o else None
        pts = trade_tracker._f(o.get("points")) if o else None
        live = engine.open_pnl(o) if pnl is None else None   # open position: (LTP - Entry) x qty, every 2 s
        shown = pnl if pnl is not None else (live[1] if live else None)
        booked = engine.booked_pnl(o) if o else None   # partial exits: booked lots shown apart (user, 1 Dec)
        if booked and pnl is None:
            held = engine.open_pnl(o, booked=False)
            shown = held[1] if held else None
        pnl_lbl.set_text(f"{shown:,.2f}" if shown is not None else ("0" if o else "--"))
        pnl_lbl.classes(remove="text-green-5 text-red-5")
        if shown is not None:
            pnl_lbl.classes(add="text-green-5" if shown >= 0 else "text-red-5")
        txt = (f"{pts:+.2f} pts (exited {_num_text(o.get('exit'))})" if pts is not None else
               (f"{live[0]:+.2f} pts \u00b7 open" if live else ""))
        if booked:
            lots_open = engine.open_lots(o)
            txt = (f"Total incl. booked \u00b7 {txt}" if pnl is not None else
                   f"Open {lots_open} lot(s){' ' + txt.split(' \u00b7 ')[0] if txt else ''}") \
                + f"\nBooked {'+' if booked[0] >= 0 else '\u2212'}\u20b9{abs(booked[0]):,.2f} ({booked[1]} lot(s))"
        pts_lbl.set_text(txt)
        st = card_state(r, o)
        chip.set_text(st)
        chip.props(f"color={_chip_colour(st)}")
        tf = bar_tf_sec(r, o)
        if bar.props.get("data-tf") != str(tf):
            bar.props(f"data-tf={tf}")
        et = exit_text(o)
        exit_lbl.set_text(et)
        exit_lbl.classes(replace="font-medium text-" + _chip_colour(st).rsplit("-", 1)[0] + "-4")
        exit_lbl.set_visibility(bool(et))
    refresh()
    live.append(refresh)


def card_rank(r) -> int:
    """Card order on the Pair & \u2b50 page: 0 waiting for \u26a1 (TRIGGERED / BLOCKED / ORDER FAILED), 1 ordered /
    open / pending, 2 WAITING, 3 FAILED / EXITED / CANCELLED."""
    state = card_state(r, engine.row_order(r))
    if state in ("TRIGGERED", "BLOCKED", "ORDER FAILED"):
        return 0
    if state == "WAITING":
        return 2
    if state in ("FAILED", "EXITED", "CANCELLED") or state.startswith("EXITED"):
        return 3
    return 1


def is_completed(r, order=None) -> bool:
    """Placed and finished (user, 8 Dec): EXITED (any reason) or CANCELLED before a fill. These fold into the
    collapsed "Completed (n)" section of Manual Entry and Pair & \u2b50 (an expired card is not counted here)."""
    state = card_state(r, order if order is not None else engine.row_order(r))
    return state == "CANCELLED" or state.startswith("EXITED")


def completed_title(rows) -> str:
    """'Completed (3) · P&L +₹1,250.00' (the P&L of those cards' orders; left out when none is known)."""
    vals = [trade_tracker._f((engine.row_order(r) or {}).get("pnl")) for r in rows]
    vals = [v for v in vals if v is not None]
    if not vals:
        return f"Completed ({len(rows)})"
    tot = round(sum(vals), 2)
    sign = "+" if tot >= 0 else "\u2212"
    return f"Completed ({len(rows)}) \u00b7 P&L {sign}\u20b9{abs(tot):,.2f}"


def om_counts(rows) -> dict:
    """Order Management nav badge (user, 8 Dec: the count was misleading): current = the cards in the main list
    (WAITING / TRIGGERED / BLOCKED / ORDER FAILED / PENDING / placed and open or waiting to fill); completed
    (exited / cancelled), expired and failed (never placed) are counted apart for the hover."""
    c = {"current": 0, "ready": 0, "done": 0, "expired": 0, "failed": 0}
    for r in rows:
        o = engine.row_order(r)
        if is_expired(r, o):
            c["expired"] += 1
            continue
        state = card_state(r, o)
        if state == "FAILED":
            c["failed"] += 1
        elif state == "CANCELLED" or state.startswith("EXITED"):
            c["done"] += 1
        else:
            c["current"] += 1
            if r["status"] == "triggered" and r.get("order_status") not in ORDER_DONE:
                c["ready"] += 1
    return c


def fold(key, title, icon):
    """Collapsed section (Completed / Expired / Failed): closed at first; once opened it stays open while you stay
    on the page (app.storage.client), so a list redraw doesn't close it again (user, 8 Dec)."""
    store = app.storage.client.setdefault("om_fold", {})
    exp = ui.expansion(title, icon=icon, value=bool(store.get(key))).classes("w-full") \
        .props("dense header-class=text-grey-5")
    exp.on_value_change(lambda e, key=key: store.__setitem__(key, bool(e.value)))
    return exp


def card_list(name, rows, place, live, empty_text, ranked=False, notes=None):
    if not rows:
        ui.label(empty_text).classes("text-sm opacity-70")
        return
    rows = sorted(rows, key=lambda x: x["id"], reverse=True)       # newest first
    if ranked:
        rows = sorted(rows, key=card_rank)                         # stable: newest first inside each group
    for r in rows:
        order_card(name, r, place, live, (notes or {}).get(r["id"]))


def om_header(title, help_text, icon=False):
    """Page title + Compact view switch + the help text. icon=True (Manual Entry, decision 105): the text sits behind a ? icon, opens on click."""
    text = help_text + (" Only Pair rows with Auto order place by themselves; everything else waits for ⚡ Place order."
                        if "Auto order" in help_text else " Nothing is placed automatically: use ⚡ Place order.")
    with ui.row().classes("w-full items-center justify-between"):
        with ui.row().classes("items-center gap-1 no-wrap"):
            ui.label(f"Order Management — {title}").classes("text-2xl font-bold page-title")
            if icon:
                with ui.button(icon="help_outline", color=None).props("flat round dense size=md") \
                        .classes("opacity-70").tooltip("How this page works (click)"):
                    with ui.menu().props("anchor=\"bottom left\" self=\"top left\""):
                        ui.label(text).classes("text-xs p-3").style("max-width:560px;white-space:normal")
        sw = ui.switch("Compact view", value=OM_VIEW["compact"]).props("dense")

        def flip(ev):
            OM_VIEW["compact"] = bool(ev.value)
            engine.bump("watch")                          # redraw the lists in the new view
        sw.on_value_change(flip)
    if not icon:
        ui.label(text).classes("text-xs opacity-70")
    return sw                                              # Manual Entry hides its level cards with it (decision 105)


def sl_warning(rule, ref, ref_name) -> str:
    """Warning text when an SL rule (LTP / CANDLE) is at or above the reference price (entry / LTP / limit),
    i.e. it would exit at once or at the next candle close. "" when fine (POINT is always below the entry)."""
    if not rule or ref is None or rule.get("type") not in ("LTP", "CANDLE") or rule.get("value") is None \
            or exit_rules.ref_of(rule):
        return ""
    v = float(rule["value"])
    if v < ref:
        return ""
    when = (f"the next {rule.get('tf') or 5}-min candle close below {v:g} exits at once"
            if rule["type"] == "CANDLE" else "it exits at once")
    return f"SL {v:g} ({rule['type']}) is at or above the {ref_name} {ref:.2f}: {when}."


def confirm_warnings(title, lines, then, ok_label="Continue"):
    """Popup listing warnings; Continue runs `then` (sync or async)."""
    with ui.context.client.layout, ui.dialog() as dlg, ui.card().style("width: 460px"):
        with ui.row().classes("items-center gap-2 no-wrap"):
            ui.icon("warning").classes("text-2xl text-orange-5")
            ui.label(title).classes("text-lg font-bold")
        for line in lines:
            ui.label("\u2022 " + line).classes("text-sm")

        async def go():
            dlg.close()
            res = then()
            if hasattr(res, "__await__"):
                await res
        with ui.row().classes("w-full justify-end gap-2"):
            ui.button("Cancel", on_click=dlg.close).props("flat")
            enter_btn(ok_label, on_click=go).props("color=orange-9")
    dlg.open()


def guarded_sl_set(kind, rule, entry, apply):
    """Setting an SL after placing: asks first when it is at or above the Entry (it would exit at once)."""
    warn = sl_warning(rule, entry, "Entry") if kind == "sl" else ""
    if warn:
        confirm_warnings("Check the stoploss", [warn], lambda: apply(rule), "Set anyway")
    else:
        apply(rule)


def make_place(name):
    """The card's \u26a1: market order now, or arm the entry price. Warns first when the option is already open."""
    async def place(row_id):
        r = engine.watches[name].get(row_id)
        if not r:
            return
        if engine.max_loss_state(name)["hit"] and not r.get("loss_ok"):   # max loss per day: asks first
            def anyway():
                engine.ack_max_loss(name, row_id)
                return place(row_id)
            confirm_warnings("Max loss per day reached",
                             [engine.max_loss_text(name),
                              "Place this order anyway? (Setup › Order defaults › Max loss per day; 0 = off)"],
                             anyway, "Place anyway")
            return
        if engine.trades_state()["hit"] and not r.get("count_ok"):       # Max trades/day (Live / Sandbox): asks
            def anyway_trades():
                engine.ack_trades(name, row_id)
                return place(row_id)
            confirm_warnings("Max trades/day reached",
                             [engine.trades_text(),
                              "Place this order anyway? (Setup › Trading › Max trades/day)"],
                             anyway_trades, "Place anyway")
            return

        async def do():
            if r.get("entry_mode") == "limit":
                await engine.place_limit_order(name, row_id)
                return
            if r.get("entry_watch"):                    # decision 114: wait for another strike's touch
                ok, msg = engine.arm_watch_entry(name, row_id)
                ui.notify(msg, type="positive" if ok else "warning")
                return
            if r.get("entry_price"):
                if engine.row_live_ltp(name, r) is None and not r.get("entry_dir"):
                    await engine.quote_option(name, r["strike"], r["opt"])
                ok, msg = engine.arm_watch_entry(name, row_id)
                ui.notify(msg, type="positive" if ok else "warning")
                return
            await engine.place_watch_order(name, row_id)
        async def checked():
            res = confirm_same_option(name, r, do)
            if hasattr(res, "__await__"):
                await res
        ltp = engine.row_live_ltp(name, r)
        if ltp is None and r.get("strike") is not None:
            ltp = await engine.quote_option(name, r["strike"], r["opt"])
        limit = r.get("entry_mode") == "limit"
        lp = engine.limit_price(r) if limit else None

        async def guarded():
            """SL at / above the price you buy at, or the price already back below the level: ask first."""
            warns = []
            cfg = config.AUTO_ORDER[name]
            sl = exit_rules.parse(r.get("c_sl")) or {"type": cfg.get("sl_type"), "value": cfg.get("sl")}
            ref = lp if limit else (r.get("entry_price") or ltp)
            w = sl_warning(sl, ref, "limit price" if limit else ("entry price" if r.get("entry_price") else "LTP"))
            if w:
                warns.append(w)
            thr = float(cfg.get("warn_above_bep", 10) or 0)          # far above BEP (PR #43)
            bep_v = await engine.row_bep(name, r) if thr > 0 else None
            if bep_v is not None:
                # check the price the order buys at (user, 26 Nov): a Limit / Stop-limit its limit price (below),
                # a Strategy card with an Entry Price that price, a plain Strategy (market) card the LTP
                ep = trade_tracker._f(r.get("entry_price")) if not limit else None
                buy, what = (ep, "Entry price") if ep is not None else (ltp, "LTP")
                if not limit and buy is not None and buy - bep_v > thr:
                    warns.append(f"{what} {buy:.2f} is {buy - bep_v:.2f} points above BEP {bep_v:.2f} (warning above "
                                 f"{thr:g}): late entry, bigger risk to the SL.")
                if limit and lp and lp - bep_v > thr:
                    warns.append(f"{'Stop-limit' if engine.is_stop(r) else 'Limit'} price {lp:.2f} is "
                                 f"{lp - bep_v:.2f} points above BEP {bep_v:.2f} (warning above {thr:g}).")
            lvl = r.get("price") if r.get("source") != "manual" and not engine.is_stop(r) else None
            if lvl and ltp is not None and ltp < float(lvl):     # (a stop-limit waits for the rise: no warning)
                warns.append(f"The price is already back below the {level_name(r)} {float(lvl):g} "
                             f"(LTP {ltp:.2f}): the setup may have failed.")
            if exit_rules.is_none(exit_rules.parse(r.get("c_tgt"))) and not engine.row_trail(name, r)["on"]:
                warns.append("Target is None and the trailing SL is OFF: this order exits only by the SL, a manual "
                             "square-off or the exit time.")                  # PR #48
            if warns:
                confirm_warnings("Check before placing", warns, checked, "Place anyway")
                return
            await checked()
        if limit:
            if not lp:
                ui.notify("Set the limit price first.", type="warning")
                return
            trigger = engine.stop_prices(r)[0]
            if trigger:                                  # stop-limit: the trigger must still be above the LTP
                if ltp is not None and ltp >= trigger:
                    ui.notify(f"Stop-limit: LTP {ltp:.2f} is already at or above the trigger {trigger:.2f}. "
                              "Raise the trigger, or use " + ("Limit / Market." if r.get("source") == "manual" else "Strategy / Limit."), type="warning", multi_line=True)
                    return
            elif ltp is not None and lp > ltp:           # BUY limit above the LTP: fills at once (PR #36)
                limit_above_ltp(name, r, lp, ltp, guarded)
                return
            if not trigger and not limit_sanity_ok(lp, ltp, guarded):
                return
        await guarded()
    return place


def limit_above_ltp(name, r, price, ltp, then):
    """A BUY limit above the LTP fills at once near the LTP. Asks first; the card can switch to Stop-limit
    (an SL BUY: waits at the exchange until the LTP rises to the price)."""
    with ui.context.client.layout, ui.dialog() as dlg, ui.card().style("width: 460px"):
        ui.label("This limit fills immediately").classes("text-lg font-bold")
        ui.label(f"Limit {price:.2f} is above the LTP {ltp:.2f}: a BUY limit means \"at {price:.2f} or cheaper\", "
                 f"so it fills at once at about {ltp:.2f}.").classes("text-sm")
        ui.label(f"To buy when the price RISES to {price:.2f}, use Stop-limit (trigger {price:.2f} \u2192 limit "
                 f"{price + config.STOP_LIMIT_GAP:.2f}).").classes("text-sm text-orange-4")

        async def go():
            dlg.close()
            await then()

        def switch():
            dlg.close()
            if engine.set_stoplimit(name, r["id"], price, round(price + config.STOP_LIMIT_GAP, 2)):
                ui.notify(f"Switched to Stop-limit: trigger {price:.2f} \u2192 limit "
                          f"{price + config.STOP_LIMIT_GAP:.2f}. Check it on the card, then \u26a1.", type="positive")
        with ui.row().classes("w-full justify-end gap-2"):
            ui.button("Cancel", on_click=dlg.close).props("flat")
            enter_btn("Switch to Stop-limit", on_click=switch).props("color=primary")
            ui.button("Send limit anyway", on_click=go).props("color=orange-9")
    dlg.open()


def limit_sanity_ok(price, ltp, then) -> bool:
    """True when the limit price is near the LTP. Otherwise asks first (typo guard) and calls `then` on Continue."""
    if ltp is None or ltp <= 0 or abs(price - ltp) / ltp * 100 < config.LIMIT_SANITY_PCT:
        return True
    with ui.context.client.layout, ui.dialog() as dlg, ui.card().style("width: 420px"):
        ui.label("Check the limit price").classes("text-lg font-bold")
        ui.label(f"Limit {price:.2f} is {abs(price - ltp) / ltp * 100:.0f}% "
                 f"{'above' if price > ltp else 'below'} the LTP {ltp:.2f}.").classes("text-sm")
        if price > ltp:
            ui.label("A BUY limit above the LTP fills at once, near the LTP.").classes("text-sm text-orange-4")

        async def go():
            dlg.close()
            await then()
        with ui.row().classes("w-full justify-end gap-2"):
            ui.button("Cancel", on_click=dlg.close).props("flat")
            enter_btn("Send anyway", on_click=go).props("color=orange-9")
    dlg.open()
    return False


def om_list(name, title, icon, draw, kind=None):
    """One Order Management list for an index: cards (default) or the compact table. Redrawn when the
    engine's watch rows change; LTP / Entry / P&L / status on the cards refresh every second without a redraw.
    kind ("manual" / "pairstar"): also redrawn when a card becomes completed (an exit / cancel changes the order,
    not always the cards), so it moves into the Completed section (user, 8 Dec)."""
    card_title(f"{name} — {title}", icon)
    holder = ui.column().classes("w-full gap-3")
    live = []

    place = make_place(name)

    def render():
        holder.clear()
        live.clear()
        with holder:
            if OM_VIEW["compact"]:
                with ui.card().classes("w-full"):
                    draw(place, live, True)
            else:
                draw(place, live, False)
    when_changed(["watch"], render)

    def done_ids():
        return tuple(r["id"] for r in om_rows(kind, name) if is_completed(r)) if kind else ()
    seen = {"done": done_ids()}

    def tick():
        if kind:
            now = done_ids()
            if now != seen["done"]:
                seen["done"] = now
                render()
                return
        for fn in list(live):
            try:
                fn()
            except Exception:                             # the card was redrawn meanwhile
                pass
    ui.timer(1.0, tick)


TF_MIN = {1: "1 min", 3: "3 min", 5: "5 min"}
TF_PAIR = {"10s": "10 s", "15s": "15 s", "30s": "30 s", **TF_MIN}
TF_TIP = (f"10 s / 15 s / 30 s only for Auto order, {config.PAIR_AUTO_FROM[:5]}-{config.PAIR_AUTO_TO[:5]} "
          f"(candles built by the app from the live LTP every 2 s); after {config.PAIR_AUTO_TO[:5]} the card uses 1 min.")


def tf_radio(pair=False, auto_on=False, value=5):
    """Timeframe radio. Pair: 10 s / 15 s / 30 s are offered only while they can work (Auto order ON, before
    09:30); sync_tf keeps that up to date."""
    with ui.column().classes("gap-0"):
        ui.label("Timeframe").classes("text-xs opacity-70")
        ok = pair and CommonWatch.sec_tf_ok(auto_on)
        if isinstance(value, str) and not ok:
            value = 1
        r = ui.radio(TF_PAIR if ok else TF_MIN, value=value).props("inline dense")
        if pair:
            r.tooltip(TF_TIP)
        return r


def sync_tf(radio, auto_on, quiet=False):
    """Shows / hides 10 s / 15 s / 30 s on a Pair timeframe radio. A selected seconds timeframe that can't work
    any more (Auto order OFF, or 09:30 passed) becomes 1 min, with a short note."""
    ok = CommonWatch.sec_tf_ok(auto_on)
    opts = TF_PAIR if ok else TF_MIN
    if list(radio.options) == list(opts):
        return
    v = radio.value
    if isinstance(v, str) and not ok:
        v = 1
        if not quiet:
            ui.notify(f"{radio.value[:-1]} s works only with Auto order ON before {config.PAIR_AUTO_TO[:5]}: "
                      "timeframe set to 1 min.", type="info")
    radio.set_options(opts, value=v)


def tf_split(v, auto_on=True):
    """Radio value -> (tf minutes, tf_sec or None): "15s" -> (1, 15). A seconds value that can't work
    (auto_on False, or after 09:30) -> (1, None)."""
    if isinstance(v, str) and v.endswith("s"):
        return (1, int(v[:-1])) if CommonWatch.sec_tf_ok(auto_on) else (1, None)
    return int(v), None


def form_ltp(name, legs):
    """Add-form LTP box (Same strike / Pair): legs() -> [(strike value, "CE"/"PE"), ...]. Shows e.g.
    "CE 120.50 · PE 98.20". Returns the refresh coroutine (strike blur / leg change / the \u21bb button)."""
    with ui.column().classes("gap-0 items-start"):
        with ui.row().classes("items-center gap-0 no-wrap"):
            ui.label("LTP").classes("text-xs opacity-70")
            btn = ui.button(icon="refresh").props("flat dense round size=xs color=primary").tooltip("Refresh LTP")
        lbl = ui.label("--").classes("text-lg font-bold whitespace-nowrap")

    async def refresh(_e=None):
        parts = []
        for k, opt in legs():
            try:
                k = int(k)
            except (TypeError, ValueError):
                continue
            v = await engine.quote_option(name, k, opt)
            parts.append(f"{opt} {v:.2f}" if v is not None else f"{opt} --")
        lbl.set_text(" \u00b7 ".join(parts) or "--")
    btn.on_click(refresh)
    ui.timer(0.5, refresh, once=True)                # first value for the default strike
    return refresh


TRIG_ON = {"close": "Candle close", "ltp": "Live LTP"}


def trig_toggle(value="close"):
    """Trigger on: Candle close (default) or Live LTP (within ~2 s of crossing the price)."""
    with ui.column().classes("gap-0"):
        ui.label("Trigger on").classes("text-xs opacity-70")
        t = ui.toggle(TRIG_ON, value=value).props("dense no-caps")
        t.tooltip("Candle close: an armed leg's candle closes above the price. Live LTP: its LTP goes above the "
                  "price (Pair: the opponent's LTP below price - buffer). A leg is armed once it trades at or "
                  "below its price after the row is added.")
        return t


def centre_strike(name):
    mon = engine.monitors[name]
    return mon.strikes[len(mon.strikes) // 2] if mon.strikes else None


def pair_star_page():
    om_header("Pair & \u2b50", "Pair, BEP cross and \u2b50 cards in one list (filter above the cards; "
              "TRIGGERED first). \u2b50 cards are added automatically for a live first support inside the ATM "
              "window (level = BEP) and turn red when the BEP Support board row fails. Pair entry: a leg closes above its price while the opponent closes below price − "
              "buffer (the leg must have been at or below its price first). Before \u26a1 the opponent closing back at "
              "or above that line marks the card FAILED; after you order, the order exits only by its own SL / "
              "Target / trailing SL / square-off / exit time (no opponent exit). "
              f"Auto order (switch), 09:15 rule from the legs' open: a leg that OPENED above its price is ORDERED BY "
              f"ITSELF at its first timeframe close above (LTP within the Setup max, else up to {config.PAIR_OPEN_WAIT_MIN} "
              f"min wait); both opened below = the first close above by {config.PAIR_OPEN_B_END[:5]}; both above = no "
              f"09:15 order. After {config.PAIR_AUTO_TO[:5]} until the exit time the normal Pair rule places it by itself.")
    for name in engine.active():
        step = config.INDEXES[name]["strike_interval"]
        with ui.card().classes("w-full"):
            card_title(f"{name} — add pair", "add_circle")
            with ui.row().classes("items-end gap-6"):
                p_ce = ui.number("CE strike", value=None, step=step, precision=0).classes("w-32")   # no pre-fill (user, 1 Dec)
                p_pe = ui.number("PE strike", value=None, step=step, precision=0).classes("w-32")
                p_price = ui.number("Common price", value=None, min=0, step=0.05).classes("w-36")
                p_pe_price = ui.number("PE price (if different)", value=None, min=0, step=0.05).classes("w-44")
                ltp_refresh = form_ltp(name, lambda p_ce=p_ce, p_pe=p_pe: [(p_ce.value, "CE"), (p_pe.value, "PE")])
                p_ce.on("blur", ltp_refresh)
                p_pe.on("blur", ltp_refresh)
                p_buffer = ui.number("Buffer (opponent below price − buffer)", value=1, min=0, step=0.05) \
                    .classes("w-64")
                tf = tf_radio(pair=True)
                trig = trig_toggle()
                omode = order_mode_toggle()
                auto_sw = ui.switch("Auto order", value=False).tooltip(AUTO_TIP)
                auto_sw.on_value_change(lambda e, tf=tf: sync_tf(tf, e.value))
                ui.timer(15, lambda tf=tf, auto_sw=auto_sw: sync_tf(tf, auto_sw.value))   # 09:30 passes
                mem = f"pair_form:{name}"                   # typed values remembered until a restart / Add
                for el, key in ((p_ce, "ce"), (p_pe, "pe"), (p_price, "price"), (p_pe_price, "pe_price"),
                                (p_buffer, "buffer"), (trig, "trig"), (omode, "omode"), (auto_sw, "auto"), (tf, "tf")):
                    page_memory.keep(el, mem, key)
                if page_memory.store(mem):
                    ui.timer(0.6, ltp_refresh, once=True)

                def add(name=name, step=step, p_ce=p_ce, p_pe=p_pe, p_price=p_price, p_pe_price=p_pe_price,
                        p_buffer=p_buffer, tf=tf, omode=omode, trig=trig, auto_sw=auto_sw):
                    try:
                        ce, pe, price = int(p_ce.value), int(p_pe.value), float(p_price.value)
                        pe_price = float(p_pe_price.value) if p_pe_price.value else price
                        buffer = float(p_buffer.value or 0)
                    except (TypeError, ValueError):
                        ui.notify("Enter the CE strike, PE strike and common price.", type="negative")
                        return
                    if min(ce, pe) <= 0 or ce % step or pe % step or price <= 0 or pe_price <= 0 or buffer < 0:
                        ui.notify(f"Strikes must be multiples of {step}; prices above 0; buffer 0 or more.",
                                  type="negative")
                        return
                    om = omode.value if omode.value != "strategy" else None
                    tf_min, tf_sec = tf_split(tf.value, auto_sw.value)
                    engine.add_pair(name, ce, pe, price, pe_price, buffer, tf_min, om, trig.value,
                                    bool(auto_sw.value), tf_sec)
                    page_memory.clear(f"pair_form:{name}")   # next visit: a fresh form (no double add)
                    ui.notify(f"Watching pair {ce}CE / {pe}PE at {price:g}, "
                              + ("AUTO ORDER ON, " if auto_sw.value else "")
                              + ("STOP-LIMIT order at the fired leg's price." if om == "stoplimit" else
                                 "LIMIT order at the fired leg's price." if om else "strategy order."), type="positive")
                ui.button("Add", icon="add", on_click=add)
                ui.button("Clear form", icon="restart_alt",
                          on_click=lambda name=name: page_memory.clear_and_reload(f"pair_form:{name}")) \
                    .props("flat dense no-caps").tooltip("Typed values stay until the app restarts or you Add.")

        def draw(place, live, compact, name=name):
            rows = om_rows("pairstar", name)
            pairstar_filter(rows)
            shown = [r for r in rows if PS_FILTER["kind"] in ("all", row_type(r))]
            expired = [r for r in shown if is_expired(r, engine.row_order(r))]
            shown = [r for r in shown if not is_expired(r, engine.row_order(r))]
            # FAILED before any order (user, 1 Dec): folded away like Expired; ordered cards stay in the list
            failed = [r for r in shown if card_state(r, engine.row_order(r)) == "FAILED"]
            shown = [r for r in shown if card_state(r, engine.row_order(r)) != "FAILED"]
            done = [r for r in shown if is_completed(r)]       # exited / cancelled (user, 8 Dec): folded away
            shown = [r for r in shown if not is_completed(r)]
            empty = ("No pairs or \u2b50 yet - add a pair above; \u2b50 and BEP cross cards appear automatically."
                     if PS_FILTER["kind"] == "all" else "No cards of this type.")
            notes = same_option_notes(rows)
            if compact:
                pairstar_section(shown, place, name, notes, empty)
            else:
                card_list(name, shown, place, live, empty if not done else "No open cards.", ranked=True,
                          notes=notes)
            if done and not compact:
                with fold(f"ps_done:{name}", completed_title(done), "task_alt"):
                    ui.label("Placed and finished: exited (SL / Target / trail / square-off / exit time) or cancelled "
                             "before a fill. Delete removes a card for good.").classes("text-xs opacity-60")
                    card_list(name, done, place, live, "", ranked=False, notes=notes)
            if expired:                              # not placed / not filled in time (Engine.expire_cards)
                mins = config.AUTO_ORDER[name].get("expire_min", 15)
                with fold(f"ps_expired:{name}", f"Expired ({len(expired)})", "timer_off"):
                    ui.label(f"Not placed within {mins} min of the trigger, or armed / sent and not filled within "
                             f"{mins} min (Setup \u203a Order Management). Delete removes a card for good.") \
                        .classes("text-xs opacity-60")
                    card_list(name, expired, place, live, "", ranked=False, notes=notes)
            if failed:
                with fold(f"ps_failed:{name}", f"Failed ({len(failed)})", "block"):
                    ui.label("The setup broke before an order was placed (e.g. the leg closed back below its BEP / "
                             "price, or the \u2b50 board row failed). The reason is on each card. Delete removes a "
                             "card for good.").classes("text-xs opacity-60")
                    card_list(name, failed, place, live, "", ranked=True, notes=notes)
        alerts_switch("pair")
        om_list(name, "pairs and first supports", "visibility", draw, kind="pairstar")


PS_FILTER = {"kind": "all"}                       # Pair & \u2b50 page filter, shared by every tab
PS_KINDS = {"all": "All", "pair": "Pair", "cross": "BEP cross", "star": "\u2b50"}


def row_type(r) -> str:
    """"star" (BEP Support \u2b50), "cross" (added by BEP Pair cross) or "pair" (your own Pair row)."""
    if r.get("source") == "star":
        return "star"
    return "cross" if r.get("auto") == "cross" else "pair"


def pairstar_filter(rows):
    """Filter chips All / Pair / BEP cross / \u2b50 with counts."""
    counts = {k: (len(rows) if k == "all" else sum(row_type(r) == k for r in rows)) for k in PS_KINDS}

    def pick(k):
        PS_FILTER["kind"] = k
        engine.bump("watch")
    with ui.row().classes("items-center gap-2"):
        for k, label in PS_KINDS.items():
            ui.button(f"{label} ({counts[k]})", on_click=lambda _e, k=k: pick(k)) \
                .props("dense no-caps unelevated rounded size=sm color="
                       + ("primary" if PS_FILTER["kind"] == k else "grey-8"))


def same_option_notes(rows) -> dict:
    """{row id: note} for live \u2b50 and Pair cards on the same option (strike + CE/PE; a Pair once a leg fired)."""
    seen = {}
    for r in rows:
        if not r.get("opt") or r["status"] in ("failed", "exited"):
            continue
        state = card_state(r, engine.row_order(r))
        if state in ("FAILED", "CANCELLED") or state.startswith("EXITED"):
            continue
        seen.setdefault((r.get("strike"), r["opt"]), []).append(r)
    notes = {}
    for group in seen.values():
        if {row_type(r) == "star" for r in group} == {True, False}:
            for r in group:
                notes[r["id"]] = ("Same option as a Pair card" if row_type(r) == "star"
                                  else "Same option as a \u2b50 card")
    return notes


def pairstar_section(rows, place, name, notes, empty_text):
    """Compact view of the Pair & \u2b50 page: one table with a Type column."""
    card_title(f"Pair & \u2b50 ({len(rows)})", "compare_arrows")
    if not rows:
        ui.label(empty_text).classes("text-sm opacity-70")
        return
    with ui.grid(columns="80px 210px 55px 120px minmax(240px, 1fr) 110px 210px 170px").classes("w-full items-center gap-x-3 gap-y-1"):
        for head in ("Type", "Option / Pair \u00b7 level", "TF", "Last close", "Status", "Order", "SL / Target", ""):
            ui.label(head).classes("stat-label")
        for r in sorted(sorted(rows, key=lambda x: x["id"], reverse=True), key=card_rank):
            bg = {"triggered": "bg-green-10 text-green-2", "failed": "bg-red-10 text-red-2",
                  "exited": "bg-red-10 text-red-2"}.get(r["status"], "")
            t = row_type(r)
            if t == "star":
                typ = f"\u2b50 {r.get('trig_time', '')}"
                what = f"{r['strike']}{r['opt']} \u00b7 BEP {r['price']:g}"
                closes = f"{r['last_close']:.2f} ({r['last_time']})" if r.get("last_close") is not None else "--"
            else:
                typ = "BEP cross" if t == "cross" else "Pair"
                what = CommonWatch.pair_title(r)
                lc = r["legs"]["CE"].get("last_close"), r["legs"]["PE"].get("last_close")
                closes = " \u00b7 ".join(f"{v:.2f}" if v is not None else "--" for v in lc)
            status = CommonWatch.status_text(r) + (f" \u00b7 {notes[r['id']]}" if r["id"] in notes else "")
            for txt in (typ, what, CommonWatch.tf_badge(r) + (" \u00b7 LTP" if r.get("trig_on") == "ltp" else ""),
                        closes, status):
                ui.label(txt).classes(f"text-sm px-2 py-1 rounded {bg}")
            order_type_cell(name, r)
            sl_tgt_cell(name, r)
            with ui.row().classes("gap-1 no-wrap"):
                done = r["order_status"] in ("SENT", "DRY RUN", "sending")
                opt = r.get("opt") or ""
                text = f"Ordered {opt} ({r['order_status']})" if done else \
                    (f"Place order {opt}".strip() if r["status"] == "triggered" else "Place order")
                b = ui.button(text, on_click=lambda _e, i=r["id"]: place(i)).props("dense size=sm color=green")
                b.set_enabled(r["status"] == "triggered" and not done)
                delete_button(name, r, "delete", "dense flat size=sm color=grey-6")


def manual_page():
    compact_sw = om_header("Manual Entry", "Pick a strike and place a BUY yourself - no trigger condition. Market = order at "
              "⚡ / Add & place. Price = the app waits until the LTP reaches your price (either way: ↓ a dip or "
              "↑ a breakout), then sends a market order. After the fill the Stoploss waits at the exchange (SL-M), "
              "Trailing moves it and the Target is watched by the app (it turns the SL into MARKET). Limit = a LIMIT "
              "BUY at this price OR CHEAPER (fills at once if the LTP is already below it). Stop-limit = an SL BUY "
              "that waits at the exchange until the LTP RISES to the trigger, then a limit at the limit price. "
              "After the fill they get the same exchange SL / trailing / target. A card can't be deleted while its "
              "order is open (square off or cancel it first; Order Details › Show card brings back a card that is "
              "missing); unfilled orders are cancelled at the exit time.", icon=True)
    with ui.row().classes("w-full items-stretch gap-3 bep-level-row").style("flex-wrap:wrap") as level_row:   # level boxes (decision 105)
        level_row.bind_visibility_from(compact_sw, "value", lambda v: not v)   # not in Compact view
        near_float.build(engine, inline=True)
        sniper_float.build(engine, inline=True)
        meeting_float.build(engine, inline=True)
        sr_float.build(engine, inline=True)
    names = engine.card_indexes()
    pick = {"name": names[0]}                         # NIFTY every time the page opens (user, 10 Dec)
    if len(names) > 1:
        with ui.row().classes("items-center gap-3"):
            ui.label("Index").classes("text-sm opacity-70")
            idx = ui.toggle(names, value=names[0]).props("dense no-caps")
            ui.label("SENSEX: Manual Entry only (BSE options, own BEP CSV on Setup, own order defaults); "
                     "no BEP Support, Pair or Near panels.").classes("text-xs opacity-60")
    form_box = ui.column().classes("w-full gap-0")

    def build_form():
        form_box.clear()
        with form_box:
            manual_form(pick["name"])
    if len(names) > 1:
        def on_index(ev):
            if ev.value and ev.value != pick["name"]:
                pick["name"] = ev.value
                build_form()
        idx.on_value_change(on_index)
    build_form()
    for name in names:
        manual_list(name)


def manual_form(name):
    """Manual Entry form for one index (the NIFTY / SENSEX toggle above it rebuilds it, decision 75)."""
    step = config.INDEXES[name]["strike_interval"]
    # Labels sit above the controls (never as a placeholder inside); every box / dropdown 120 x 42 px, every
    # pill 42 px high (user, 31 Dec). Display only.
    ui.add_css(".me-box { width: 120px; } .me-box.me-wide { width: 160px; } .me-box .q-field__control, .me-box .q-field__native, "
               ".me-box .q-field__append { height: 42px; min-height: 42px; } "
               ".me-pill .q-btn { height: 42px; min-height: 42px; min-width: 60px; }")

    def lab(text):
        """A column with a label above its control; returns (column, label)."""
        col = ui.column().classes("gap-1")
        with col:
            lbl = ui.label(text).classes("text-xs opacity-70")
        return col, lbl

    with ui.card().classes("w-full"):
        card_title(f"{name} — new manual entry", "add_circle")
        with ui.row().classes("items-end gap-4"):
            with lab("Strike")[0]:
                strike = ui.number(value=None, step=step, precision=0).classes("me-box") \
                .tooltip(f"Strike price to buy: a multiple of {step}. The LTP, BEP and Total below follow it.")   # no pre-fill (user, 1 Dec)
            with lab("Option")[0]:
                opt = ui.toggle(["CE", "PE"], value="CE").props("no-caps").classes("me-pill") \
                    .tooltip("CE = Call option, PE = Put option (you BUY this leg).")   # like Order (user, 2 Dec)
            with lab("Lots")[0]:
                lots = ui.number(value=config.AUTO_ORDER[name]["qty"], min=1, step=1, precision=0).classes("me-box") \
                .tooltip("Number of lots (1 lot = the index lot size).")
            with lab("Product")[0]:
                product = ui.select({"I": "Intraday", "D": "Delivery"}, value="I").classes("me-box") \
                .tooltip(f"Intraday (default): exits at the exit time ({config.EOD_EXIT_TIME}, Setup). Delivery "
                         "(decision 77): held overnight; the exchange SL is placed again each morning at its last "
                         "level (none overnight: a gap at the open can fill below it); exits by SL / Target / trail / "
                         "square-off, or at the exit time on its expiry day. Higher margin. Opens on Intraday.")
            with lab("Order")[0]:
                mode = ui.toggle({"price": "Price", "market": "Market", "limit": "Limit",
                                  "stoplimit": "Stop-limit", "other": "Other strike"}, value="stoplimit").props("no-caps").classes("me-pill") \
                    .tooltip("Price: wait for your price, then buy at market. Market: buy now. Limit: limit order "
                             "at your price. Stop-limit (default): when the LTP rises to the Trigger, a limit order "
                             "goes in at the Limit price. Other strike (decision 114): a market order the moment ANOTHER "
                             "strike's price touches your level.")   # default (PR #40)
            trigger_col, _ = lab("Trigger")
            with trigger_col:
                trigger = ui.number(value=None, min=0, step=0.05).classes("me-box") \
                .tooltip("Stop-limit: the order is sent when the LTP rises to this price (must be above the LTP). "
                         "Leaving the box fills the Limit price = trigger + the Setup gap.")
            trigger_col.bind_visibility_from(mode, "value", lambda v: v == "stoplimit")
            price_col, price_lbl = lab("Limit price")
            with price_col:
                price = ui.number(value=None, min=0, step=0.05).classes("me-box") \
                .tooltip("Price (and Limit): the entry price; the Entry price is filled with the LTP. "
                         "Stop-limit: the limit price, at or above the Trigger.")
            price_col.bind_visibility_from(mode, "value", lambda v: v in ("price", "limit", "stoplimit"))
            mode.on_value_change(lambda e, lbl=price_lbl: lbl.set_text(
                "Limit price" if e.value in ("limit", "stoplimit") else "Entry price"))
            other_entry = lambda v: v == "other"                 # decision 114: entry on another strike's touch
            w_strike_col, _ = lab("Watch strike")
            with w_strike_col:
                w_strike = ui.number(value=None, min=0, step=step, format="%.0f").classes("me-box") \
                .tooltip("Other strike entry: the strike to watch. Empty = this card's own strike.")
            w_opt_col, _ = lab("Watch CE / PE")
            with w_opt_col:
                w_opt = ui.select(["CE", "PE"], value="PE").classes("me-box") \
                .tooltip("Other strike entry: which leg of the watched strike (starts on the opposite leg of the "
                         "option you buy: watch 25200 PE, buy 25200 CE).")
            w_dir_col, _ = lab("Touches")
            with w_dir_col:
                w_dir = ui.select(exit_rules.TOUCH_DIRS, value="above").classes("me-box me-wide") \
                .tooltip("Other strike entry: At or above / At or below = the order goes in when the watched price "
                         "reaches the level from below / above (at once if already past it). Close above / Close "
                         "below = it goes in when a candle of the watched strike CLOSES past the level (candles "
                         "closing after you press ⚡; the price touching the level inside the candle is not enough).")
            w_tf_col, _ = lab("Candle")
            with w_tf_col:
                w_tf = ui.select({1: "1 min", 3: "3 min", 5: "5 min"}, value=5).classes("me-box") \
                .tooltip("Close above / Close below: the candle size of the watched strike.")

            def sync_w_tf(_e=None, w_tf_col=w_tf_col, w_dir=w_dir, mode=mode):
                close = mode.value == "other" and exit_rules.is_close_dir(w_dir.value)
                w_tf_col.set_visibility(close)
                w_late_col.set_visibility(close)
                w_pull_col.set_visibility(close)
            w_dir.on_value_change(sync_w_tf)
            mode.on_value_change(sync_w_tf)
            w_late_col, _ = lab("Late close (pts)")
            with w_late_col:
                w_late = ui.number(value=5, min=0, step=1, format="%.0f").classes("me-box") \
                .tooltip("Close above / Close below: if the candle closes this many points or more past the level "
                         "(default 5), the order is NOT bought at once. It waits for the watched price to come back "
                         "near the level (next box). 0 = off: always buy at once.")
            w_pull_col, _ = lab("Wait to (pts)")
            with w_pull_col:
                w_pull = ui.number(value=2, min=0, step=1, format="%.0f").classes("me-box") \
                .tooltip("After a late close: buy when the watched price is at or below level + this (Close above; "
                         "140 + 2 = 142) or at or above level - this (Close below). Default 2.")
            w_level_col, _ = lab("Level")
            with w_level_col:
                w_level = ui.number(value=None, min=0, step=0.05).classes("me-box") \
                .tooltip("Other strike entry: the price level of the watched option (e.g. 124.29).")
            for c in (w_strike_col, w_opt_col, w_dir_col, w_level_col):
                c.bind_visibility_from(mode, "value", other_entry)
            sync_w_tf()

            def trigger_set(_e=None, trigger=trigger, price=price):     # limit = trigger + gap, editable
                if trigger.value:
                    price.set_value(round(float(trigger.value) + config.STOP_LIMIT_GAP, 2))
            trigger.on("blur", trigger_set)
        with ui.row().classes("items-end gap-6 no-wrap w-full"):     # LTP, BEP and Total: own line, never pushed (user, 1 Jan)
            with ui.column().classes("gap-1 items-start").style("min-width: 90px"):
                ui.label("LTP").classes("text-xs opacity-70")
                ltp_lbl = ui.label("--").classes("text-lg font-bold")
                ltp_lbl.tooltip("Last traded price of this strike, live.")
            with ui.column().classes("gap-1 items-start").style("min-width: 190px"):     # PR #48: the strike's BEP, shown only (no check)
                ui.label("BEP").classes("text-xs opacity-70")
                with ui.row().classes("items-baseline gap-1 no-wrap"):
                    bep_lbl = ui.label("--").classes("text-lg font-bold")
                    gap_lbl = ui.label("").classes("text-sm")
                    bep_lbl.tooltip("The strike's BEP (from the CSV, else calculated). Shown only, no check.")
                    gap_lbl.tooltip("LTP minus BEP: green = LTP above the BEP, red = below.")
            with ui.column().classes("gap-1 items-start").style("min-width: 120px"):     # total cost = price x lots x lot size (user, 28 Dec)
                ui.label("Total").classes("text-xs opacity-70")
                total_lbl = ui.label("--").classes("text-lg font-bold")
                total_lbl.tooltip("Price x lots x lot size. Price = the Limit / Entry price you typed, else the LTP.")
        with ui.row().classes("items-end gap-4"):           # SL / Target on the form (user, 8 Dec)
            with lab("Stoploss")[0]:
                sl_type = ui.select(exit_rules.FORM_SL, value="DEFAULT").classes("me-box") \
                .tooltip("Default = the Setup value. LTP: exit at a price. POINT: points below the entry. "
                         "CANDLE 1m / 3m / 5m: exit when a candle closes below the value. OTHER STRIKE 3m / 5m: "
                         "exit when another strike's candle closes above the value.")
            sl_col, sl_lbl = lab("SL value")
            with sl_col:
                sl_val = ui.number(value=None, min=0, step=0.05).classes("me-box") \
                .tooltip("The SL level or points for the chosen Stoploss type. The value you set is the SL.")
            sl_col.bind_visibility_from(sl_type, "value", lambda v: v not in ("DEFAULT", None))
            other = lambda v: bool(v) and str(v).startswith("OTHER")        # decision 96: SL on another strike
            ref_col, _ = lab("Other strike")
            with ref_col:
                ref_strike = ui.number(value=None, min=0, step=step, format="%.0f").classes("me-box") \
                .tooltip("OTHER STRIKE SL: the strike to watch. Empty = this card's own strike (opposite leg).")
            ref_col.bind_visibility_from(sl_type, "value", other)
            ref_opt_col, _ = lab("CE / PE")
            with ref_opt_col:
                ref_opt = ui.select(["CE", "PE"], value="PE").classes("me-box") \
                .tooltip("OTHER STRIKE SL: which leg of that strike to watch (starts on the opposite leg).")
            ref_opt_col.bind_visibility_from(sl_type, "value", other)
            with lab("Target")[0]:
                tgt_type = ui.select(exit_rules.FORM_TGT, value="DEFAULT").classes("me-box") \
                .tooltip("Default = the Setup value. LTP: exit at a price. POINT: points above the entry. "
                         "CANDLE: exit when a candle closes above the value. OTHER STRIKE touch: exit when "
                         "another strike's price touches the value. None: no target.")
            tgt_col, tgt_lbl = lab("Target value")
            with tgt_col:
                tgt_val = ui.number(value=None, min=0, step=0.05).classes("me-box") \
                .tooltip("The target level or points for the chosen Target type.")
            tgt_col.bind_visibility_from(tgt_type, "value", lambda v: v not in ("DEFAULT", exit_rules.NONE, None))
            touch = lambda v: v == "OTHERTOUCH"                              # decision 104: Target on another strike
            tref_col, _ = lab("Other strike")
            with tref_col:
                tgt_ref_strike = ui.number(value=None, min=0, step=step, format="%.0f").classes("me-box") \
                .tooltip("OTHER STRIKE touch target: the strike to watch. Empty = this card's own strike "
                         "(opposite leg).")
            tref_col.bind_visibility_from(tgt_type, "value", touch)
            tref_opt_col, _ = lab("CE / PE")
            with tref_opt_col:
                tgt_ref_opt = ui.select(["CE", "PE"], value="PE").classes("me-box") \
                .tooltip("OTHER STRIKE touch target: which leg of that strike to watch (starts on the opposite leg).")
            tref_opt_col.bind_visibility_from(tgt_type, "value", touch)
            tdir_col, _ = lab("Touches")
            with tdir_col:
                tgt_dir = ui.select(exit_rules.TOUCH_DIRS, value="above").classes("me-box me-wide") \
                .tooltip("OTHER STRIKE touch target: At or above / At or below = exit the moment that strike's price "
                         "reaches the value from below / above (no candle close). Close above / Close below = exit "
                         "when a candle of that strike CLOSES past the value (candles closing after the order is placed).")
            tdir_col.bind_visibility_from(tgt_type, "value", touch)
            ttf_col, _ = lab("Candle")
            with ttf_col:
                tgt_tf = ui.select({1: "1 min", 3: "3 min", 5: "5 min"}, value=5).classes("me-box") \
                .tooltip("Close above / Close below: the candle size of the other strike.")

            def sync_t_tf(_e=None):
                ttf_col.set_visibility(touch(tgt_type.value) and exit_rules.is_close_dir(tgt_dir.value))
            tgt_dir.on_value_change(sync_t_tf)
            tgt_type.on_value_change(sync_t_tf)
            sync_t_tf()
            rule_hint = ui.label("").classes("text-xs opacity-70 self-center")
            rule_hint.tooltip("The SL and Target rules that will be used for this order.")

        def form_ref(strike=strike, opt=opt, ref_strike=ref_strike, ref_opt=ref_opt):
            """The other strike of an OTHER STRIKE SL: the typed one, else this card's own strike (opposite leg)."""
            return {"strike": ref_strike.value or strike.value, "opt": ref_opt.value}

        def form_tref(strike=strike, tgt_ref_strike=tgt_ref_strike, tgt_ref_opt=tgt_ref_opt):
            """The other strike of an OTHER STRIKE touch target (decision 104): typed one, else this card's strike."""
            return {"strike": tgt_ref_strike.value or strike.value, "opt": tgt_ref_opt.value}

        def form_rules_text(name=name, sl_type=sl_type, sl_val=sl_val, tgt_type=tgt_type, tgt_val=tgt_val,
                            form_ref=form_ref, form_tref=form_tref, tgt_dir=tgt_dir, tgt_tf=tgt_tf):
            cfg = config.AUTO_ORDER[name]
            t_type, t_val = engine.default_target(name, "manual")
            out = []
            for what, kind, typ, val, dflt in (("SL", "sl", sl_type, sl_val, f"Setup {cfg['sl']:g} {cfg['sl_type']}"),
                                                ("Target", "tgt", tgt_type, tgt_val, f"Setup {t_val:g} {t_type}")):
                try:
                    rule = (exit_rules.form_rule(kind, typ.value, val.value, form_tref(), tgt_dir.value, tgt_tf.value)
                            if kind == "tgt" else exit_rules.form_rule(kind, typ.value, val.value, form_ref()))
                    out.append(f"{what}: " + (exit_rules.describe(rule) if rule else dflt))
                except ValueError:
                    out.append(f"{what}: enter the value")
            return " · ".join(out)

        def opp_leg(_e=None, opt=opt, ref_opt=ref_opt, tgt_ref_opt=tgt_ref_opt, w_opt=w_opt):
            w_opt.set_value("PE" if opt.value == "CE" else "CE")        # decision 114
            ref_opt.set_value("PE" if opt.value == "CE" else "CE")      # starts on the opposite leg (decision 96)
            tgt_ref_opt.set_value("PE" if opt.value == "CE" else "CE")
        opt.on_value_change(opp_leg)
        opp_leg()

        def rule_labels(_e=None, sl_type=sl_type, tgt_type=tgt_type, sl_lbl=sl_lbl, tgt_lbl=tgt_lbl,
                        rule_hint=rule_hint, form_rules_text=form_rules_text):
            for what, typ, val in (("SL", sl_type, sl_lbl), ("Target", tgt_type, tgt_lbl)):
                v = typ.value or ""
                side = "below" if what == "SL" else "above"
                lbl = (f"{what} points" if v == "POINT" else f"{what} price (LTP)" if v == "LTP" else
                       "Other strike touches" if v == "OTHERTOUCH" else
                       "Other strike closes above" if v.startswith("OTHER") else
                       f"Close {side}" if v.startswith("CANDLE") else f"{what} value")
                val.set_text(lbl)
            rule_hint.set_text(form_rules_text())
        for el in (sl_type, sl_val, tgt_type, tgt_val, ref_strike, ref_opt, strike, tgt_ref_strike, tgt_ref_opt,
                   tgt_dir, tgt_tf):
            el.on_value_change(rule_labels)

        live = {"key": None, "bep": None, "ltp": None, "busy": False}   # what the LTP / BEP labels show

        def show_ltp(v, b, ltp_lbl=ltp_lbl, gap_lbl=gap_lbl, live=live):
            live["ltp"] = v
            ltp_lbl.set_text(f"{v:.2f}" if v is not None else "--")
            d = round(v - b, 2) if v is not None and b is not None else None
            gap_lbl.set_text("" if d is None else f"({d:+.2f})")
            gap_lbl.classes(replace="text-sm " + ("" if d is None else "text-green-5" if d >= 0 else "text-red-5"))

        async def get_ltp(_e=None, name=name, strike=strike, opt=opt, price=price, mode=mode, bep_lbl=bep_lbl,
                          live=live, show_ltp=show_ltp):
            try:
                k = int(strike.value)
            except (TypeError, ValueError):
                return None
            live["busy"] = True
            try:
                v = await engine.quote_option(name, k, opt.value)
                b = await engine.row_bep(name, {"source": "manual", "strike": k, "opt": opt.value})
            finally:
                live["busy"] = False
            live.update(key=(k, opt.value), bep=b)
            bep_lbl.set_text(f"{b:.2f}" if b is not None else "--")
            show_ltp(v, b)
            if v is not None and not price.value and mode.value in ("price", "limit"):   # Stop-limit: the
                price.set_value(v)                    # trigger must be above the LTP, so you type it
            return v
        strike.on("blur", get_ltp)

        async def live_ltp(name=name, step=step, strike=strike, opt=opt, live=live, get_ltp=get_ltp,
                           show_ltp=show_ltp):
            """Every second (user, 8 Dec): the LTP / BEP gap follow the 2 s LTP batch / live feed (the form's
            option joins it; no Upstox call of its own). A new strike / CE-PE is read once with get_ltp."""
            try:
                k = int(strike.value)
            except (TypeError, ValueError):
                return
            if k <= 0 or k % step or live["busy"]:      # half-typed strike: wait
                return
            engine.watch_form_option(name, k, opt.value)
            if live["key"] != (k, opt.value):
                await get_ltp()
                return
            v = engine.option_ltp.get((name, k, opt.value))
            if v is not None and v != live["ltp"]:
                show_ltp(v, live["bep"])
        ui.timer(1.0, live_ltp)

        lot_size = int(config.INDEXES[name].get("lot_size", 1) or 1)

        def show_total(_e=None, total_lbl=total_lbl, lots=lots, price=price, mode=mode, live=live, lot_size=lot_size):
            p = price.value if mode.value in ("price", "limit", "stoplimit") and price.value else live["ltp"]
            try:
                n = int(lots.value or 0)
            except (TypeError, ValueError):
                n = 0
            total_lbl.set_text("--" if not p or n <= 0 else f"Rs.{p * n * lot_size:,.0f}")
        for el in (lots, price, mode):
            el.on_value_change(show_total)
        ui.timer(1.0, show_total)
        mem = f"manual_form:{name}"                     # typed values remembered until a restart / Add
        for el, key in ((strike, "strike"), (opt, "opt"), (lots, "lots"), (mode, "mode"), (trigger, "trigger"),
                        (price, "price"), (sl_type, "sl_type"), (sl_val, "sl_val"), (tgt_type, "tgt_type"),
                        (tgt_val, "tgt_val"), (ref_strike, "ref_strike"), (ref_opt, "ref_opt"),
                        (tgt_ref_strike, "tgt_ref_strike"), (tgt_ref_opt, "tgt_ref_opt"), (tgt_dir, "tgt_dir"),
                        (tgt_tf, "tgt_tf"), (w_tf, "w_tf"), (w_late, "w_late"), (w_pull, "w_pull"), (w_strike, "w_strike"), (w_opt, "w_opt"), (w_dir, "w_dir"), (w_level, "w_level")):
            page_memory.keep(el, mem, key)
        rule_labels()
        opt.on_value_change(get_ltp)

        def validated(name=name, step=step, strike=strike, opt=opt, lots=lots, mode=mode, price=price,
                      trigger=trigger, sl_type=sl_type, sl_val=sl_val, tgt_type=tgt_type, tgt_val=tgt_val,
                      product=product, form_ref=form_ref, form_tref=form_tref, tgt_dir=tgt_dir, tgt_tf=tgt_tf, w_tf=w_tf, w_late=w_late, w_pull=w_pull,
                      w_strike=w_strike, w_opt=w_opt, w_dir=w_dir, w_level=w_level):
            try:
                k, q = int(strike.value), int(lots.value)
            except (TypeError, ValueError):
                ui.notify("Enter the strike and lots.", type="negative")
                return None
            if k <= 0 or k % step or q < 1:
                ui.notify(f"Strike must be a multiple of {step}; lots 1 or more.", type="negative")
                return None
            p = t = None
            watch = None
            if mode.value == "other":                 # decision 114: market entry when another strike touches a level
                try:
                    lvl = float(w_level.value)
                    ws = int(w_strike.value or k)
                except (TypeError, ValueError):
                    ui.notify("Enter the level to watch.", type="negative")
                    return None
                if lvl <= 0 or ws <= 0 or ws % step:
                    ui.notify(f"Level must be above 0; the watch strike a multiple of {step}.", type="negative")
                    return None
                watch = {"strike": ws, "opt": w_opt.value, "level": lvl, "dir": w_dir.value, "tf": w_tf.value,
                         "late": w_late.value or 0, "pull": 2 if w_pull.value is None else w_pull.value}
            if mode.value == "stoplimit":
                try:
                    t = float(trigger.value)
                except (TypeError, ValueError):
                    ui.notify("Enter the trigger price.", type="negative")
                    return None
            if mode.value in ("price", "limit", "stoplimit"):
                try:
                    p = float(price.value)
                except (TypeError, ValueError):
                    ui.notify("Enter the price (or choose Market).", type="negative")
                    return None
                if p <= 0:
                    ui.notify("Entry price must be above 0.", type="negative")
                    return None
            if t is not None and (t <= 0 or p < t):
                ui.notify("Stop-limit: the limit price must be at or above the trigger.", type="negative")
                return None
            try:                                      # SL / Target on the form; Default = Setup (None)
                sl = exit_rules.form_rule("sl", sl_type.value, sl_val.value, form_ref())
                tgt = exit_rules.form_rule("tgt", tgt_type.value, tgt_val.value, form_tref(), tgt_dir.value, tgt_tf.value)
            except ValueError as ex:
                ui.notify(str(ex), type="negative")
                return None
            return (k, opt.value, q, p, ("limit" if mode.value in ("limit", "stoplimit") else None), t, sl, tgt,
                    "D" if product.value == "D" else None, watch)

        async def checked(name=name, validated=validated, ltp_lbl=ltp_lbl):
            """validated() + Stop-limit: the trigger must be above a fresh LTP (else it would trigger at once and
            ⚡ refuses it). No LTP (not connected) -> added anyway, ⚡ still checks."""
            v = validated()
            if not v or v[5] is None:
                return v
            ltp = await engine.quote_option(name, v[0], v[1])
            if ltp is not None:
                ltp_lbl.set_text(f"{ltp:.2f}")
            if ltp is not None and v[5] <= ltp:
                ui.notify(f"Stop-limit: the trigger {v[5]:.2f} must be above the LTP {ltp:.2f}. "
                          "To buy on a dip, use Limit or Price.", type="negative", multi_line=True)
                return None
            return v

        async def add(name=name, checked=checked):
            v = await checked()
            if v:
                engine.add_manual(name, *v)
                page_memory.clear(f"manual_form:{name}")
                product.set_value("I")
                ui.notify(f"Manual entry card added: {v[0]}{v[1]}. Check Target / SL / Trailing on the card, "
                          "then ⚡.", type="positive")

        async def add_and_place(name=name, checked=checked):
            v = await checked()
            if not v:
                return
            r = engine.add_manual(name, *v)
            page_memory.clear(f"manual_form:{name}")
            product.set_value("I")
            await make_place(name)(r["id"])
        with ui.row().classes("items-center gap-3"):
            ui.button("LTP", icon="refresh", on_click=get_ltp).props("flat dense") \
                .tooltip("Read the LTP and BEP of this strike now.")
            ui.button("Add card", icon="add", on_click=add) \
                .tooltip("Add the card only; nothing is sent. Check Target / SL / Trailing on the card, then press ⚡.")
            ui.button("Add & place", icon="bolt", on_click=add_and_place).props("color=green") \
                .tooltip("Add the card and send the order now, in the current order mode (Dry run / Sandbox / Live).")
            ui.button("Clear form", icon="restart_alt",
                      on_click=lambda name=name: page_memory.clear_and_reload(f"manual_form:{name}")) \
                .props("flat dense no-caps").tooltip("Typed values stay until the app restarts or you Add.")
            ui.label("SL / Target: Default = the Setup value. Add card still lets you change them (and the "
                     "Trailing) on the card; Add & place uses what is on the form.") \
                .classes("text-xs opacity-60")
        ui.timer(0.5, get_ltp, once=True)              # LTP + BEP once when the page opens (PR #48)


def card_order_mode(r) -> str:
    """The order mode a Manual Entry card belongs to: its order's mode (dry / sandbox / live); a card with no order
    yet belongs to the mode the app is in now."""
    o = engine.row_order(r)
    return (engine.order_mode(o) if o else None) or config.BROKER_MODE


def mode_sections(rows) -> list:
    """[(mode, rows)] for the Manual Entry sections: the current mode first, then Live and Dry run (always shown),
    Sandbox only when it has cards or is the current mode."""
    groups = {m: [] for m in brokers.MODES}
    for r in rows:
        groups.setdefault(card_order_mode(r), []).append(r)
    order = [config.BROKER_MODE] + [m for m in ("live", "dry", "sandbox") if m != config.BROKER_MODE]
    return [(m, groups[m]) for m in order if m in ("live", "dry") or groups[m] or m == config.BROKER_MODE]


def mode_pnl_text(rows) -> str:
    vals = [trade_tracker._f((engine.row_order(r) or {}).get("pnl")) for r in rows]
    vals = [v for v in vals if v is not None]
    if not vals:
        return ""
    tot = round(sum(vals), 2)
    return f" \u00b7 P&L {'+' if tot >= 0 else '\u2212'}\u20b9{abs(tot):,.2f}"


def manual_list(name):
    """Manual Entry cards of one index, in a section per order mode (Live / Dry run, Sandbox when used): each
    with its open cards, then Completed folded away, and its own P&L. Display only."""

    def draw(place, live, compact, name=name):
        all_rows = om_rows("manual", name)
        if compact:
            rows = [r for r in all_rows if not is_completed(r)]
            section(f"Manual Entry ({len(rows)})", "edit_note", rows,
                    "No open manual entries - add one above." if all_rows else "No manual entries yet - add one above.",
                    place, name)
            return
        for mode, mrows in mode_sections(all_rows):
            label = brokers.MODE_LABELS[mode].upper()
            done = [r for r in mrows if is_completed(r)]        # exited / cancelled (user, 8 Dec): folded away
            rows = [r for r in mrows if not is_completed(r)]
            cur = "  (current mode)" if mode == config.BROKER_MODE else ""
            col = {"live": "text-red-5", "dry": "text-blue-5", "sandbox": "text-orange-5"}.get(mode, "")
            ui.add_css(".bep-mode-head > .q-expansion-item__container > .q-expansion-item__content > .nicegui-expansion-content "
                       "{ padding: 8px 0 0; }")          # no side inset: the cards keep their full width
            store = app.storage.client.setdefault("om_fold", {})      # each section folds on its own, open at first
            key = f"manual_sec:{name}:{mode}"
            exp = ui.expansion(value=store.get(key, True)).classes("w-full bep-mode-head").props(
                f'dense header-class="border-b border-slate-700" data-mode="{mode}"')
            exp.on_value_change(lambda e, key=key: store.__setitem__(key, bool(e.value)))
            with exp.add_slot("header"):
                with ui.row().classes("items-baseline gap-2 grow cursor-pointer"):
                    ui.label(f"{name} \u00b7 {label}").classes(f"text-md font-bold {col}")
                    ui.label(f"{len(rows)} open{mode_pnl_text(mrows)}{cur}").classes("text-xs opacity-70")
            with exp:
                card_list(name, rows, place, live, f"No open {brokers.MODE_LABELS[mode]} entries.")
                if done:
                    with fold(f"manual_done:{name}:{mode}", completed_title(done), "task_alt"):
                        ui.label("Placed and finished: exited (SL / Target / trail / square-off / exit time) or "
                                 "cancelled before a fill. Delete removes a card for good.").classes("text-xs opacity-60")
                        card_list(name, done, place, live, "")
    om_list(name, "manual entries", "edit_note", draw, kind="manual")


# ====================================================================== Orders
def orders_page():
    with ui.row().classes("w-full items-center justify-between"):
        ui.label("Order Details").classes("text-2xl font-bold page-title")
        with ui.row().classes("gap-2"):
            ui.button("Square off all", icon="logout", on_click=square_off_all_dialog).props("dense color=red-8")
            ui.button("CSV", icon="download", on_click=lambda: ui.download(
                export_utils.build_csv(engine.display_rows(), ORDER_EXPORT_COLUMNS),
                f"bep_orders_{datetime.now().strftime('%Y-%m-%d')}.csv")).props("dense outline")
            ui.button("XLSX", icon="download", on_click=lambda: ui.download(
                export_utils.build_xlsx(engine.display_rows(), ORDER_EXPORT_COLUMNS),
                f"bep_orders_{datetime.now().strftime('%Y-%m-%d')}.xlsx")).props("dense outline")
    od_filter = {"index": "All"}
    names = engine.card_indexes()
    with ui.row().classes("w-full items-center gap-3"):
        summary = ui.label("").classes("text-sm")
        if len(names) > 1:                            # NIFTY / SENSEX (decision 75)
            ui.toggle(["All"] + names, value="All",
                      on_change=lambda ev: (od_filter.update(index=ev.value or "All"), render())) \
                .props("dense no-caps size=sm")
    with ui.card().classes("w-full"):
        table = ui.table(columns=ORDER_COLUMNS, rows=[], row_key="id").classes("w-full").props("dense flat")
        table.add_slot("body-cell-status", '''
            <q-td key="status" :props="props">
                <q-badge :color="props.value === 'SENT' ? 'green' : props.value === 'DRY RUN' ? 'blue' : props.value === 'FAILED' ? 'red' : 'orange'">{{ props.value }}</q-badge>
            </q-td>''')
        for col in ("points", "pnl"):
            table.add_slot(f"body-cell-{col}", f'''
            <q-td key="{col}" :props="props" :class="typeof props.value === 'number' ? (props.value >= 0 ? 'text-green-6 text-weight-bold' : 'text-red-6 text-weight-bold') : (typeof props.row.open_{col} === 'number' ? (props.row.open_{col} >= 0 ? 'text-green-6' : 'text-red-6') : '')">{{{{ typeof props.value === 'number' ? props.value : (typeof props.row.open_{col} === 'number' ? props.row.open_{col} + ' (open)' : props.value) }}}}</q-td>''')
        table.add_slot("body-cell-kind", '''
            <q-td key="kind" :props="props" :class="props.row.partial ? 'text-deep-orange-4 text-italic' : ''"
                  :style="props.row.partial ? 'padding-left: 28px' : ''">{{ props.value }}
                <q-icon v-if="props.row.detail" name="info_outline" size="16px" class="q-ml-xs cursor-pointer od-info"
                        color="grey-5">
                    <q-tooltip v-if="!$q.platform.has.touch" max-width="460px" class="text-body2"
                               style="white-space: pre-line">{{ props.row.detail.split(' | ').join('\\n') }}</q-tooltip>
                    <q-menu v-else max-width="92vw">
                        <div class="q-pa-sm text-body2" style="white-space: pre-line; max-width: 460px">{{ props.row.detail.split(' | ').join('\\n') }}</div>
                    </q-menu>
                </q-icon>
            </q-td>''')
        with ui.row().classes("w-full items-baseline justify-end gap-3 px-2 pt-2 border-t border-slate-700"):
            total_lbl = ui.label("").classes("text-lg font-bold")      # bottom of the table: total P&L (user, 1 Dec)
            total_sub = ui.label("").classes("text-xs opacity-70")
    ui.label("Entry / Exit are the order's fills: from the Upstox order book (Live), assumed at the LTP (Sandbox) "
             "or the paper broker on the live LTP (Dry run). The SL is an SL-M order at the exchange; the target, "
             "the trail moves and CANDLE rules are watched by the app (exit = the SL order becomes MARKET). "
             "Captured Points = Exit \u2212 Entry.").classes("text-xs opacity-70")

    table.add_slot("body-cell-rules", '''
        <q-td key="rules" :props="props" style="white-space: normal; max-width: 220px">
            <q-btn v-if="props.row.rules_edit" dense flat no-caps size="sm" color="primary" icon="tune"
                   :label="props.row.rules_text || 'Set SL / Target'" @click="() => $parent.$emit('rules', props.row.id)" />
            <span v-else class="text-caption">{{ props.row.rules_text }}</span>
        </q-td>''')

    def open_rules(e):
        rid = e.args
        r = next((o for o in engine.order_log if o["id"] == rid), None)
        if not r or not engine.order_rule_editable(r):
            ui.notify("This order can no longer be changed.", type="warning")
            return
        cfg = config.AUTO_ORDER.get(r["index"], {})
        with ui.context.client.layout, ui.dialog() as dlg, ui.card().style("width: 460px"):
            ui.label(f"{r['index']} {r['strike']}{r['opt']} \u2014 SL / Target").classes("text-lg font-bold")
            lim = bool(engine._bk(r))
            ui.label("A change REPLACES this order's SL / Target. LTP / POINT SL: the exchange SL order is moved; "
                     "CANDLE: watched by the app on candle closes (a far safety SL-M stays at the exchange); Target: watched "
                     "by the app, at the target the SL order becomes MARKET.").classes("text-xs opacity-70")

            def setter(kind):
                def on_set(rule):
                    dlg.close()
                    guarded_sl_set(kind, rule, trade_tracker._f(r.get("entry")),
                                   lambda rl: engine.set_order_custom(rid, kind, rl))
                return on_set
            cur_rule = (lambda k: json.dumps(engine.order_rule(r, k)) if engine.order_rule(r, k) else "") if lim \
                else (lambda k: r.get("c_" + k))
            rule_toggle("SL", "sl", cur_rule("sl"), "none" if lim else f"Common {cfg.get('sl', '')} {cfg.get('sl_type', '')}",
                        False, setter("sl"))
            rule_toggle("Target", "tgt", cur_rule("tgt"), "none" if lim else "Common (as sent)", False, setter("tgt"),
                        allow_none=lim)
            t = engine.order_trail(r)

            def open_trail():
                dlg.close()
                cur = {"on": True, "type": "LTP", "trigger": t["trigger"], "point": t["step"], "gap": t["gap"]} if t \
                    else {**engine.setup_trail(r["index"]), "on": True}
                trail_dialog(r["index"], {}, cur=cur, on_save=lambda tr: engine.set_order_trail(rid, tr),
                             note="This replaces the order's trailing SL (it moves the exchange SL order).")
            with ui.row().classes("items-center gap-2"):
                ui.label("Trailing: " + ((f"Trail {t['trigger']:g}/{t['gap']:g} (app)" if t else "none (app)") if lim
                                         else (engine.trail_text(r) or "none (app)"))).classes("text-sm")
                ui.button("Set trailing" if not t else "Change", icon="trending_up", on_click=open_trail) \
                    .props("dense flat no-caps color=primary")
            ui.button("Close", on_click=dlg.close).props("flat")
        dlg.open()
    table.on("rules", open_rules)

    table.add_slot("body-cell-action", '''
        <q-td key="action" :props="props" style="white-space: nowrap">
            <q-btn v-if="props.row.card_action" dense unelevated no-caps size="sm" color="indigo-7" icon="restore_page"
                   label="Show card" @click="() => $parent.$emit('showcard', props.row.id)" class="q-mr-xs">
                <q-tooltip>Its Order Management card was deleted: show it again on Manual Entry</q-tooltip></q-btn>
            <q-btn v-if="props.row.md_action" dense unelevated no-caps size="sm" color="primary" icon="edit_note"
                   label="Modify" @click="() => $parent.$emit('modifyentry', props.row.id)" class="q-mr-xs" />
            <q-btn v-if="props.row.cx_action" dense unelevated no-caps size="sm" color="orange-9" icon="cancel"
                   :label="props.row.cx_action" @click="() => $parent.$emit('cancellimit', props.row.id)" class="q-mr-xs" />
            <q-btn v-if="props.row.pe_action" dense unelevated no-caps size="sm" color="deep-orange-8" icon="content_cut"
                   label="Partial" @click="() => $parent.$emit('partialexit', props.row.id)" class="q-mr-xs" />
            <q-btn v-if="props.row.co_action" dense flat no-caps size="sm" color="blue-grey-5" icon="task_alt"
                   label="Closed in Upstox" @click="() => $parent.$emit('closedoutside', props.row.id)" class="q-mr-xs">
                <q-tooltip>You sold it in the Upstox app: close it here without a SELL</q-tooltip></q-btn>
            <q-btn v-if="props.row.sq_action" dense unelevated no-caps size="sm" color="red-8" icon="logout"
                   :label="props.row.sq_action" @click="() => $parent.$emit('squareoff', props.row.id)" />
            <span v-else class="text-caption">{{ props.row.sq_text }}</span>
        </q-td>''')
    table.on("squareoff", lambda e: square_off_dialog(e.args))
    table.on("partialexit", lambda e: partial_exit_dialog(e.args))
    table.on("closedoutside", lambda e: closed_outside_dialog(e.args))
    table.on("cancellimit", lambda e: cancel_limit_dialog(e.args))
    table.on("modifyentry", lambda e: modify_entry_dialog(e.args))

    def show_card(e):
        msg = engine.restore_card(e.args)
        if not msg:
            ui.notify("This order is closed or already has a card.", type="warning")
            return
        ui.notify(msg, type="positive")
        ui.navigate.to("/order-management/manual-entry")
    table.on("showcard", show_card)

    def render():
        for r in engine.order_log:
            parts = [f"{'SL' if k == 'sl' else 'Tgt'} {exit_rules.describe(exit_rules.parse(r.get('c_' + k)))}"
                     for k in ("sl", "tgt") if exit_rules.parse(r.get("c_" + k))]
            st = engine._bk(r)
            if st:                                      # broker position: where its SL is now
                parts.append(positions.summary(st))
                if st.get("parts"):                     # partial exits (lots @ price)
                    lot = config.INDEXES.get(r.get("index"), {}).get("lot_size", 1) or 1
                    parts.append("Partial " + ", ".join(f"{int(x['qty']) // lot} lot @ {x['price']:g}"
                                                        for x in st["parts"]))
            if engine.trail_text(r):
                parts.append(engine.trail_text(r))
            src = engine.sl_source(r)
            if src:                                     # the trailing SL replaced the SL rule (most recent wins)
                parts.append(f"SL by the trail since {src['since'][:5]}"
                             + (f" (replaced {src['replaced']})" if src["replaced"] else ""))
            r["rules_text"] = " \u00b7 ".join(parts) + (f" \u2192 {r['c_done']}" if r.get("c_done") else "")
            r["cx_action"] = "Cancel order" if engine.entry_cancellable(r) else ""
            r["rules_edit"] = engine.order_rule_editable(r)
            r["md_action"] = bool(engine._bk(r)) and engine.entry_modifiable(r)
            sq = str(r.get("sq") or "")
            r["sq_action"] = "Retry square off" if sq.startswith("FAILED") and trade_tracker._f(r.get("exit")) is None \
                else ("Square off" if engine.is_open(r) else "")
            r["sq_text"] = f"Squared off {sq}" if sq else ""
            r["pe_action"] = bool(engine.partial_exitable(r))
            r["card_action"] = engine.card_restorable(r)
            r["co_action"] = engine.outside_closable(r)
        rows = engine.display_rows()                  # orders + their partial-exit rows (open P&L on lots held)
        if od_filter["index"] != "All":
            rows = [x for x in rows if x.get("index") == od_filter["index"]]
        table.rows = rows
        table.update()
        s = engine.pnl_summary(rows)
        summary.set_text(f"{s['orders']} orders · {s['closed']} closed"
                         + (f" (incl. {s['partials']} partial exit{'s' if s['partials'] != 1 else ''})"
                            if s["partials"] else "")
                         + f" · {s['wins']} won · points {s['points']:+.2f} · P&L ₹{s['pnl']:,.2f}"
                         + (f" · open {s['open']}: P&L ₹{s['open_pnl']:,.2f}" if s["open"] else ""))
        total_lbl.set_text(f"Total P&L ₹{s['total']:,.2f}")
        total_lbl.classes(remove="text-green-5 text-red-5", add="text-green-5" if s["total"] >= 0 else "text-red-5")
        total_sub.set_text(f"closed ₹{s['pnl']:,.2f} ({s['closed']} rows, points {s['points']:+.2f})"
                           + (f" + open ₹{s['open_pnl']:,.2f} ({s['open']} open, points {s['open_points']:+.2f})"
                              if s["open"] else ""))
    when_changed(["orders"], render)


# ====================================================================== Setup (once a day)
def setup_page():
    ui.label("Setup").classes("text-2xl font-bold page-title")
    ui.label("Needed once a day. Everything here is saved on this computer and comes back after a restart "
             "(the Upstox token only for the same day); the order mode after a restart is Order mode › Start in.").classes("text-xs opacity-70")

    with ui.row().classes("w-full gap-4 items-stretch"):
        # ---- Upstox
        with setup_section("Upstox", "key", "flex-1 min-w-[250px]"):
            token = ui.input("Upstox access token", password=True, password_toggle_button=True).classes("w-full")
            conn = ui.label(engine.connection_text).classes("text-sm")

            async def connect():
                conn.set_text("Testing...")
                ok, text = await engine.connect(token.value)
                conn.set_text(text)
                ui.notify(text, type="positive" if ok else "negative")
            ui.button("Save & test connection", icon="link", on_click=connect).classes("w-full")
            ui.label("A verified token is saved on this computer for today only, so a restart the same day "
                     "reconnects automatically.").classes("text-xs opacity-70")
            ui.button("Forget saved token", icon="delete", on_click=lambda: (engine.forget_token(),
                                                                             ui.notify("Saved token deleted"))) \
                .props("flat dense no-caps color=grey-6")
            ui.timer(1.0, lambda: conn.set_text(engine.connection_text))

        # ---- BEP files
        with setup_section("BEP files", "upload_file", "flex-1 min-w-[250px]"):
            import bep as _bep
            uploaders = {}
            for name in config.INDEXES:
              with ui.column().classes("w-full gap-1 p-2 rounded border border-gray-500/40"):
                  status = ui.label(_bep.status_text(name)).classes("text-sm opacity-80")
                  result = ui.label(engine.bep_upload_text[name]).classes("text-sm")

                  async def on_upload(e, name=name, status=status, result=result):
                      if hasattr(e, "file"):
                          data, fname = await e.file.read(), getattr(e.file, "name", "")
                      else:
                          data, fname = e.content.read(), getattr(e, "name", "")
                      engine.upload_bep(name, data, fname)
                      result.set_text(engine.bep_upload_text[name])
                      status.set_text(_bep.status_text(name))
                      try:
                          uploaders[name].reset()
                      except Exception:
                          pass
                  up = uploaders[name] = ui.upload(on_upload=on_upload, auto_upload=True, max_files=1).props("accept=.csv").classes("hidden")
                  ui.button(f"Upload {name} BEP CSV", icon="upload", on_click=lambda u=up: u.run_method("pickFiles")) \
                      .classes("w-full")
                  if not config.INDEXES[name]["enabled"]:      # SENSEX (decision 75)
                      ui.label(f"{name}: optional, for Manual Entry's BEP; a strike not in the file is calculated.") \
                          .classes("text-xs opacity-70")

        # ---- Scanner
        with setup_section("Scanner", "radar", "flex-1 min-w-[250px]"):
            total = 2 * config.STRIKES_EACH_SIDE + 1
            slider = ui.slider(min=1, max=11, step=2, value=total).classes("w-full")
            ui.label().bind_text_from(slider, "value", lambda v: f"{int(v)} strikes (centre ± {(int(v) - 1) // 2})") \
                .classes("text-sm")
            ui.button("Save strike count", on_click=lambda: (engine.set_strike_count(int(slider.value)),
                                                             ui.notify("Strike count saved", type="positive"))) \
                .classes("w-full")
            interval = ui.number("Scan interval (seconds)", value=config.SCAN_INTERVAL_SECONDS, min=1, step=1,
                                 precision=0).classes("w-full")

            def save_interval():
                if not interval.value or int(interval.value) < 1:
                    ui.notify("Scan interval must be at least 1 second.", type="negative")
                    return
                engine.set_scan_interval(int(interval.value))
                ui.notify("Scan interval saved", type="positive")
            ui.button("Save scan interval", on_click=save_interval).classes("w-full")
            ui.button("Rescan from 09:15", icon="restart_alt", on_click=lambda: (engine.rescan(),
                                                                                ui.notify("Rescanning from 09:15"))) \
                .props("color=orange-8").classes("w-full")

        # ---- Trading controls
        with setup_section("Trading", "shield", "flex-1 min-w-[250px]"):
            ui.label("Dry run / Sandbox / Live: the order mode in Broker orders below (after a restart: its Start in).") \
                .classes("text-sm")
            ui.number("Max trades/day (Live / Sandbox: warn at \u26a1)", value=config.AUTO_ORDER_DAILY_LIMIT, min=1,
                      precision=0, step=1,
                      on_change=lambda ev: engine.set_daily_limit(int(ev.value or 1))).classes("w-full") \
                .tooltip("Trades = entries that filled (fully or in part) or still wait at the exchange, in the "
                         "current mode. Once reached: \u26a1 / Add & place ask 'Place anyway?'; an order nobody "
                         "clicks (PENDING firing, Pair Auto order) is not placed. Dry run is not counted.")
            def algo_text():
                return "Resume algo" if config.AUTO_ORDER_PAUSED else "Pause algo"

            def toggle_algo():
                engine.toggle_algo_pause()
                algo_btn.set_text(algo_text())
                algo_btn.props("icon=" + ("play_arrow" if config.AUTO_ORDER_PAUSED else "pause")
                               + (" color=green" if config.AUTO_ORDER_PAUSED else " color=orange-8"))
            algo_btn = ui.button(algo_text(), on_click=toggle_algo).props(
                "icon=" + ("play_arrow color=green" if config.AUTO_ORDER_PAUSED else "pause color=orange-8")) \
                .classes("w-full").tooltip("Pause algo: no new entry orders (exits, SL and square-off still work); "
                                           "the header shows ALGO PAUSED")
            ui.label("Pause alerts is the bell in the header.").classes("text-xs opacity-70")
        # ---- Ticker (user, 2 Dec: ticker.py; up to 10 own items, saved)
        with setup_section("Ticker", "view_week", "flex-1 min-w-[300px]").props("id=ticker"):
            ui.label(f"Scrolling bar under the header: NIFTY, GIFT NIFTY and up to {config.TICKER_MAX} items of "
                     f"your own (index / stock / future). One Upstox quote call for all every "
                     f"{config.TICKER_SECONDS} s in market hours.").classes("text-xs opacity-70")
            ui.switch("Show the ticker in this browser", value=not app.storage.user.get("ticker_hidden"),
                      on_change=lambda e: (app.storage.user.update(ticker_hidden=not e.value),
                                           ui.navigate.reload()))
            items_box = ui.column().classes("w-full gap-1")

            def draw_items():
                items_box.clear()
                with items_box:
                    if not config.TICKER_ITEMS:
                        ui.label("No items of your own yet.").classes("text-xs opacity-60")
                    for t in config.TICKER_ITEMS:
                        with ui.row().classes("w-full items-center no-wrap gap-2"):
                            ui.label(t["label"]).classes("text-sm font-medium")
                            ui.label(t["key"]).classes("text-xs opacity-50 ellipsis")
                            ui.space()
                            ui.button(icon="close", on_click=lambda k=t["key"]: remove(k), color=None) \
                                .props("flat round dense size=sm").tooltip("Remove from the ticker")

            def remove(key):
                config.TICKER_ITEMS = ticker.remove_item(config.TICKER_ITEMS, key)
                settings_store.save()
                draw_items()
            with ui.row().classes("w-full items-end no-wrap gap-2"):
                q = ui.input("Search (e.g. BANKNIFTY, RELIANCE, NIFTY FUT)").classes("flex-1")
                found = ui.select({}, label="Pick").classes("flex-1")
            hits = {}

            async def search():
                if not engine.connected:
                    ui.notify("Connect Upstox first (token above).", type="warning")
                    return
                text = (q.value or "").strip()
                if not text:
                    return
                res, err = await run.io_bound(engine.client.search_instruments, text)
                if err or not res:
                    ui.notify(f"Nothing found for {text}" + (f" ({err})" if err else ""), type="warning")
                    return
                hits.clear()
                hits.update({r["key"]: r for r in res})
                found.set_options({r["key"]: f"{r['symbol']} · {r['segment']}" + (f" · {r['expiry']}" if r["expiry"]
                                                                                   else "") for r in res})
                found.set_value(res[0]["key"])
            q.on("keydown.enter", search)

            def add():
                r = hits.get(found.value)
                if not r:
                    ui.notify("Search and pick an instrument first.", type="warning")
                    return
                label = r["symbol"] if r["type"] != "INDEX" else (r["symbol"] or r["name"])
                items, err = ticker.add_item(config.TICKER_ITEMS, r["key"], label)
                if err:
                    ui.notify(err, type="warning")
                    return
                config.TICKER_ITEMS = items
                settings_store.save()
                engine._ticker_at = -1e9                     # fetch its price on the next second
                draw_items()
                ui.notify(f"{label} added to the ticker.", type="positive")
            with ui.row().classes("gap-2"):
                ui.button("Search", icon="search", on_click=search).props("dense no-caps")
                ui.button("Add", icon="add", on_click=add).props("dense no-caps color=green-7")
            draw_items()
        # ---- Appearance (user, 2 Dec: themes.py; per browser, display only)
        with setup_section("Appearance", "palette", "flex-1 min-w-[250px]"):
            desc = ui.label(themes.THEMES[theme_name()]["desc"]).classes("text-xs opacity-70")

            def pick(ev):
                desc.set_text(themes.THEMES[apply_theme(ev.value)]["desc"])
            ui.select(themes.OPTIONS, value=theme_name(), label="Theme", on_change=pick).classes("w-full max-w-xs")
            ui.label("Remembered in this browser (PC and phone each keep their own). The round button at the "
                     "right of the header switches between Dark and the last light theme.").classes("text-xs opacity-70")

    broker_card()
    for name in config.INDEXES:
        order_defaults_card(name)


_STATUS_COLOR = {"COMPLETE": "green", "CANCELLED": "grey-7", "REJECTED": "red", "OPEN": "blue",
                 "TRIGGER_PENDING": "orange-8", "SENT": "blue-grey", "UNKNOWN": "grey-6"}


def broker_card():
    """Setup > Broker orders: the order mode (Dry run / Sandbox / Live) of EVERY order, the Upstox order settings,
    the sandbox token and the Test order panel."""
    name = engine.active()[0] if engine.active() else next(iter(config.INDEXES))
    with ui.card().classes("w-full"):
        card_title("Broker orders (Upstox direct)", "account_balance")
        ui.label("The mode applies to every order: Order Management cards and the Test order "
                 "panel. Entry = market BUY; after the fill an SL-M SELL waits at the exchange (trailing moves it; "
                 "target / candle SL / square-off turn it into MARKET).").classes("text-xs opacity-70")
        with ui.row().classes("w-full gap-6 items-start"):
            # ---- mode + settings
            with ui.column().classes("flex-1 min-w-[300px] gap-4"):
                with setup_section("Order mode", "toggle_on", "w-full"):
                    ui.select({"upstox": "Upstox"}, value=config.BROKER["broker"], label="Broker") \
                        .props("disable").classes("w-full").tooltip("Only Upstox for now (brokers/ adapters)")
                    mode = ui.toggle(dict(brokers.MODE_LABELS), value=config.BROKER_MODE)
                    mode_note = ui.label("").classes("text-xs opacity-70")

                    def show_mode():
                        mode_note.set_text({
                            "dry": "Dry run: nothing is sent; a paper broker fills orders on the live LTP.",
                            "sandbox": "Sandbox: sent to api-sandbox.upstox.com with the sandbox token (no real money). "
                                       "It has no order status, so fills are assumed at the LTP.",
                            "live": "LIVE: real orders on your Upstox account. Needs the static IP registered in your "
                                    "Upstox app (else error UDAPI1154)."}[config.BROKER_MODE])

                    def on_mode(ev):
                        if ev.value == config.BROKER_MODE:
                            return
                        if ev.value != "live":
                            engine.set_broker_mode(ev.value)
                            show_mode()
                            return
                        with ui.dialog() as dlg, ui.card():
                            ui.label("Switch to LIVE? Every order (Order Management, Pair Auto order, Test order) will be a real "
                                     "Upstox order with real money.")
                            with ui.row():
                                ui.button("Cancel", on_click=dlg.close)
                                ui.button("Yes, live", on_click=lambda: (engine.set_broker_mode("live"), dlg.close())) \
                                    .props("color=red")
                        dlg.on("hide", lambda: (mode.set_value(config.BROKER_MODE), show_mode()))
                        dlg.open()
                    mode.on_value_change(on_mode)
                    show_mode()
                    start_sel = ui.select(dict(brokers.MODE_LABELS), value=config.BROKER_START_MODE,
                                          label="Start in (after every restart / update.sh)").classes("w-full") \
                        .tooltip("The order mode the app is in when it starts. Live: after a restart (update.sh, a "
                                 "crash, the server rebooting) real orders can go out at once: Pair cards with Auto "
                                 "order ON and armed entries act without anyone watching.")

                    def on_start(ev):
                        if ev.value == config.BROKER_START_MODE:
                            return
                        if ev.value != "live":
                            ui.notify(engine.set_start_mode(ev.value), type="positive")
                            return
                        with ui.dialog() as sdlg, ui.card():
                            ui.label("Start in LIVE after every restart? After update.sh, a crash or a server reboot "
                                     "the app is Live at once: open Live positions are managed, and Pair cards with "
                                     "Auto order ON and armed entries can place real orders without anyone watching.")
                            with ui.row():
                                ui.button("Cancel", on_click=sdlg.close)
                                ui.button("Yes, start in Live", on_click=lambda: (
                                    ui.notify(engine.set_start_mode("live"), type="positive"), sdlg.close())) \
                                    .props("color=red")
                        sdlg.on("hide", lambda: start_sel.set_value(config.BROKER_START_MODE))
                        sdlg.open()
                    start_sel.on_value_change(on_start)
                    with ui.row().classes("w-full items-end gap-2 no-wrap"):          # decision 77
                        eod_in = ui.input("Exit time (Intraday, HH:MM)", value=config.EOD_EXIT_TIME) \
                            .classes("flex-1") \
                            .tooltip("Intraday positions exit (SL order -> MARKET) and unfilled entries are "
                                     "cancelled at this time; no automatic orders after it. 09:30-15:24: Upstox "
                                     "squares off F&O intraday at 3:25 PM (with a charge). Delivery positions are "
                                     "held overnight and exit at this time only on their expiry day. Saved.")

                        def save_eod(eod_in=eod_in):
                            msg = engine.set_exit_time(eod_in.value)
                            ui.notify(msg, type="positive" if msg.startswith("Exit time") else "negative")
                            eod_in.set_value(config.EOD_EXIT_TIME)
                        ui.button("Save", icon="save", on_click=save_eod).props("dense flat no-caps")
                    mp = ui.number("Market protection % (market / SL-M orders; -1 = automatic)",
                                   value=config.BROKER["market_protection"], min=-1, max=25, step=1, precision=0) \
                        .classes("w-full")
                    algo = ui.input("Algo name (X-Algo-Name header; leave empty until Upstox gives one)",
                                    value=config.BROKER["algo_name"]).classes("w-full")

                    def save_settings():
                        v = int(mp.value if mp.value is not None else -1)
                        if v == 0 or v < -1 or v > 25:
                            ui.notify("Market protection must be -1 (automatic) or 1 to 25. 0 is rejected by Upstox "
                                      "for market orders.", type="negative")
                            return
                        ui.notify(engine.save_broker_settings(v, algo.value), type="positive")
                    ui.button("Save broker settings", icon="save", on_click=save_settings).classes("w-full")

                with setup_section("Sandbox token", "science", "w-full"):
                    sb_token = ui.input("Upstox sandbox token (30 days)", password=True,
                                        password_toggle_button=True).classes("w-full")
                    sb_text = ui.label(engine.sandbox_token_text()).classes("text-xs opacity-70")

                    def save_sb():
                        ui.notify(engine.save_sandbox_token(sb_token.value))
                        sb_token.set_value("")
                    with ui.row().classes("w-full gap-2"):
                        ui.button("Save sandbox token", icon="key", on_click=save_sb)
                        ui.button("Forget", icon="delete", on_click=engine.forget_sandbox_token) \
                            .props("flat dense no-caps color=grey-6")
                    ui.label("Create it at Upstox developer > Manage Apps > New Sandbox App > Generate.") \
                        .classes("text-xs opacity-70")

            # ---- test order form
            with setup_section("Test order", "send", "flex-1 min-w-[320px]"):
                ui.label("Place, modify, cancel and check one order through the current mode. Use 1 lot. "
                         "Needs the Upstox connection (option key and LTP).").classes("text-xs opacity-70")
                with ui.row().classes("w-full gap-2 no-wrap items-end"):
                    strike = ui.number("Strike", step=config.INDEXES[name]["strike_interval"], precision=0) \
                        .classes("flex-1")
                    opt = ui.toggle(["CE", "PE"], value="CE")
                    lots = ui.number("Lots", value=1, min=1, step=1, precision=0).classes("w-20")
                with ui.row().classes("w-full gap-2 items-end no-wrap"):
                    side = ui.toggle(["BUY", "SELL"], value="BUY")
                    otype = ui.select(["LIMIT", "SL", "SL-M", "MARKET"], value="LIMIT", label="Type").classes("w-28")
                    ltp_lbl = ui.label("LTP -").classes("text-sm opacity-80")

                    async def get_ltp():
                        if not strike.value:
                            return
                        v = await engine.quote_option(name, int(strike.value), opt.value)
                        ltp_lbl.set_text(f"LTP {v:.2f}" if v is not None else "LTP -")
                    ui.button(icon="refresh", on_click=get_ltp).props("flat round dense").tooltip("Fetch the LTP")
                with ui.row().classes("w-full gap-2 no-wrap"):
                    price = ui.number("Limit price", step=0.05, format="%.2f").classes("flex-1")
                    trigger = ui.number("Trigger price", step=0.05, format="%.2f").classes("flex-1")

                def show_fields():
                    price.set_visibility(otype.value in ("LIMIT", "SL"))
                    trigger.set_visibility(otype.value in ("SL", "SL-M"))
                otype.on_value_change(lambda _e: show_fields())
                show_fields()

                async def do_place():
                    if not strike.value or not lots.value:
                        ui.notify("Enter the strike and lots.", type="warning")
                        return
                    if int(lots.value) > 1:
                        ui.notify("Test orders: 1 lot is enough.", type="warning")

                    async def go():
                        ok, text = await engine.test_place(name, int(strike.value), opt.value, int(lots.value),
                                                           side.value, otype.value, price.value, trigger.value)
                        ui.notify(text, type="positive" if ok else "negative")
                    if config.BROKER_MODE != "live":
                        await go()
                        return
                    with ui.dialog() as dlg, ui.card():
                        ui.label(f"Place a REAL {side.value} {otype.value} order for {int(lots.value)} lot(s) of "
                                 f"{int(strike.value)}{opt.value}?").classes("font-bold")
                        with ui.row():
                            ui.button("Cancel", on_click=dlg.close)

                            async def yes():
                                dlg.close()
                                await go()
                            ui.button("Place live order", on_click=yes).props("color=red")
                    dlg.open()
                ui.button("Place test order", icon="send", on_click=do_place).classes("w-full")

        # ---- test orders list
        ui.label("Test orders (this session)").classes("font-bold mt-2")
        box = ui.column().classes("w-full gap-1")

        def modify_dialog(t):
            with ui.context.client.layout, ui.dialog() as dlg, ui.card().style("width: 380px"):
                ui.label(f"Modify {t['id']} ({t['strike']}{t['opt']} {t['side']})").classes("font-bold")
                mt = ui.select(["LIMIT", "SL", "SL-M", "MARKET"], value=t["type"], label="Type").classes("w-full")
                mp_ = ui.number("Limit price", value=t["price"] or None, step=0.05, format="%.2f").classes("w-full")
                mtr = ui.number("Trigger price", value=t["trigger"] or None, step=0.05, format="%.2f") \
                    .classes("w-full")

                def vis():
                    mp_.set_visibility(mt.value in ("LIMIT", "SL"))
                    mtr.set_visibility(mt.value in ("SL", "SL-M"))
                mt.on_value_change(lambda _e: vis())
                vis()

                async def save():
                    dlg.close()
                    ok, text = await engine.test_modify(
                        t["id"], mt.value, mp_.value if mt.value in ("LIMIT", "SL") else None,
                        mtr.value if mt.value in ("SL", "SL-M") else None)
                    ui.notify(text, type="positive" if ok else "negative")
                with ui.row():
                    ui.button("Cancel", on_click=dlg.close)
                    enter_btn("Modify", on_click=save).props("color=primary")
            dlg.open()

        async def act(fn, *args):
            ok, text = await fn(*args)
            ui.notify(text, type="positive" if ok else "negative")

        def render():
            box.clear()
            with box:
                if not engine.test_orders:
                    ui.label("None yet.").classes("text-sm opacity-60")
                for t in engine.test_orders:
                    same_mode = t["mode"] == config.BROKER_MODE
                    final = t["status"] in ("COMPLETE", "CANCELLED", "REJECTED")
                    with ui.row().classes("w-full items-center gap-2 text-sm no-wrap"):
                        ui.label(t["time"]).classes("opacity-60 w-16")
                        ui.badge(brokers.MODE_LABELS[t["mode"]]).props("outline color=grey-6")
                        ui.label(f"{t['side']} {t['qty']} {t['strike']}{t['opt']}").classes("w-36")
                        px = {"MARKET": "market", "LIMIT": f"limit {t['price']:.2f}",
                              "SL-M": f"SL-M trg {t['trigger']:.2f}",
                              "SL": f"SL trg {t['trigger']:.2f} lmt {t['price']:.2f}"}.get(t["type"], t["type"])
                        ui.label(px).classes("w-44")
                        ui.badge(t["status"].replace("_", " ")).props(f"color={_STATUS_COLOR.get(t['status'], 'grey')}")
                        if t["filled"]:
                            ui.label(f"{t['filled']} @ {t['avg']:.2f}")
                        ui.label(t["id"]).classes("opacity-60 text-xs")
                        ui.label(t["msg"] or "").classes("opacity-70 text-xs ellipsis flex-1")
                        if same_mode:
                            ui.button(icon="refresh", on_click=lambda t=t: act(engine.test_status, t["id"])) \
                                .props("flat round dense").tooltip("Status")
                            if not final:
                                ui.button(icon="edit", on_click=lambda t=t: modify_dialog(t)) \
                                    .props("flat round dense").tooltip("Modify")
                                ui.button(icon="close", on_click=lambda t=t: act(engine.test_cancel, t["id"])) \
                                    .props("flat round dense color=red").tooltip("Cancel")
                            if t["status"] == "COMPLETE" and config.BROKER_MODE != "sandbox":
                                ui.button(icon="logout", on_click=lambda t=t: act(engine.test_exit, t["id"])) \
                                    .props("flat round dense color=orange").tooltip("Exit the position of this tag")
            sb_text.set_text(engine.sandbox_token_text())
            if mode.value != config.BROKER_MODE:
                mode.set_value(config.BROKER_MODE)
                show_mode()
        when_changed(["broker"], render)


def order_defaults_card(name):
    """Setup > Order defaults: quantity, Target / SL / trail, per-type targets, the 09:15 Pair Auto order max and
    the exchange max SL for cards whose SL is CANDLE only."""
    ad_cfg = config.AUTO_ORDER[name]
    with ui.card().classes("w-full"):
        card_title(f"{name} — Order defaults", "tune")
        with ui.row().classes("w-full gap-4 items-stretch"):
            # ---- Default order (all orders)
            with setup_section("Default order (all orders)", "tune"):
                ad_qty = ui.number("Quantity (lots)", value=ad_cfg["qty"], min=1, precision=0, step=1).classes("w-full")
                with ui.row().classes("w-full gap-2 no-wrap"):
                    ad_tgt_type = ui.select(["POINT", "LTP"], value=ad_cfg.get("tgt_type", "POINT"), label="Target type").classes("flex-1")
                    ad_tgt = ui.number("Target value", value=ad_cfg["tgt"], min=0, step=1).classes("flex-1")
                with ui.row().classes("w-full gap-2 no-wrap"):
                    ad_sl_type = ui.select(["POINT", "LTP"], value=ad_cfg.get("sl_type", "POINT"), label="Stop loss type").classes("flex-1")
                    ad_sl = ui.number("Stop loss value", value=ad_cfg["sl"], min=0, step=1).classes("flex-1")
                ad_trail = ui.switch("Trailing SL", value=ad_cfg.get("trail", False))
                with ui.row().classes("w-full gap-2 no-wrap"):
                    ad_trail_trigger = ui.number("Trigger", value=ad_cfg.get("trail_trigger", 20), min=0, step=1).classes("flex-1")
                    ad_trail_point = ui.number("Point", value=ad_cfg.get("trail_point", 1), min=0, step=1).classes("flex-1")
                    ad_trail_gap = ui.number("Gap", value=ad_cfg.get("trail_gap", 20), min=0, step=1).classes("flex-1")
                for w in (ad_trail_trigger, ad_trail_point, ad_trail_gap):
                    w.bind_enabled_from(ad_trail, "value")
                ui.label("Trailing: once the high reaches entry + Trigger, the exchange SL moves to high - Gap (in "
                         "steps of Point), never down.").classes("text-xs opacity-70")
                ad_candle_safe = ui.switch("CANDLE SL: exchange safety SL-M", value=ad_cfg.get("candle_safety", True)) \
                    .tooltip("ON: a card whose SL is a CANDLE close also gets an SL-M at the exchange this many "
                             "points BELOW the candle level. It only fires on a crash inside the candle or when the "
                             "app / server / Upstox API is down. OFF: no exchange SL; only the app's candle close exits.")
                ad_candle_max = ui.number("Safety SL-M: points below the candle level",
                                          value=ad_cfg.get("candle_max_sl", 17), min=0, step=1).classes("w-full")
                ad_candle_max.bind_enabled_from(ad_candle_safe, "value")
                ui.label("CANDLE SL: your candle close is the exit (the app, ~1 s after the close). The exchange "
                         "SL-M sits below it, e.g. 5 min close below 219 → safety SL-M 202, so a dip inside the "
                         "candle does not exit you. Applies to new orders and to a CANDLE SL set after placing.") \
                    .classes("text-xs opacity-70")

            # ---- Order Management
            with setup_section("Order Management", "list_alt"):
                ui.label("Default target for new rows (each row can be changed until ordered; type follows "
                         "the Default order Target type)").classes("text-xs opacity-70")
                with ui.row().classes("w-full gap-2 no-wrap"):
                    ad_tgt_pair = ui.number("Pair", value=ad_cfg.get("tgt_pair", ad_cfg["tgt"]), min=0, step=1).classes("flex-1")
                    ad_tgt_star = ui.number("BEP Support \u2b50", value=ad_cfg.get("tgt_star", ad_cfg["tgt"]), min=0, step=1).classes("flex-1")
                    ad_tgt_manual = ui.number("Manual entry", value=ad_cfg.get("tgt_manual", ad_cfg["tgt"]), min=0, step=1).classes("flex-1")
                ad_warn_bep = ui.number("Warn at \u26a1 when LTP is more than X points above BEP (0 = off)",
                                        value=ad_cfg.get("warn_above_bep", 10), min=0, step=1).classes("w-full") \
                    .tooltip("BEP Support \u2b50, BEP cross Pair and Manual Entry cards: 'Check before placing' "
                             "shows the LTP - BEP difference")
                ad_pair_open = ui.number("09:15 Pair Auto order: max points above the price (0 = no limit)",
                                         value=ad_cfg.get("pair_open_max", 10), min=0, step=1).classes("w-full") \
                    .tooltip("09:15 rule of Pair cards with Auto order ON: the order goes only while the LTP is at "
                             f"most this many points above the leg's price (a leg that opened above waits up to "
                             f"{config.PAIR_OPEN_WAIT_MIN} min for it)")
                ad_expire = ui.number("Pair & \u2b50: expire after (min, 0 = never)",
                                      value=ad_cfg.get("expire_min", 15), min=0, step=1, precision=0) \
                    .classes("w-full") \
                    .tooltip("A TRIGGERED card not placed within this many minutes, or an entry armed / a Limit or "
                             "Stop-limit not filled within this many minutes of \u26a1, is cancelled and moved to "
                             "Expired (the price has likely gone too far). Manual Entry is not affected.")
                ad_star_win = ui.number("\u2b50 cards: strikes each side of ATM",
                                        value=ad_cfg.get("star_window", 4), min=0, max=20, step=1,
                                        precision=0).classes("w-full") \
                    .tooltip("A BEP Support first support gets a \u2b50 Order Management card when its strike is within "
                             "that candle's ATM \u00b1 this many strikes (4 \u00d7 50 = \u00b1200 points). The Support "
                             "board's own window stays as it is.")
                ad_max_loss = ui.number("Max loss per day ₹ (0 = off)",
                                        value=ad_cfg.get("max_loss_day", 2000), min=0, step=100).classes("w-full") \
                    .tooltip("Today's closed + open P&L of the orders in the current mode (Dry run, Sandbox or "
                             "Live; one value for all). Once the loss reaches this: \u26a1 / Add & place ask first, "
                             "an order nobody clicks (PENDING firing, Pair Auto order) is not placed, open positions "
                             "are left alone.")
                ml_note = ui.label("Max loss: every mode (Dry run / Sandbox / Live), that mode's orders only.") \
                    .classes("text-xs opacity-70")
                if not config.INDEXES[name]["enabled"]:       # SENSEX: Manual Entry only (decision 75)
                    for w in (ad_tgt_pair, ad_tgt_star, ad_pair_open, ad_expire, ad_star_win, ad_max_loss, ml_note):
                        w.set_visibility(False)
                    ui.label(f"{name} has Manual Entry cards only. Max loss per day: the "
                             f"{engine.active()[0] if engine.active() else 'NIFTY'} value counts "
                             "every index's orders together.").classes("text-xs opacity-70")

        with ui.row().classes("items-center gap-2"):
            ui.button("Save", icon="save", on_click=lambda: save())
        ad_status = ui.label("").classes("text-sm")

    def numbers():
        def num(v):
            return None if v is None else (int(v) if float(v) == int(v) else float(v))
        tgt, sl, qty = num(ad_tgt.value), num(ad_sl.value), num(ad_qty.value)
        if tgt is None or sl is None or tgt <= 0 or sl <= 0:
            return None, "Target and SL must be numbers above 0."
        if qty is None or qty < 1 or qty != int(qty):
            return None, "Quantity must be a whole number of at least 1."
        defaults = {k: num(w.value) for k, w in (("tgt_pair", ad_tgt_pair),
                                                     ("tgt_star", ad_tgt_star), ("tgt_manual", ad_tgt_manual))}
        if any(v is None or v <= 0 for v in defaults.values()):
            return None, "Default targets (Pair / BEP Support / Manual entry) must be numbers above 0."
        warn_bep = num(ad_warn_bep.value)
        if warn_bep is None or warn_bep < 0:
            return None, "Warn above BEP must be a number of 0 or more (0 = off)."
        pair_open = num(ad_pair_open.value)
        if pair_open is None or pair_open < 0:
            return None, "09:15 Pair max points must be a number of 0 or more (0 = no limit)."
        expire = num(ad_expire.value)
        if expire is None or expire < 0 or expire != int(expire):
            return None, "Pair & \u2b50 expire minutes must be a whole number of 0 or more (0 = never)."
        star_win = num(ad_star_win.value)
        if star_win is None or star_win < 0 or star_win != int(star_win):
            return None, "\u2b50 cards: strikes each side must be a whole number of 0 or more."
        max_loss = num(ad_max_loss.value)
        if max_loss is None or max_loss < 0:
            return None, "Max loss per day must be a number of 0 or more (0 = off)."
        candle_max = num(ad_candle_max.value)
        if candle_max is None or candle_max < 0:
            return None, "The safety SL-M points must be a number of 0 or more (0 = none)."
        trail = bool(ad_trail.value)
        t_trig, t_point, t_gap = num(ad_trail_trigger.value), num(ad_trail_point.value), num(ad_trail_gap.value)
        if trail:
            if None in (t_trig, t_point, t_gap) or t_trig <= 0 or t_point <= 0 or t_gap <= 0:
                return None, "Trail Trigger, Point and Gap must be numbers above 0."
            if t_gap > t_trig:
                return None, "Gap must not be larger than Trigger (Gap = Trigger moves the SL to cost at the trigger)."
        return {"tgt": tgt, "sl": sl, "qty": int(qty), "tgt_type": ad_tgt_type.value, "sl_type": ad_sl_type.value,
                "trail": trail, **defaults, "candle_max_sl": candle_max,
                "candle_safety": bool(ad_candle_safe.value),
                "warn_above_bep": warn_bep,
                "pair_open_max": pair_open,
                "star_window": int(star_win),
                "expire_min": int(expire),
                "max_loss_day": max_loss,
                "trail_trigger": t_trig if t_trig is not None else ad_cfg.get("trail_trigger", 20),
                "trail_point": t_point if t_point is not None else ad_cfg.get("trail_point", 1),
                "trail_gap": t_gap if t_gap is not None else ad_cfg.get("trail_gap", 20)}, ""

    def save():
        nums, err = numbers()
        if nums is None:
            ad_status.set_text("❌ " + err)
            return
        saved = engine.save_order_defaults(name, nums)
        trail_txt = (f"trail ON (trigger {nums['trail_trigger']}, point {nums['trail_point']}, gap {nums['trail_gap']})"
                     if nums["trail"] else "trail OFF")
        ad_status.set_text(f"✅ {saved} Target {nums['tgt']} ({nums['tgt_type']}; rows: pair {nums['tgt_pair']:g}, \u2b50 {nums['tgt_star']:g}, manual {nums['tgt_manual']:g}), "
                           f"SL {nums['sl']} ({nums['sl_type']}), qty {nums['qty']}; {trail_txt}; "
                           f"CANDLE-SL cards: exchange SL at the candle level; "
                           + ("" if not config.INDEXES[name]["enabled"] else
                              f"max loss per day ₹{nums['max_loss_day']:,.0f}." if nums['max_loss_day']
                              else "max loss per day OFF."))


# ====================================================================== Logs
def logs_page():
    with ui.row().classes("w-full items-center justify-between"):
        ui.label("Logs").classes("text-2xl font-bold page-title")
        ui.button("Download", icon="download", on_click=lambda: ui.download(
            "\n".join(engine.log_lines).encode("utf-8"), f"bep_log_{datetime.now().strftime('%Y-%m-%d')}.txt")) \
            .props("dense outline")
    box = ui.log(max_lines=1000).classes("w-full mono text-sm").style("height: calc(100vh - 170px)")
    shown = {"n": engine.log_total - len(engine.log_lines)}   # count of lines logged before the kept ones

    def push():
        lines, total = engine.log_lines, engine.log_total
        new = min(total - shown["n"], len(lines))         # the list is capped at 1,000: follow the running count
        if new > 0:
            for line in lines[-new:]:
                box.push(line)
        shown["n"] = total
    when_changed(["log"], push)


# ====================================================================== background engine (once for the whole app)
app.on_startup(engine.auto_connect)
engine.scan_timer = app.timer(config.SCAN_INTERVAL_SECONDS, engine.scan)
app.timer(config.OPTION_LTP_SECONDS, engine.option_tick)
app.timer(config.FEED_CHECK_SECONDS, engine.feed_tick)          # live feed: connect + early rounds (market_feed.py)
app.timer(1.0, engine.common_near_tick)                  # Near common price at each 5-min close (decision 73)


def _ticker_tick():                                             # header ticker quotes (ticker.py), own task
    if engine.ticker_due():
        engine._ticker_busy = True
        background_tasks.create(engine.refresh_ticker())


app.timer(1.0, _ticker_tick)

def _logo_data_url():
    """The browser-tab icon: static/logo.png as a data URL (a file path gave a 404 for /favicon.ico here)."""
    import base64
    try:
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "static", "logo.png"), "rb") as f:
            return "data:image/png;base64," + base64.b64encode(f.read()).decode()
    except OSError:
        return None


ui.run(title=config.APP_NAME, favicon=_logo_data_url(),
       host=config.APP_HOST, port=config.APP_PORT, reload=False, dark=True,
       storage_secret=auth.storage_secret(),
       session_middleware_kwargs={"max_age": auth.REMEMBER_DAYS * 86400, "same_site": "lax"})
