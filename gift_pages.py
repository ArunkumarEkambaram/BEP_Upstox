"""
gift_pages.py - the "GIFT → NIFTY" page (user, 1 Dec 2026; read-only, no orders, no Upstox calls of its own).

Type GIFT NIFTY levels (e.g. "25935, 26080") to see the NIFTY level each one means, or NIFTY levels to see the GIFT
level. The gap is chosen by gift_levels.choose_gap (Auto: live in market hours, else the last market-hours gap,
else the fair carry gap); the page shows all three. "Use as Target NIFTY" opens the Strike calculator with that
level in its Target NIFTY box. Prices come from the engine (NIFTY every scan, GIFT every 30 s; Upstox refreshes
GIFT only about every 120 s).
"""
from datetime import datetime

from nicegui import app, ui

import config
import gift_levels as gl
import market_utils
import page_memory
from engine import engine

PATH = "/gift-nifty"
TARGET_KEY = "bs_target_from_gift"           # app.storage.user: read once by the Strike calculator / Option chain


def _f(v, sign=False, digits=2):
    if v is None:
        return "--"
    return f"{v:+,.{digits}f}" if sign else f"{v:,.{digits}f}"


def _stat(label, value, sub=""):
    with ui.card().classes("flex-1 min-w-[170px] gap-0"):
        ui.label(label).classes("stat-label")
        ui.label(value).classes("text-xl font-bold whitespace-nowrap")
        if sub:
            ui.label(sub).classes("text-xs opacity-60")


def use_as_target(level, page="strike"):
    """'Use as Target NIFTY' (Strike calculator) / 'Check BEPs' (Option chain)."""
    try:
        app.storage.user[TARGET_KEY + ("" if page == "strike" else "_" + page)] = round(float(level))
    except Exception:
        pass
    ui.navigate.to("/black-scholes/" + page)


def take_target(page="strike"):
    """The level sent by use_as_target for this page, once (None if there is none)."""
    try:
        return app.storage.user.pop(TARGET_KEY + ("" if page == "strike" else "_" + page), None)
    except Exception:
        return None


