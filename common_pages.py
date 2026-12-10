"""
common_pages.py - Black-Scholes › Common price (user, 9 Dec 2026). For ATM +/- 5 strikes: the price at which each
strike's CE and PE trade equal (common_price.py), known before NIFTY gets there, the NIFTY level needed and how far
it is. A Freeze button keeps the table to compare with later prices; '+ Pair' adds a Pair & ⭐ card (nothing is
sent). Data: the Black-Scholes pages' snapshot (one option-chain call + one LTP call every BS_REFRESH_SECONDS while
the page is open, from BS_COMMON_FROM (09:08) on trading days; before 09:15 every strike uses India VIX:
decision 68); Model / Time / rate are the Black-Scholes settings.
"""
from nicegui import ui

import bs_pages
import common_price as cp
import config
import market_utils
import page_memory
from engine import engine

PATH = "/black-scholes/common-price"
PAIR_PATH = "/order-management/pair-star"
EACH_SIDE = 5
FREEZE_MEM = "bs_common_freeze"            # page_memory: {"snap": common_price.freeze(...)} until a restart

COLUMNS = [
    {"name": "strike", "label": "Strike", "field": "strike", "align": "left"},
    {"name": "ce", "label": "CE LTP", "field": "ce", "align": "right"},
    {"name": "pe", "label": "PE LTP", "field": "pe", "align": "right"},
    {"name": "avg", "label": "(CE + PE) / 2", "field": "avg", "align": "right"},
    {"name": "common", "label": "Common price", "field": "common", "align": "right"},
    {"name": "needed", "label": "NIFTY for CE = PE", "field": "needed", "align": "right"},
    {"name": "dist", "label": "Distance", "field": "dist", "align": "right"},
    {"name": "frozen", "label": "Frozen", "field": "frozen", "align": "right"},
    {"name": "pair", "label": "", "field": "pair", "align": "center"},
]

BODY_SLOT = r"""
<q-tr :props="props" :class="props.row.atm ? 'cp-atm' : ''">
  <q-td key="strike" :props="props"><span class="text-weight-bold">{{ props.row.strike }}</span>
    <span v-if="props.row.atm" class="q-ml-xs text-caption text-blue-5">ATM</span>
    <span v-if="props.row.meet" class="q-ml-xs text-caption text-amber-6">CE ≈ PE now</span></q-td>
  <q-td key="ce" :props="props">{{ props.row.ce }}</q-td>
  <q-td key="pe" :props="props">{{ props.row.pe }}</q-td>
  <q-td key="avg" :props="props" class="opacity-70">{{ props.row.avg }}</q-td>
  <q-td key="common" :props="props"><span class="text-weight-bold text-body1">{{ props.row.common }}</span>
    <div class="text-caption opacity-60">{{ props.row.iv }}</div></q-td>
  <q-td key="needed" :props="props">{{ props.row.needed }}</q-td>
  <q-td key="dist" :props="props" :class="props.row.dist_cls">{{ props.row.dist }}</q-td>
  <q-td key="frozen" :props="props"><span>{{ props.row.frozen }}</span>
    <div v-if="props.row.frozen_sub" class="text-caption opacity-60">{{ props.row.frozen_sub }}</div></q-td>
  <q-td key="pair" :props="props">
    <q-btn v-if="props.row.pair_price" dense flat no-caps size="sm" icon="add" label="Pair"
           @click="$parent.$emit('pair', props.row)">
      <q-tooltip>Add a Pair &amp; ⭐ card {{ props.row.strike }}CE / {{ props.row.strike }}PE at
        {{ props.row.pair_price }} (buffer 0, 5 min close, strategy, Auto order OFF). Nothing is sent: ⚡ on
        the card.</q-tooltip></q-btn></q-td>
</q-tr>
"""


def _f(v, sign=False):
    return bs_pages.f2(v, sign) if v is not None else "--"


def view_rows(rows, frozen=None):
    """Table rows (display strings) from common_price.table rows; frozen = the snapshot to compare with."""
    out = []
    near = min((r for r in rows if r["common"] is not None), key=lambda r: abs(r["dist"]), default=None)
    for r in rows:
        f = ((frozen or {}).get("rows") or {}).get(r["strike"])
        price = (f or {}).get("common") or r["common"]          # '+ Pair' uses the frozen number when there is one
        out.append({
            "id": r["strike"], "strike": r["strike"], "atm": r["atm"], "meet": near is r,
            "ce": _f(r["ce"]), "pe": _f(r["pe"]), "avg": _f(r["avg"]),
            "common": _f(r["common"]),
            "iv": (f"VIX {r['iv'] * 100:.2f}%" if r["iv_leg"] == cp.VIX else f"IV {r['iv'] * 100:.2f}% ({r['iv_leg']})")
            if r["iv"] else "no IV (LTP missing)",
            "needed": f"{r['needed']:,.2f}",
            "dist": f"{r['dist']:+,.0f} pts", "dist_cls": "text-green-5" if r["dist"] > 0.5 else
            "text-red-5" if r["dist"] < -0.5 else "",
            "frozen": _f(f.get("common")) if f else "",
            "frozen_sub": (f"now {_f(r['common'] - f['common'], True)}" if f and f.get("common") is not None
                           and r["common"] is not None else ""),
            "pair_price": f"{cp.tick(price):.2f}" if price else ""})
    return out


