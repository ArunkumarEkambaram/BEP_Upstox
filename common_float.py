"""
common_float.py - the floating "Near common price" panel (user, 9 Dec 2026, decision 73), built like the Near BEP
mini panel (near_float.py: same look, drag, red / yellow / green buttons, kept per browser, above every page).

Content (decision 93): the ATM-5 and ATM+5 common prices from Engine.cnear["ends"] and MATCH / No match. The check
itself (every CE / PE leg of ATM +/- 5 whose close is within +/- COMMON_NEAR_PTS of its strike's common price, frozen
value when there is one) still runs at each 5-minute close (Engine.common_near_tick) for the Log and toast. It opens by itself when a check finds a leg only with the Common price page's Near alerts ON (decision 76); the header icon opens / closes it. A row click adds a Pair card
CE / PE of that strike at the common price (like '+ Pair' on the Common price page; nothing is sent).
"""
from html import escape

from nicegui import app, ui

import common_price as cp
import config

PAIR_PATH = "/order-management/pair-star"
KEY = "common_float"                    # app.storage.user: {"open", "min", "big", "x", "y"}

CSS = """<style>
.bep-float.cn { width: 270px; } .bep-float.cn.big { width: 340px; }
.bep-float.cn td.n { text-align: right; }
.bep-float.cn tr.hd td { font-size: 10px; opacity: .55; padding-top: 3px; padding-bottom: 1px; }
@media (max-width: 600px) { .bep-float.cn { width: 240px; } .bep-float.cn.big { width: 290px; } }
</style>"""


def ends_html(e) -> str:
    """The ATM-5 and ATM+5 rows (strike, common price; a click adds a Pair card at that price) and whether their
    whole numbers match (friend's check, decision 93)."""
    if not e:
        return ""
    ok = e["match"]

    def tr(label, k, v):
        price = f"{cp.tick(v):.2f}"
        return (f'<tr class="pick near" title="Add a Pair card {k}CE / {k}PE at {price} (not placed: ⚡ on the card)."'
                f' onclick="emitEvent(\'cnear_pick\', {{strike: {k}, price: {price}}})">'
                f'<td>{label}</td><td>{k}</td><td class="n">{v:.2f}</td></tr>')
    head = '<tr class="hd"><td></td><td>Strike</td><td class="n">Common</td></tr>'
    return ("<table>" + head + tr("ATM-5", e["lo"], e["lo_price"]) + tr("ATM+5", e["hi"], e["hi_price"]) + "</table>"
            '<div class="bep-float-foot" style="padding:6px 9px" title="Common price of the two end strikes: a match '
            'means the whole-number parts are the same. Display only.">'
            f'<b style="color:{"#4caf50" if ok else "inherit"}">{"MATCH" if ok else "No match"}</b> '
            f'({int(e["lo_price"])} vs {int(e["hi_price"])})</div>')


def table_html(st: dict) -> str:
    st = st or {}
    if not st.get("slot"):
        return ('<div class="bep-float-foot" style="padding:8px 9px">Checks at each 5-min close from 09:20 '
                '(needs the Upstox connection): common prices of ATM-5 and ATM+5.</div>')
    if st.get("err"):
        return f'<div class="bep-float-foot" style="padding:8px 9px">Not checked: {escape(st["err"])}</div>'
    return ends_html(st.get("ends")) or ('<div class="bep-float-foot" style="padding:8px 9px">No common price for '
                                         f'ATM-5 / ATM+5 at {st["slot"]:%H:%M}.</div>')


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

    def on_pick(e):                              # a leg clicked: a Pair card at the common price
        a = e.args if isinstance(e.args, dict) else {}
        names = engine.active()
        if not names or a.get("strike") is None or not a.get("price"):
            return
        k, price = int(a["strike"]), float(a["price"])
        _r, added = engine.add_common_pair(names[0], k, price)
        ui.notify(f"Pair card {k}CE / {k}PE at {price:.2f} added (not placed: ⚡ on the card)" if added else
                  f"{k}CE / {k}PE at {price:.2f} is already on Pair & ⭐ (not placed yet)",
                  type="positive" if added else "info")
        ui.navigate.to(PAIR_PATH)
    ui.on("cnear_pick", on_pick)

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
        pts = f"{st.get('pts', config.COMMON_NEAR_PTS):g}"
        foot.set_text((f"±{pts} pts · " + (f"frozen {st['frozen'][:5]}" if st.get("frozen") else "live common")
                       + (f" · expiry {st['expiry']}" if st.get("expiry") else "")) if st.get("slot") else "")
    apply()
    render(force=True)
    ui.timer(2.0, render)
    return lambda: set_open(not s.get("open"))
