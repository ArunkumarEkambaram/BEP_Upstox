"""
sr_float.py - the floating "Support / resistance" panel (user, 31 Dec 2026, decision 108). Same look and behaviour as
the Recent meetings panel (CSS / drag script from near_float.CSS; header popup + fixed card on Manual Entry), but it lists the
option-price levels of sr_levels.py (ATM -N .. ATM +N, CE and PE, 5-minute candles) that still matter: the main level of each option (one support, one
resistance: most touches), newest last touch first, at most config.SR_SHORT_ROWS. Strike / option, Level, S (support) or R (resistance)
with the number of touches, the time of the last touch (no ATM / clock footer: user, 1 Jan 2027), and a "=" mark where the CE and PE agree (CE support = PE resistance at the same price).
Data from Engine.srlevels (no Upstox calls of its own). Display only: no alerts, no auto-open, a row click does nothing.
"""
from nicegui import app, ui

import config
import sr_levels

KEY = "sr_float"                      # app.storage.user: {"open", "min", "big", "x", "y"}
FID = "srlevels"


def mini_rows(rows: list, limit: int) -> list:
    """Engine.srlevels[name]["rows"] -> the small table rows: [{"who", "price", "type", "n", "flip", "agree", "dist", "early", "last"}]."""
    out = []
    for r in sr_levels.short(rows, limit):
        out.append({"who": f"{r['strike']}{r['opt']}", "price": f"{r['price']:.2f}", "type": r["role"], "n": r["touches"],
                    "flip": r["status"] == "Flipped", "agree": r["agree"], "dist": r["dist"], "early": r.get("early", False),
                    "last": r["last"]})
    return out


def table_html(rows: list) -> str:
    if not rows:
        return '<div class="bep-float-foot" style="padding:8px 9px">No level with enough touches yet</div>'

    def tr(r):
        cls = "up" if r["type"] == "S" else "dn"                 # support = green, resistance = red
        name = "S" if r["type"] == "S" else "R"
        extra = (" \u21c6" if r["flip"] else "") + (" =" if r["agree"] else "") + (" ?" if r.get("early") else "")
        return (f'<tr><td>{r["who"]}</td><td class="a">{r["price"]}</td>'
                f'<td class="{cls}" style="font-weight:700">{name}({r["n"]}){extra}</td>'
                f'<td class="a">{r["last"]}</td></tr>')
    return ("<table class='bep-sr'><tr style='opacity:.55;font-size:10px'><td>Strike</td><td class='a'>Level</td><td>S / R</td><td class='a'>Last</td></tr>"
            + "".join(tr(r) for r in rows) + "</table>")


def _state(inline=False) -> dict:
    key = KEY + "_box" if inline else KEY
    try:
        return app.storage.user.setdefault(key, {"open": False, "min": False, "big": False, "x": None, "y": None})
    except Exception:
        return {"open": False, "min": False, "big": False, "x": None, "y": None}


def _save(s: dict, inline=False):
    try:
        app.storage.user[KEY + "_box" if inline else KEY] = dict(s)
    except Exception:
        pass


def build(engine, inline=False):
    """Creates the panel once per browser tab (call in the page root). Returns toggle() for the header icon.
    inline=True (decision 105): the same table as a fixed card on the Manual Entry page: always shown, no window buttons / drag / pop out,
    its own saved minimise / text size; the header popup is hidden there while the box shows."""
    s = _state(inline)
    pos = (f"left:{s['x']}px;top:{s['y']}px" if s.get("x") is not None
           else "left:calc(100vw - 1020px);top:64px")
    panel = ui.element("div").classes("bep-float bep-inline" if inline else "bep-float bep-twin").style("" if inline else pos)
    if not inline:
        panel.props(f'data-fid="{FID}"')
    with panel:
        with ui.element("div").classes("bep-float-bar"):
            if not inline:
                ui.html('<button class="bep-mac close" title="Close">×</button>', sanitize=False) \
                    .on("click", lambda: set_open(False))
            if not inline:
                ui.html('<button class="bep-mac min" title="Minimise">−</button>', sanitize=False) \
                    .on("click", lambda: set_min(not s.get("min")))
                ui.html('<button class="bep-mac zoom" title="Larger / smaller text">+</button>', sanitize=False) \
                    .on("click", lambda: set_big(not s.get("big")))
            ui.label("Support / resistance").classes("bep-float-title").tooltip(
                "How to use: option-price levels of ATM -1, ATM and ATM +1 (CE and PE, 5-minute candles) where the price turned back "
                "at least twice today. S = support (held from above, green), R = resistance (turned back from below, red); "
                "S(8) = support touched 8 times, R(2) = resistance touched twice, \u21c6 = broke and now holds from the other side, = means the CE and PE of that strike agree "
                "(CE support and PE resistance at the same price). Last touch = the 5-minute candle that touched the level last, newest on top. ? = the candle has not closed yet, so the level can still disappear. Levels touched in the last 30 minutes show here too. A broken level is not "
                "shown here (it is on the CE / PE meeting page). Display only, no alerts.")
        body = ui.element("div")
        with body:
            table = ui.html("", sanitize=False)

    def apply():
        panel.set_visibility(inline or bool(s.get("open")))
        body.set_visibility(not s.get("min"))
        if s.get("big"):
            panel.classes(add="big")
        else:
            panel.classes(remove="big")

    def set_open(v):
        s["open"] = bool(v)
        _save(s, inline)
        apply()
        if v:
            render()
            ui.run_javascript("setTimeout(() => window.bepFloatClamp && window.bepFloatClamp(), 50)")

    def set_min(v):
        s["min"] = bool(v)
        _save(s, inline)
        apply()

    def set_big(v):
        s["big"] = bool(v)
        _save(s, inline)
        apply()

    def on_pos(e):
        a = e.args if isinstance(e.args, dict) else {}
        if a.get("id") != FID:
            return
        if "x" in a and "y" in a:
            s["x"], s["y"] = int(a["x"]), int(a["y"])
            _save(s, inline)
            panel.style(f"left:{s['x']}px;top:{s['y']}px")
    if not inline:
        ui.on("bep_float_pos", on_pos)

    seen = {"sig": None}

    def render():
        if not (inline or s.get("open")):
            return
        names = engine.active()
        st = (engine.srlevels.get(names[0]) if names else None) or {}
        rows = mini_rows(st.get("rows", []), config.SR_SHORT_ROWS)
        sig = (tuple((r["who"], r["price"], r["type"], r["n"], r["flip"], r["agree"], r["last"], r["early"]) for r in rows), bool(st))
        if sig != seen["sig"]:
            seen["sig"] = sig
            table.set_content(table_html(rows) if st else
                              '<div class="bep-float-foot" style="padding:8px 9px">Waiting for the minute candles\u2026</div>')
    apply()
    render()
    ui.timer(2.0, render)
    return lambda: set_open(not s.get("open"))
