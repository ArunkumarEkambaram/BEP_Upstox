"""
level_pages.py - Black-Scholes › Levels: "Level → CE / PE" (user, 11 Dec 2026, decision 81). Type NIFTY levels (saved);
for each one, the CE and PE of the strikes near it priced as if NIFTY were at the level (levels.py: rate 0, India VIX
or a typed IV, calendar days), the SL of each leg (entry − SL points) and the live LTPs. A click on a CE / PE price
adds a Manual Entry card (entry = that price, CANDLE 5m SL); nothing is sent. Data: the Black-Scholes snapshot (one
option-chain call + one LTP call every 5 min on the clock while the page is open, from 09:08, plus Refresh now).
"""
from nicegui import ui

import bs_pages
import config
import levels as lv
import page_memory
from engine import engine

PATH = "/black-scholes/levels"
MANUAL_PATH = "/order-management/manual-entry"
VOL_SOURCES = {"vix": "India VIX", "manual": "Manual IV"}

COLUMNS = [
    {"name": "strike", "label": "Strike", "field": "strike", "align": "left"},
    {"name": "ce", "label": "CE at level", "field": "ce", "align": "right"},
    {"name": "ce_ltp", "label": "CE LTP", "field": "ce_ltp", "align": "right"},
    {"name": "pe", "label": "PE at level", "field": "pe", "align": "right"},
    {"name": "pe_ltp", "label": "PE LTP", "field": "pe_ltp", "align": "right"},
    {"name": "check", "label": "Strike + CE − PE", "field": "check", "align": "right"},
]

BODY_SLOT = r"""
<q-tr :props="props" :class="props.row.mid ? 'lv-mid' : ''">
  <q-td key="strike" :props="props"><span class="text-weight-bold">{{ props.row.strike }}</span>
    <span v-if="props.row.mid" class="q-ml-xs text-caption text-blue-5">nearest</span></q-td>
  <q-td key="ce" :props="props">
    <q-btn v-if="props.row.ce" dense flat no-caps class="text-weight-bold text-body1 text-green-5" :label="props.row.ce"
           @click="$parent.$emit('pick', {strike: props.row.strike, opt: 'CE', price: props.row.ce_num})">
      <q-tooltip>Add a Manual Entry card {{ props.row.strike }}CE, entry {{ props.row.ce }}, SL 5-min close below
        {{ props.row.ce_sl }}. Nothing is sent: arm or ⚡ on the card.</q-tooltip></q-btn>
    <div class="text-caption opacity-60">SL {{ props.row.ce_sl }}</div></q-td>
  <q-td key="ce_ltp" :props="props" :class="props.row.ce_cls">{{ props.row.ce_ltp }}</q-td>
  <q-td key="pe" :props="props">
    <q-btn v-if="props.row.pe" dense flat no-caps class="text-weight-bold text-body1 text-red-5" :label="props.row.pe"
           @click="$parent.$emit('pick', {strike: props.row.strike, opt: 'PE', price: props.row.pe_num})">
      <q-tooltip>Add a Manual Entry card {{ props.row.strike }}PE, entry {{ props.row.pe }}, SL 5-min close below
        {{ props.row.pe_sl }}. Nothing is sent: arm or ⚡ on the card.</q-tooltip></q-btn>
    <div class="text-caption opacity-60">SL {{ props.row.pe_sl }}</div></q-td>
  <q-td key="pe_ltp" :props="props" :class="props.row.pe_cls">{{ props.row.pe_ltp }}</q-td>
  <q-td key="check" :props="props" class="opacity-60">{{ props.row.check }}</q-td>
</q-tr>
"""

HOW_TO = [
    ("The rule",
     "Pick a NIFTY level that matters on the chart (yesterday's low or high, a swing high, a breakdown zone). Price "
     "the CE and the PE of a strike near it as if NIFTY were exactly at that level, with rate 0, India VIX and "
     "calendar days to expiry. Those two prices are the call: the CE price is where a CE buy starts (NIFTY back "
     "above the level), the PE price is the opponent; for a PE buy it is the other way round. Strike + CE − PE = "
     "the level, so both legs say the same thing: NIFTY at the level."),
    ("Example (friend's call, 11 Dec 09:40)",
     "Level 25,700 (10 Dec low), VIX 14.56 %, 4 days to the 15 Dec expiry: 25650 CE = 187, 25650 PE = 137. "
     "Call: \"650 ce buy @187, SL 185, opponent should not close above 137\". If the PE closes above 137, NIFTY has "
     "closed below 25,700 and the CE idea is wrong."),
    ("SL",
     "A 5-minute candle close below the entry − SL points (2 by default: 187 → 185). A touch inside the candle "
     "does not exit. The card gets a CANDLE 5m SL at that level; the exchange holds only the far safety SL-M "
     "(Setup, decision 52)."),
    ("How to use",
     "1. Before 09:15 or any time: type your levels in 'Add levels' (one or more, like 25938.7 / 25780 / 25700) "
     "and press Add. They are saved and stay for the next days; ✕ deletes one.\n"
     "2. Each level shows the strikes from the level − 100 to + 100. 'nearest' is the strike nearest the level.\n"
     "3. Compare the live LTP with the price at the level: green LTP = at or above it, red = below.\n"
     "4. Click a CE or PE price: a Manual Entry card is added with that entry price and the SL. Nothing is sent. "
     "Check lots / target on the card, then arm it (the order goes when the LTP reaches the price) or ⚡.\n"
     "5. Prices update every 5 minutes on the clock (VIX and time to expiry change); Refresh now reads them at "
     "once."),
    ("Settings on this page",
     "Volatility: India VIX (default, live) or Manual IV (type a %, e.g. 14.56). Rate 0: ON (default) is the "
     "friend's way; OFF uses the Black-Scholes rate (Strike calculator). SL points: the gap below the entry for "
     "the SL. All saved except Manual IV (kept until a restart)."),
]