def gift_page():
    opts = page_memory.store("gift")                       # remembered until the app restarts
    for k, v in {"mode": "auto", "manual": None, "nifty": None, "gift": None, "g_levels": "", "n_levels": ""}.items():
        opts.setdefault(k, v)

    def clear():
        page_memory.clear("gift")
        ui.navigate.reload()
    with ui.row().classes("w-full items-center justify-between"):
        ui.label("GIFT NIFTY → NIFTY levels").classes("text-2xl font-bold")
        with ui.row().classes("items-center gap-3"):
            ui.button("Clear inputs", icon="restart_alt", on_click=clear).props("dense flat no-caps size=sm") \
                .tooltip("Inputs on this page are remembered until the app restarts (shared by your browsers). "
                         "This resets them.")
            ui.label("Read-only: no orders from this page").classes("text-xs opacity-60")
    with ui.row().classes("w-full items-end gap-3"):
        ui.input("GIFT levels → NIFTY", value=opts["g_levels"], placeholder="e.g. 25935, 26080",
                 on_change=lambda e: (opts.update(g_levels=e.value), redraw())).classes("w-72") \
            .tooltip("One or more GIFT NIFTY levels, separated by commas or spaces.")
        ui.input("NIFTY levels → GIFT", value=opts["n_levels"], placeholder="e.g. 25900, 26050",
                 on_change=lambda e: (opts.update(n_levels=e.value), redraw())).classes("w-72") \
            .tooltip("One or more NIFTY levels (e.g. PDH / PDL) to see where GIFT NIFTY would be.")
        mode_sel = ui.select(gl.GAP_MODES, value=opts["mode"], label="Gap",
                  on_change=lambda e: (opts.update(mode=e.value), redraw())).classes("w-40") \
            .tooltip("Auto: the live gap in market hours, else the last market-hours gap, else the fair carry gap.")
        ui.number("Manual gap (pts)", value=opts["manual"], step=1, format="%.2f",
                  on_change=lambda e: (opts.update(manual=e.value, mode="manual" if e.value is not None
                                                   else opts["mode"]), sync_mode(), redraw())).classes("w-40")
        for k, lbl in (("nifty", "NIFTY now (empty = live)"), ("gift", "GIFT now (empty = live)")):
            page_memory.mark_override(
                ui.number(lbl, value=opts[k], step=0.05, format="%.2f",
                          on_change=lambda e, k=k: (opts.update({k: e.value or None}), page_memory.mark_override(e.sender),
                                                    redraw())).classes("w-48"))

    def sync_mode():
        if mode_sel.value != opts["mode"]:
            mode_sel.value = opts["mode"]
    body = ui.column().classes("w-full gap-4")

    def state():
        now = datetime.now(market_utils.IST).replace(tzinfo=None)
        g = engine.gift
        nifty = opts["nifty"] or engine.ltp.get("NIFTY")
        gift = opts["gift"] or g.ltp
        live_gap = round(float(gift) - float(nifty), 2) if gift and nifty else None
        live_ok = bool(opts["gift"] or not g.stale()) and market_utils.is_market_open(now)
        fair, exp_at, days = gl.fair_gap(nifty, now)
        gap, src = gl.choose_gap(opts["mode"], live_gap, live_ok, config.GIFT_LAST_GAP, fair, opts["manual"])
        return dict(now=now, nifty=nifty, gift=gift, live_gap=live_gap, live_ok=live_ok, fair=fair, exp_at=exp_at,
                    days=days, gap=gap, src=src, last=config.GIFT_LAST_GAP)

    def draw():
        body.clear()
        s = state()
        with body:
            last = s["last"]
            src_text = {"live": "live (GIFT − NIFTY now)", "fair": "fair carry", "manual": "typed by you",
                        "last": "last market-hours gap"}[s["src"]]
            with ui.row().classes("w-full gap-3"):
                _stat("NIFTY now", _f(s["nifty"]), "override" if opts["nifty"] else
                      ("live" if market_utils.is_market_open(s["now"]) else "last close"))
                _stat("GIFT NIFTY now", _f(s["gift"]), "override" if opts["gift"] else
                      ("updates about every 120 s" + (" · not changing (outside GIFT hours?)"
                                                      if engine.gift.stale() else "")))
                _stat("Gap used", _f(s["gap"], True), src_text)
                _stat("Live gap", _f(s["live_gap"], True),
                      "GIFT − NIFTY" + ("" if s["live_ok"] else " · not a real gap now (NIFTY closed / GIFT stale)"))
                _stat("Last market-hours gap", _f((last or {}).get("gap"), True),
                      f"{last['date']} {last['time']} (GIFT {_f(last.get('gift'))}, NIFTY {_f(last.get('nifty'))})"
                      if last else "none saved yet")
                _stat("Fair carry gap", _f(s["fair"], True),
                      f"to {s['exp_at']:%a %d %b} ({s['days']:.1f} d) at {config.BS_RISK_FREE_PCT:g} % · approx.")
            gap = s["gap"]
            if gap is None:
                ui.label("No gap: connect on Setup (NIFTY / GIFT prices), type NIFTY now and GIFT now, or choose "
                         "Manual.").classes("text-orange-6")
                return
            if s["src"] == "live" and not s["live_ok"]:
                ui.label("Live gap outside market hours: NIFTY is the last close, so this 'gap' also holds GIFT's "
                         "move since then. Auto uses the last market-hours gap instead.").classes("text-orange-6 text-sm")
            g_levels = gl.parse_levels(opts["g_levels"])
            n_levels = gl.parse_levels(opts["n_levels"])
            if not g_levels and not n_levels:
                ui.label("Type GIFT levels (or NIFTY levels) above, e.g. 25935, 26080.").classes("opacity-70")
            if g_levels:
                with ui.card().classes("w-full"):
                    ui.label(f"GIFT level → NIFTY (gap {gap:+,.2f})").classes("text-md font-bold")
                    with ui.grid(columns=7).classes("w-full items-center gap-x-4 gap-y-1 mono text-sm"):
                        for h in ("GIFT level", "GIFT move", "NIFTY level", "NIFTY move", "Nearest strike", "", ""):
                            ui.label(h).classes("text-xs opacity-60")
                        for lv in g_levels:
                            n = gl.nifty_at(lv, gap)
                            ui.label(_f(lv))
                            ui.label(_f(lv - s["gift"], True) if s["gift"] else "--")
                            ui.label(_f(n)).classes("font-bold")
                            ui.label(_f(n - s["nifty"], True) if s["nifty"] else "--")
                            ui.label(str(market_utils.nearest_strike(n)))
                            ui.button("Use as Target NIFTY", icon="calculate",
                                      on_click=lambda n=n: use_as_target(n)).props("flat dense no-caps size=sm")
                            ui.button("Check BEPs", icon="my_location",
                                      on_click=lambda n=n: use_as_target(n, "chain")).props("flat dense no-caps size=sm") \
                                .tooltip("Opens the Option chain with this Target NIFTY: which CE / PE would trade "
                                         "near their BEP there.")
            if n_levels:
                with ui.card().classes("w-full"):
                    ui.label(f"NIFTY level → GIFT (gap {gap:+,.2f})").classes("text-md font-bold")
                    with ui.grid(columns=4).classes("w-full items-center gap-x-4 gap-y-1 mono text-sm"):
                        for h in ("NIFTY level", "NIFTY move", "GIFT level", "GIFT move"):
                            ui.label(h).classes("text-xs opacity-60")
                        for lv in n_levels:
                            gv = gl.gift_at(lv, gap)
                            ui.label(_f(lv))
                            ui.label(_f(lv - s["nifty"], True) if s["nifty"] else "--")
                            ui.label(_f(gv)).classes("font-bold")
                            ui.label(_f(gv - s["gift"], True) if s["gift"] else "--")
            ui.label("NIFTY level = GIFT level − gap (the gap held as it is). GIFT NIFTY is a NIFTY future, so it "
                     "trades above NIFTY by about the cost of carry; the gap moves a little during the day and "
                     "shrinks towards the GIFT expiry. Before 09:15 NIFTY shows yesterday's close, so Auto uses the "
                     "last gap seen in market hours (or the fair carry gap). The fair gap's expiry day is an "
                     "approximation; dividends are ignored.").classes("text-xs opacity-60")

    def redraw():
        try:
            draw()
        except Exception as ex:                      # a half-typed number must not break the page
            body.clear()
            with body:
                ui.label(f"Could not compute: {ex}").classes("text-orange-6")

    seen = {"sig": None}

    def tick():                                      # redraw only when a price / the saved gap changed
        s = state()
        sig = (s["nifty"], s["gift"], s["gap"], s["src"], s["live_ok"], str(s["last"]))
        if sig != seen["sig"]:
            seen["sig"] = sig
            redraw()
    redraw()
    ui.timer(2.0, tick)
