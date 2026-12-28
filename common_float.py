"""
common_float.py - the floating "Near common price" panel (user, 9 Dec 2026, decision 73), built like the Near BEP
mini panel (near_float.py: same look, drag, red / yellow / green buttons, kept per browser, above every page).

Content: Engine.cnear, filled at each 5-minute close by Engine.common_near_tick: every CE / PE leg of ATM +/- 5
whose close is within +/- COMMON_NEAR_PTS of its strike's common price (frozen value when there is one), closest
first. It opens by itself when a check finds a leg only with the Common price page's Near alerts ON (decision 76); the header icon opens / closes it. A row click adds a Pair card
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
.bep-float.cn td.n { text-align: right; opacity: .75; }
.bep-float.cn tr.hd td { font-size: 10px; opacity: .55; padding-top: 3px; padding-bottom: 1px; }
@media (max-width: 600px) { .bep-float.cn { width: 240px; } .bep-float.cn.big { width: 290px; } }
</style>"""


def mini_rows(st: dict) -> list:
    """Engine.cnear -> [{"opt", "close", "common", "diff", "up", "strike", "price"}] (display strings)."""
    out = []
    for x in (st or {}).get("legs") or []:
        out.append({"opt": f"{x['strike']}{x['opt']}", "close": f"{x['close']:.2f}", "common": f"{x['common']:.2f}",
                    "diff": f"{x['diff']:+.2f}", "up": x["diff"] >= 0, "strike": int(x["strike"]),
                    "price": f"{cp.tick(x['common']):.2f}", "src": x.get("src", "")})
    return out


def ends_html(e) -> str:
    """ATM-5 / ATM+5 common prices and whether their whole numbers match (friend's check, display only)."""
    if not e:
        return ""
    ok = e["match"]
    return ('<div class="bep-float-foot" style="padding:6px 9px" title="Common price of the two end strikes (ATM-5 and '
            'ATM+5): a match means the whole-number parts are the same. Display only.">'
            f'ATM-5 {e["lo"]}: {e["lo_price"]:.2f} · ATM+5 {e["hi"]}: {e["hi_price"]:.2f}<br>'
            f'<b style="color:{"#4caf50" if ok else "inherit"}">{"MATCH" if ok else "No match"}</b> '
            f'({int(e["lo_price"])} vs {int(e["hi_price"])})</div>')


def table_html(st: dict) -> str:
    st = st or {}
    pts = f"{st.get('pts', config.COMMON_NEAR_PTS):g}"
    if not st.get("slot"):
        return ('<div class="bep-float-foot" style="padding:8px 9px">Checks at each 5-min close from 09:20 '
                f'(needs the Upstox connection): legs within ±{pts} of their common price.</div>')
    if st.get("err"):
        return f'<div class="bep-float-foot" style="padding:8px 9px">Not checked: {escape(st["err"])}</div>'
    rows = mini_rows(st)
    ends = ends_html(st.get("ends"))
    if not rows:
        return (f'<div class="bep-float-foot" style="padding:8px 9px">Nothing within ±{pts} at '
                f'{st["slot"]:%H:%M}.</div>' + ends)

    def tr(r):
        cls = "up" if r["up"] else "dn"
        return (f'<tr class="pick near" title="Add a Pair card {r["strike"]}CE / {r["strike"]}PE at {r["price"]} '
                f'(not placed: ⚡ on the card). Close from the {"live feed" if r["src"] == "close" else "chain LTP"}."'
                f' onclick="emitEvent(\'cnear_pick\', {{strike: {r["strike"]}, price: {r["price"]}}})">'
                f'<td>{r["opt"]}</td><td class="n">{r["close"]}</td><td class="n">{r["common"]}</td>'
                f'<td class="d {cls}">{r["diff"]}</td></tr>')
    head = '<tr class="hd"><td>Option</td><td class="n">Close</td><td class="n">Common</td><td class="d">Diff</td></tr>'
    return "<table>" + head + "".join(tr(r) for r in rows) + "</table>" + ends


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