def view_rows(rows):
    """Table rows (display strings) from levels.rows."""
    out = []
    for r in rows:
        def ltp_cls(ltp, at):
            if ltp is None or at is None:
                return ""
            return "text-green-5" if ltp >= at else "text-red-5"
        out.append({
            "id": r["strike"], "strike": r["strike"], "mid": r["mid"],
            "ce": f"{r['ce']:.2f}" if r["ce"] else "", "ce_num": r["ce"],
            "pe": f"{r['pe']:.2f}" if r["pe"] else "", "pe_num": r["pe"],
            "ce_sl": f"{r['ce_sl']:.2f}" if r["ce_sl"] else "--", "pe_sl": f"{r['pe_sl']:.2f}" if r["pe_sl"] else "--",
            "ce_ltp": bs_pages.f2(r["ce_ltp"]), "pe_ltp": bs_pages.f2(r["pe_ltp"]),
            "ce_cls": ltp_cls(r["ce_ltp"], r["ce"]), "pe_cls": ltp_cls(r["pe_ltp"], r["pe"]),
            "check": f"{r['check']:,.2f}" if r["check"] is not None else "--"})
    return out


def levels_page():
    st = bs_pages.Inputs("bs_levels")
    st.with_hv = False
    mem = page_memory.store("bs_levels_vol")              # {"source", "manual"} until a restart
    mem.setdefault("source", "vix")
    seen = {"ver": engine.versions.get("levels", 0)}
    with ui.row().classes("w-full items-center justify-between"):
        ui.label("Black-Scholes — Levels (Level → CE / PE)").classes("text-2xl font-bold page-title")
        ui.label("No orders from this page: a click only adds a Manual Entry card").classes("text-xs opacity-60")
    ui.add_css(".lv-mid td { background: rgba(66, 165, 245, 0.10); }")
    body = None

    def redraw():
        seen["ver"] = engine.versions.get("levels", 0)
        st.keep()
        status.set_text(st.msg)
        if body is not None:
            bs_pages.safe_draw(draw, body)

    with ui.row().classes("w-full items-end gap-3"):
        exp_sel = ui.select(st.expiries or ([st.expiry] if st.expiry else []), value=st.expiry, label="Expiry",
                            new_value_mode="add-unique").classes("w-40")

        async def on_expiry(e):
            st.expiry = e.value
            await st.refresh()
            redraw()
        exp_sel.on_value_change(on_expiry)
        refresh_btn = ui.button("Refresh now", icon="refresh").props("dense flat no-caps size=sm") \
            .tooltip(f"Read the Upstox prices now (the page also updates by itself every "
                     f"{config.BS_COMMON_REFRESH_SECONDS // 60} min on the clock).")
        next_lbl = ui.label("").classes("text-xs opacity-70")

        def set_source(e):
            mem["source"] = e.value
            manual_box.set_enabled(e.value == "manual")
            redraw()
        ui.select(VOL_SOURCES, value=mem["source"], label="Volatility", on_change=set_source).classes("w-36") \
            .tooltip("India VIX (default) = the friend's way, live. Manual IV = the % in the box (kept until a "
                     "restart).")

        def set_manual(e):
            mem["manual"] = e.value
            redraw()
        manual_box = ui.number("Manual IV %", value=mem.get("manual"), min=0.5, max=200, step=0.1, format="%.2f",
                               on_change=set_manual).classes("w-28")
        manual_box.set_enabled(mem["source"] == "manual")

        def set_rate(e):
            engine.set_level_opts(rate_zero=e.value)
            redraw()
        ui.switch("Rate 0", value=config.LEVEL_RATE_ZERO, on_change=set_rate).props("dense") \
            .tooltip("ON (default): rate 0, as in the friend's calls (strike + CE − PE = the level exactly). OFF: the "
                     "Black-Scholes risk-free rate (Strike calculator). Saved.")

        def set_sl(e):
            if e.value is None:
                return
            msg = engine.set_level_opts(sl_pts=e.value)
            if not msg.startswith("Settings saved"):
                ui.notify(msg, type="warning")
            redraw()
        ui.number("SL points", value=config.LEVEL_SL_PTS, min=0, max=100, step=0.5, format="%g",
                  on_change=set_sl).classes("w-24") \
            .tooltip("SL = a 5-minute close below the entry − these points (2: 187 → 185). Saved.")
    status = ui.label("").classes("text-xs opacity-70")

    with ui.row().classes("w-full items-end gap-3"):
        new_box = ui.input("Add levels", placeholder="25938.7 / 25780 / 25700").classes("w-72") \
            .tooltip("One or more NIFTY levels, split by spaces or '/'. Saved; they stay for the next days.")

        def add():
            new, bad = lv.parse_levels(new_box.value)
            if bad:
                ui.notify(f"Not a NIFTY level: {' '.join(bad)}", type="warning")
            if not new:
                return
            engine.set_levels(lv.add_levels(config.LEVELS, new))
            new_box.set_value("")
            redraw()
        new_box.on("keydown.enter", add)
        ui.button("Add", icon="add", on_click=add).props("dense no-caps")

        def clear_all():
            engine.set_levels([])
            redraw()
        ui.button("Delete all", icon="delete_sweep", on_click=clear_all).props("dense flat no-caps size=sm")

    with ui.expansion("How to use · the rule", icon="help_outline").classes("w-full"):
        for head, text in HOW_TO:
            ui.label(head).classes("text-sm font-bold")
            ui.label(text).classes("text-sm opacity-80 whitespace-pre-line")

    body = ui.column().classes("w-full gap-4")

    def delete(level):
        engine.set_levels([x for x in config.LEVELS if abs(x - level) > 0.001])
        redraw()

    async def on_pick(e):
        a = e.args if isinstance(e.args, dict) else {}
        names = engine.active()
        if not names or not a.get("strike") or not a.get("price"):
            return
        r, added = engine.add_level_card(names[0], int(a["strike"]), a["opt"], float(a["price"]))
        what = f"{a['strike']}{a['opt']} at {float(a['price']):.2f}"
        ui.notify(f"Manual Entry card {what} added (not placed: arm or ⚡ on the card)" if added else
                  f"{what} is already on Manual Entry (not placed yet)", type="positive" if added else "info")
        ui.navigate.to(MANUAL_PATH)

    def sigma():
        if mem["source"] == "manual":
            return (mem.get("manual") or 0) / 100.0 or None, "manual"
        v = st.vix()
        return (v, "VIX") if v else ((mem.get("manual") or 0) / 100.0 or None, "manual (VIX missing)")

    def draw(box):
        box.clear()
        with box:
            S, T = st.spot(), st.T_cal()
            r = 0.0 if config.LEVEL_RATE_ZERO else st.r()
            sig, src = sigma()
            with ui.row().classes("w-full gap-3"):
                bs_pages.stat("NIFTY spot", bs_pages.f2(S), "live")
                bs_pages.stat("Time to expiry", bs_pages.left_text(T) if T else "--",
                              f"calendar days · expiry {st.expiry or '--'}")
                bs_pages.stat("Volatility", f"{sig * 100:.2f}%" if sig else "--", src)
                bs_pages.stat("Rate", f"{r * 100:.2f}%", "rate 0 (friend's way)" if not r else "Black-Scholes rate")
            if not config.LEVELS:
                ui.label("No levels yet: type one or more in 'Add levels' above.").classes("opacity-70")
                return
            if not T or not sig:
                ui.label("Waiting for an expiry and India VIX (connect on Setup), or choose Manual IV and type a %.") \
                    .classes("opacity-70")
                return
            chain = (st.snap or {}).get("rows")
            for level in config.LEVELS:
                side, d = lv.side_text(level, S)
                with ui.card().classes("w-full"):
                    with ui.row().classes("w-full items-center justify-between"):
                        bs_pages.title(f"Level {level:,.2f}", "horizontal_rule")
                        with ui.row().classes("items-center gap-2"):
                            if side:
                                ui.label(f"NIFTY {side} the level ({d:+,.2f})").classes(
                                    "text-sm " + ("text-green-5" if d > 0.5 else "text-red-5" if d < -0.5 else
                                                  "text-amber-6"))
                            ui.button(icon="close", on_click=lambda level=level: delete(level)) \
                                .props("dense flat round size=sm").tooltip("Delete this level")
                    t = ui.table(columns=COLUMNS, rows=view_rows(lv.rows(
                        level, T, r, sig, config.STRIKE_INTERVAL, config.LEVEL_EACH_SIDE, chain,
                        config.LEVEL_SL_PTS)), row_key="id").props("dense flat").classes("w-full")
                    t.add_slot("body", BODY_SLOT)
                    t.on("pick", on_pick)

    def watch_levels():                      # changed in another browser
        v = engine.versions.get("levels", 0)
        if v != seen["ver"]:
            seen["ver"] = v
            redraw()
    ui.timer(2.0, watch_levels)

    refresh_now = bs_pages.start(st, exp_sel, status, redraw, live_from=config.BS_COMMON_FROM,
                                 every=config.BS_COMMON_REFRESH_SECONDS, next_lbl=next_lbl)
    refresh_btn.on_click(refresh_now)