def pre_open_note(vix, open_at):
    """The amber line shown before the open (decision 68)."""
    if vix:
        return (f"Pre-open: NIFTY options have not traded yet, their LTPs are the last session's closes. Every "
                f"strike uses India VIX {vix * 100:.2f}% (also the last close) until {open_at}; each strike's own "
                "IV from then. Treat these as a preview; freeze after the open.")
    return (f"Pre-open: NIFTY options have not traded yet and India VIX is not available, so each strike's IV "
            f"comes from the last session's LTPs (can be far off after a gap). Freeze after {open_at}.")


def common_page():
    st = bs_pages.Inputs("bs_common")
    st.with_hv = False
    mem = page_memory.store(FREEZE_MEM)
    last = {"rows": [], "S": None}
    with ui.row().classes("w-full items-center justify-between"):
        ui.label("Black-Scholes — Common price").classes("text-2xl font-bold page-title")
        ui.label("No orders from this page: '+ Pair' only adds a card").classes("text-xs opacity-60")
    ui.add_css(".cp-atm td { background: rgba(66, 165, 245, 0.10); }")
    body = None

    def redraw():
        st.keep()
        status.set_text(st.msg)
        if body is not None:
            bs_pages.safe_draw(draw, body)

    exp_sel, status = bs_pages.common_controls(st, redraw, with_spot=False, with_vol=False)

    with ui.row().classes("w-full items-center gap-3"):
        def do_freeze():
            if not last["rows"]:
                ui.notify("Nothing to freeze yet: waiting for the Upstox prices.", type="warning")
                return
            mem["snap"] = cp.freeze(last["rows"], bs_pages.now_ist(), st.expiry, last["S"])
            engine.log(f"Common price table frozen at {mem['snap']['time']} (NIFTY {last['S']:,.2f}, expiry "
                       f"{st.expiry}): " + ", ".join(f"{r['strike']} {r['common']:.2f}" for r in last["rows"]
                                                    if r["common"] is not None))
            redraw()

        def clear_freeze():
            mem.pop("snap", None)
            redraw()
        ui.button("Freeze now", icon="ac_unit", on_click=do_freeze).props("dense no-caps") \
            .tooltip("Keep this table (common prices, LTPs, time) to compare with later prices. Kept until the app "
                     "restarts, shared by your browsers; a new Freeze replaces it.")
        freeze_lbl = ui.label("").classes("text-sm")
        refresh_btn = ui.button("Refresh now", icon="refresh").props("dense flat no-caps size=sm") \
            .tooltip(f"Read the Upstox prices now (the page also updates by itself every "
                     f"{config.BS_COMMON_REFRESH_SECONDS // 60} min on the clock).")
        next_lbl = ui.label("").classes("text-xs opacity-70")
        near_box = ui.number("Near ± pts", value=config.COMMON_NEAR_PTS, min=0.05, max=500, step=1,
                             format="%g").props("dense").classes("w-28") \
            .tooltip("Near common price (floating panel, header ⊙): at each 5-min close, a CE / PE leg whose close "
                     "is within ± these points of its strike's common price (the frozen one when frozen) is listed. "
                     "Saved.")

        def save_near(_e=None):
            if near_box.value is not None and float(near_box.value) != config.COMMON_NEAR_PTS:
                ui.notify(engine.set_common_near_pts(near_box.value))
        near_box.on("blur", save_near)
        near_box.on("keydown.enter", save_near)
        alerts_sw = ui.switch("Near alerts", value=config.COMMON_NEAR_ALERTS).props("dense") \
            .tooltip("Near common price alerts (decision 76). OFF (default): no toast / notification at the 5-min "
                     "check and the floating panel does not open by itself; it still updates (header ⊙) and the "
                     "Log has the line. ON: a toast and the panel opens when a leg is near. Saved.")

        def alerts_changed(e):
            if engine.set_alerts("cnear", e.value):
                ui.notify(f"Near common price alerts: {'ON' if e.value else 'OFF'}", type="info")
        alerts_sw.on_value_change(alerts_changed)

        def alerts_sync():                       # changed in another browser
            if alerts_sw.value != config.COMMON_NEAR_ALERTS:
                alerts_sw.set_value(config.COMMON_NEAR_ALERTS)
        ui.timer(2.0, alerts_sync)
        clear_btn = ui.button("Clear freeze", icon="close", on_click=clear_freeze).props("dense flat no-caps size=sm")

    body = ui.column().classes("w-full gap-4")
    with ui.card().classes("w-full"):
        bs_pages.title(f"ATM ± {EACH_SIDE}: the price where each strike's CE and PE meet", "join_inner")
        t = ui.table(columns=COLUMNS, rows=[], row_key="id").props("dense flat").classes("w-full")
        t.add_slot("body", BODY_SLOT)
        ui.label(
            "Common price = what the strike's CE and its PE are both worth when NIFTY's forward reaches the strike "
            "(put-call parity: CE − PE = forward − strike, so they are equal only there). Black-76 with F = K: "
            "K·e^(−rT)·(2N(σ√T/2) − 1) ≈ 0.4 × K × σ × √T. It needs no price at the strike, so it is known in "
            "advance. σ = the strike's own IV from its out-of-the-money leg's LTP (the leg in brackets). If NIFTY "
            "gets there later, time decay lowers it a little (a few points over a day). (CE + PE) / 2 is the simple "
            "estimate: close near the strike, too high far from it. NIFTY for CE = PE = the spot where the forward "
            "is at the strike; Distance = how far NIFTY must move (+ up / − down). CE ≈ PE now = the strike NIFTY "
            "is at. Frozen = the Freeze snapshot ('now' = today's value minus the frozen one). Before "
            f"{config.MARKET_OPEN} (from {config.BS_COMMON_FROM} the page updates by itself every "
            f"{config.BS_COMMON_REFRESH_SECONDS // 60} min on the clock) the option LTPs are "
            "the last session's, so every strike uses India VIX instead of its own IV.") \
            .classes("text-xs opacity-60")

    async def on_pair(e):
        a = e.args if isinstance(e.args, dict) else {}
        names = engine.active()
        if not names or not a.get("strike") or not a.get("pair_price"):
            return
        r, added = engine.add_common_pair(names[0], int(a["strike"]), float(a["pair_price"]))
        k = a["strike"]
        ui.notify(f"Pair card {k}CE / {k}PE at {a['pair_price']} added (not placed: ⚡ on the card)" if added else
                  f"{k}CE / {k}PE at {a['pair_price']} is already on Pair & ⭐ (not placed yet)",
                  type="positive" if added else "info")
        ui.navigate.to(PAIR_PATH)
    t.on("pair", on_pair)

    def draw(box):
        box.clear()
        today = bs_pages.now_ist().strftime("%Y-%m-%d")
        frozen = cp.frozen_for(mem.get("snap"), today, st.expiry)
        if frozen:
            freeze_lbl.set_text(f"Frozen {frozen['time']} · NIFTY {frozen['nifty']:,.2f} · expiry {frozen['expiry']}")
            clear_btn.set_visibility(True)
        else:
            freeze_lbl.set_text("Not frozen" + (" (the frozen table is for another day / expiry)"
                                                if mem.get("snap") else ""))
            clear_btn.set_visibility(bool(mem.get("snap")))
        t.columns[7]["label"] = f"Frozen {frozen['time'][:5]}" if frozen else "Frozen"
        with box:
            S, T, r = st.spot(), st.T(), st.r()
            if not S or not T:
                ui.label("Waiting for NIFTY spot and an expiry (connect on Setup).").classes("opacity-70")
                t.rows = []
                t.update()
                return
            Sm = st.S_model()
            atm = market_utils.nearest_strike(S)
            pre, vix = market_utils.is_pre_open(), st.vix()
            sigma = vix if pre and vix else None
            rows = cp.table((st.snap or {}).get("rows"), S, Sm, T, r, atm, config.STRIKE_INTERVAL, EACH_SIDE,
                            sigma=sigma)
            last.update(rows=rows, S=S)
            if pre:
                ui.label(pre_open_note(vix, config.MARKET_OPEN)).classes("text-sm text-amber-5")
            else:
                bs_pages.stale_box(bs_pages.stale_reasons(st, [atm]))
            near = min((x for x in rows if x["common"] is not None), key=lambda x: abs(x["dist"]), default=None)
            with ui.row().classes("w-full gap-3"):
                bs_pages.stat("NIFTY spot", bs_pages.f2(S), st.fwd_text() or "live")
                bs_pages.stat("Time to expiry", bs_pages.left_text(st.T_cal()),
                              f"{bs_pages.trade_text(st.T_trade())} · expiry {st.expiry}")
                bs_pages.stat("CE ≈ PE now", f"{near['strike']} · {bs_pages.f2(near['common'])}" if near else "--",
                              f"needs NIFTY {near['needed']:,.0f} ({near['dist']:+,.0f})" if near else "")
                bs_pages.stat("Model", bs_pages.MODEL_SHORT[config.BS_MODEL],
                              f"{bs_pages.TIMES[config.BS_TIME].lower()} time · r {config.BS_RISK_FREE_PCT:.2f}% · "
                              + (f"VIX {sigma * 100:.2f}% for all (pre-open)" if sigma else "own IV per strike"))
        t.rows = view_rows(rows, frozen)
        t.update()

    refresh_now = bs_pages.start(st, exp_sel, status, redraw, live_from=config.BS_COMMON_FROM,
                                 every=config.BS_COMMON_REFRESH_SECONDS, next_lbl=next_lbl)
    refresh_btn.on_click(refresh_now)
