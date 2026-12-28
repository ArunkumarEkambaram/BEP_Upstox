"""
common_float.py - the floating "Near common price" panel (user, 9 Dec 2026, decision 73), built like the Near BEP
mini panel (near_float.py: same look, drag, red / yellow / green buttons, kept per browser, above every page).

Content (decision 93): the ATM strike's CE / PE rows (Engine.cnear["atm"]) with the LTP and, as Common, the common
price of ATM-5 (CE row) / ATM+5 (PE row) (Engine.cnear["ends"]), and the MATCH / No match line. The check
itself (every CE / PE leg of ATM +/- 5 whose close is within +/- COMMON_NEAR_PTS of its strike's common price, frozen
value when there is one) still runs at each 5-minute close (Engine.common_near_tick) for the Log and toast. It opens by itself when a check finds a leg only with the Common price page's Near alerts ON (decision 76); the header icon opens / closes it. Display only (no row click).
"""
from html import escape

from nicegui import app, ui

import config

KEY = "common_float"                    # app.storage.user: {"open", "min", "big", "x", "y"}

CSS = """<style>
.bep-float.cn td.n { text-align: right; }
.bep-float.cn td { padding: 4px 6px; }
.bep-float.cn tr.hd td { font-size: 10px; opacity: .55; padding-top: 3px; padding-bottom: 1px; }
.bep-float.cn .mt { padding: 0 9px 3px; font-size: 11px; }
</style>"""


def ends_html(e, atm=None) -> str:
    """The ATM strike's CE and PE rows: the LTP and a Common price that is not the ATM strike's own: the CE row shows
    the common price of ATM-5, the PE row that of ATM+5 (user, 28 Dec). Below: whether the ATM-5 / ATM+5 common
    prices match in whole numbers (friend's check, decision 93). Display only."""
    if not e or not atm:
        return ""
    k = int(atm["strike"])

    def tr(opt, ltp, common, end):
        v = f"{ltp:.2f}" if isinstance(ltp, (int, float)) else "-"
        return (f'<tr title="Common price of {end}"><td>{k}{opt}</td><td class="n">{v}</td>'
                f'<td class="n">{common:.2f}</td></tr>')
    head = '<tr class="hd"><td>ATM</td><td class="n">LTP</td><td class="n">Common</td></tr>'
    ok = e["match"]
    return ("<table>" + head + tr("CE", atm.get("ce"), e["lo_price"], f'ATM-5 ({e["lo"]})')
            + tr("PE", atm.get("pe"), e["hi_price"], f'ATM+5 ({e["hi"]})') + "</table>"
            '<div class="mt" title="A match means the whole-number parts of the ATM-5 and ATM+5 common prices are '
            'the same. Display only.">'
            f'<b style="color:{"#4caf50" if ok else "inherit"}">{"MATCH" if ok else "No match"}</b> '
            f'({int(e["lo_price"])} vs {int(e["hi_price"])})</div>')


def table_html(st: dict) -> str:
    st = st or {}
    if not st.get("slot"):
        return ('<div class="bep-float-foot" style="padding:8px 9px">Checks at each 5-min close from 09:20 '
                '(needs the Upstox connection): common price of the ATM strike.</div>')
    if st.get("err"):
        return f'<div class="bep-float-foot" style="padding:8px 9px">Not checked: {escape(st["err"])}</div>'
    return ends_html(st.get("ends"), st.get("atm")) or ('<div class="bep-float-foot" style="padding:8px 9px">No common price for '
                                         f'the ATM strike at {st["slot"]:%H:%M}.</div>')


def _state() -> dict:
    try:
        return app.storage.user.setdefault(KEY, {"open": False, "min": False, "big": False, "x": None, "y": None})
    except Exception:                                   # no browser storage (tests)
        return {"open": False, "min": False, "big": False, "x": None, "y": None}


def _save(s: dict):
    try:
        app.storage.user[KEY] = dict(s)
    except Exception:
        pass


def build(engine):
    """Creates the panel once per browser tab (call in the page root). Returns toggle() for the header icon."""
    s = _state()
    pos = (f"left:{s['x']}px;top:{s['y']}px" if s.get("x") is not None
           else "left:calc(100vw - 290px);top:300px")
    panel = ui.element("div").classes("bep-float cn").style(pos).props('data-fid="common"')
    with panel:
        with ui.element("div").classes("bep-float-bar"):
            ui.html('<button class="bep-mac close" title="Close">×</button>', sanitize=False) \
                .on("click", lambda: set_open(False))
            ui.html('<button class="bep-mac min" title="Minimise">−</button>', sanitize=False) \
                .on("click", lambda: set_min(not s.get("min")))
            ui.html('<button class="bep-mac zoom" title="Larger / smaller text">+</button>', sanitize=False) \
                .on("click", lambda: set_big(not s.get("big")))
            title = ui.label("Near common price").classes("bep-float-title")
        body = ui.element("div")
        with body:
            table = ui.html("", sanitize=False)
            foot = ui.label("").classes("bep-float-foot")

    def apply():
        panel.set_visibility(bool(s.get("open")))
        body.set_visibility(not s.get("min"))
        if s.get("big"):
            panel.classes(add="big")
        else:
            panel.classes(remove="big")

    def set_open(v):
        s["open"] = bool(v)
        _save(s)
        apply()
        if v:
            render(force=True)
            ui.run_javascript("setTimeout(() => window.bepFloatClamp && window.bepFloatClamp(), 50)")

    def set_min(v):
        s["min"] = bool(v)
        _save(s)
        apply()

    def set_big(v):
        s["big"] = bool(v)
        _save(s)
        apply()

    def on_pos(e):
        a = e.args if isinstance(e.args, dict) else {}
        if a.get("id") != "common":
            return
        if "x" in a and "y" in a:
            s["x"], s["y"] = int(a["x"]), int(a["y"])
            _save(s)
            panel.style(f"left:{s['x']}px;top:{s['y']}px")
    ui.on("bep_float_pos", on_pos)

    seen = {"ver": engine.versions.get("cnear"), "slot": engine.cnear.get("slot")}

    def render(force=False):
        st = engine.cnear
        ver = engine.versions.get("cnear")
        new_slot = st.get("slot") != seen["slot"]
        if ver == seen["ver"] and not force:
            return
        seen["ver"], seen["slot"] = ver, st.get("slot")
        if (new_slot and st.get("legs") and getattr(config, "COMMON_NEAR_ALERTS", False)   # decision 76: only with
                and (not s.get("open") or s.get("min"))):              # Alerts ON, a found leg opens the panel
            s["open"], s["min"] = True, False
            _save(s)
            apply()
            ui.run_javascript("setTimeout(() => window.bepFloatClamp && window.bepFloatClamp(), 50)")
        table.set_content(table_html(st))
        title.set_text(f"Near common · {st['slot']:%H:%M}" if st.get("slot") else "Near common price")
        foot.set_text(((f"frozen {st['frozen'][:5]}" if st.get("frozen") else "live common")
                       + (f" · expiry {st['expiry']}" if st.get("expiry") else "")) if st.get("slot") else "")
    apply()
    render(force=True)
    ui.timer(2.0, render)
    return lambda: set_open(not s.get("open"))
