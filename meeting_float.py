"""
meeting_float.py - the floating "Recent meetings" panel (user, 31 Dec 2026, decision 101). Same look and behaviour as
the Sniper Levels / Near BEP panels (drag by the title bar, red close, yellow minimise, green larger text, position
remembered per browser, CSS / drag script from near_float.CSS), but it lists only the CE / PE meetings (meeting.py)
of the last N minutes (default 5, box in the panel, saved) of ATM -1 / ATM / ATM +1, newest first:
Time (of the candle close), Strike with an arrow (green up = CE above after the meeting, red down = PE above), Meeting price.
Data from Engine.meeting (no Upstox calls of its own). Display only: no alerts, no auto-open, a row click does nothing.
"""
from datetime import datetime

from nicegui import app, ui

import config
import meeting
import settings_store
from market_utils import IST

KEY = "meeting_float"                  # app.storage.user: {"open", "min", "big", "x", "y"}
FID = "meeting"


def mini_rows(log: list, now, minutes: int) -> list:
    """Engine.meeting[name]["log"] -> [{"time", "strike", "price", "dir", "up", "ago"}] of the last `minutes`; with none, the latest meeting (old=True) until a new one comes."""
    out = []
    found = meeting.recent(log, now, minutes)
    old = False
    if not found and log:                      # none in the window: keep the latest meeting until a new one comes
        t = max(r["time"] for r in log)
        found = [(r, None) for r in sorted((r for r in log if r["time"] == t), key=lambda r: r["strike"], reverse=True)]
        old = True
    for r, ago in found:
        d = r.get("to")
        out.append({"time": r["time"], "strike": r["strike"], "price": f"{r['price']:.2f}",
                    "dir": {"CE": "UP", "PE": "DOWN"}.get(d, "="), "up": d == "CE" if d else None,
                    "ago": "" if ago is None else ("now" if ago < 1 else f"{ago}m ago"), "old": old})
    return out


def table_html(rows: list, minutes: int) -> str:
    if not rows:
        return (f'<div class="bep-float-foot" style="padding:8px 9px">No CE / PE meeting in the last {minutes} min</div>')

    def tr(r):
        o = ' style="opacity:.6"' if r.get("old") else ""
        cls = "" if r["up"] is None else ("up" if r["up"] else "dn")
        arrow = "" if r["up"] is None else (" \u25b2" if r["up"] else " \u25bc")     # green up / red down
        return (f'<tr{o}><td>{r["time"]}</td><td class="{cls}" style="font-weight:700">{r["strike"]}{arrow}</td>'
                f'<td class="a">{r["price"]}</td></tr>')
    note = (f'<div class="bep-float-foot">Latest meeting, older than {minutes} min</div>'
            if rows and rows[0].get("old") else "")
    return ("<table><tr style='opacity:.55;font-size:10px'><td>Time</td><td>Strike</td><td class='a'>Meets at</td></tr>"
            + "".join(tr(r) for r in rows) + "</table>" + note)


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
           else "left:calc(100vw - 760px);top:64px")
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
            if not inline:
                ui.html('<button class="bep-mac pop" style="background:#5b9cf5" title="Pop out: separate window that stays on top '
                        '(Chrome / Edge, localhost or https)" onclick="window.bepPopOut(\'meeting\')">↗</button>', sanitize=False)
            ui.label("Recent meetings").classes("bep-float-title").tooltip(
                "How to use: the CE / PE meetings (the price at which the CE and PE of a strike became equal) of ATM -1, "
                "ATM and ATM +1 in the last few minutes, newest first. The arrow next to the strike = which leg went above the meeting price: "
                "green up = CE above = NIFTY moving UP, red down = PE above = DOWN. Updates once a minute. Display only, no alerts.")
        body = ui.element("div")
        with body:
            table = ui.html("", sanitize=False)
            with ui.row().classes("items-center gap-1 no-wrap").style("padding:0 9px 4px"):
                ui.label("Last").classes("bep-float-foot").style("padding:0")
                ui.number(value=config.MEETING_RECENT_MIN, min=1, max=60, step=1, format="%d",
                          on_change=lambda e: set_minutes(e.value)).props("dense borderless").classes("w-12") \
                    .style("font-size:11px").tooltip("Show meetings of the last N minutes (default 5, saved)")
                ui.label("min").classes("bep-float-foot").style("padding:0")
                foot = ui.label("").classes("bep-float-foot").style("padding:0 0 0 6px")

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

    def set_minutes(v):
        try:
            v = int(v)
        except (TypeError, ValueError):
            return
        if 1 <= v <= 60 and v != config.MEETING_RECENT_MIN:
            config.MEETING_RECENT_MIN = v
            settings_store.save()
            seen["sig"] = None
            render()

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
        st = (engine.meeting.get(names[0]) if names else None) or {}
        now = datetime.now(IST).replace(tzinfo=None)
        minutes = config.MEETING_RECENT_MIN
        rows = mini_rows(st.get("log", []), now, minutes)
        sig = (tuple((r["time"], r["strike"], r["price"], r["dir"], r["ago"], r["old"]) for r in rows), minutes, bool(st))
        if sig != seen["sig"]:
            seen["sig"] = sig
            table.set_content(table_html(rows, minutes) if st else
                              '<div class="bep-float-foot" style="padding:8px 9px">Waiting for the minute candles…</div>')
        foot.set_text(f"ATM {st['atm']} · {st['at']:%H:%M}" if st.get("atm") else "")
    apply()
    render()
    ui.timer(2.0, render)
    return lambda: set_open(not s.get("open"))
