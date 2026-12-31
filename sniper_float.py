"""
sniper_float.py - the floating Sniper Levels panel (user, 30 Dec 2026). Same look and behaviour as the floating
Near BEP panel (near_float.py: drag by the title bar, red close, yellow minimise, green larger text, position
remembered per browser), but for sniper.py: the 4 rows (CE / PE closest above and below their strike's Sniper
Level) with Strike, its Sniper Level and LTP - Sniper (green / red = above / below). A row click does nothing.
Data from Engine.sniper (no Upstox calls of its own). CSS / drag script come from near_float.CSS (loaded in app.py).
"""
from nicegui import app, ui

import sniper
from near_float import last_view_stale

KEY = "sniper_float"                    # app.storage.user: {"open", "min", "big", "x", "y"}
FID = "sniper"


def mini_rows(st: dict) -> list:
    """Engine.sniper[name] -> [{"opt", "up", "level", "diff", "near", "empty"}] for the 4 slots."""
    out = []
    for r in (st or {}).get("rows", []):
        if r.get("diff") is None:
            out.append({"opt": f"-- {r['opt']}", "up": r.get("side") == "above", "level": "--", "diff": "--",
                        "near": False, "empty": True})
            continue
        d = float(r["diff"])
        out.append({"opt": f"{r['strike']}{r['opt']}", "up": d >= 0, "level": f"{float(r['bep']):.2f}",
                    "diff": f"{d:+.2f}", "near": abs(d) <= sniper.NEAR_PTS, "empty": False})
    return out


def table_html(rows: list) -> str:
    if not rows:
        return '<div class="bep-float-foot" style="padding:8px 9px">Waiting for NIFTY, the LTPs and the previous closes…</div>'

    def tr(r):
        cls = ("near " if r["near"] else "") + ("empty" if r["empty"] else "")
        return (f'<tr class="{cls.strip()}"><td>{r["opt"]}</td>'
                f'<td class="a {"up" if r["up"] else "dn"}">{r["level"]}</td>'
                f'<td class="d {"" if r["empty"] else ("up" if r["up"] else "dn")}">{r["diff"]}</td></tr>')
    return "<table>" + "".join(tr(r) for r in rows) + "</table>"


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
           else "left:calc(100vw - 500px);top:64px")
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
            title = ui.label("Sniper Levels").classes("bep-float-title")
            title.tooltip("How to use: Sniper Level of a strike = (previous day close of the CE 2 strikes above + previous "
                          "day close of the PE 2 strikes below) / 2. Each row = a CE / PE of ATM ± 2 with its level and "
                          "LTP - level (green above, red below, amber within 10 points). Display only, no alerts.")
        body = ui.element("div")
        with body:
            table = ui.html("", sanitize=False)
            foot = ui.label("").classes("bep-float-foot")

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
        st = (engine.sniper.get(names[0]) if names else None) or {}
        rows = mini_rows(st)
        sig = (tuple((r["opt"], r["level"], r["diff"], r["near"]) for r in rows), st.get("atm"))
        if sig != seen["sig"]:
            seen["sig"] = sig
            table.set_content(table_html(rows))
        title.set_text(f"Sniper Levels · ATM {st['atm']}" if st.get("atm") else "Sniper Levels")
        stale = last_view_stale(st)
        if stale:
            panel.classes(add="stale")
        else:
            panel.classes(remove="stale")
        foot.set_text(stale or (f"{st['at']:%H:%M:%S} · ±{sniper.NEAR_PTS} pts amber" if st.get("at") else ""))
    apply()
    render()
    ui.timer(2.0, render)
    return lambda: set_open(not s.get("open"))
