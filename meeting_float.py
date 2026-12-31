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
    """Engine.meeting[name]["log"] -> [{"time", "strike", "price", "dir", "up", "ago"}] of the last `minutes`."""
    out = []
    for r, ago in meeting.recent(log, now, minutes):
        d = r.get("to")
        out.append({"time": r["time"], "strike": r["strike"], "price": f"{r['price']:.2f}",
                    "dir": {"CE": "UP", "PE": "DOWN"}.get(d, "="), "up": d == "CE" if d else None,
                    "ago": "now" if ago < 1 else f"{ago}m ago"})
    return out


def table_html(rows: list, minutes: int) -> str:
    if not rows:
        return (f'<div class="bep-float-foot" style="padding:8px 9px">No CE / PE meeting in the last {minutes} min</div>')

    def tr(r):
        cls = "" if r["up"] is None else ("up" if r["up"] else "dn")
        arrow = "" if r["up"] is None else (" \u25b2" if r["up"] else " \u25bc")     # green up / red down
        return (f'<tr><td>{r["time"]}</td><td class="{cls}" style="font-weight:700">{r["strike"]}{arrow}</td>'
                f'<td class="a">{r["price"]}</td></tr>')
    return ("<table><tr style='opacity:.55;font-size:10px'><td>Time</td><td>Strike</td><td class='a'>Meets at</td></tr>"
            + "".join(tr(r) for r in rows) + "</table>")


def _state() -> dict:
    try:
        return app.storage.user.setdefault(KEY, {"open": False, "min": False, "big": False, "x": None, "y": None})
    except Exception:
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
           else "left:calc(100vw - 800px);top:64px")
    panel = ui.element("div").classes("bep-float").style(pos + ";width:330px").props(f'data-fid="{FID}"')
    with panel:
        with ui.element("div").classes("bep-float-bar"):
            ui.html('<button class="bep-mac close" title="Close">×</button>', sanitize=False) \
                .on("click", lambda: set_open(False))
            ui.html('<button class="bep-mac min" title="Minimise">−</button>', sanitize=False) \
                .on("click", lambda: set_min(not s.get("min")))
            ui.html('<button class="bep-mac zoom" title="Larger / smaller text">+</button>', sanitize=False) \
                .on("click", lambda: set_big(not s.get("big")))
            ui.html('<button class="bep-mac pop" style="background:#5b9cf5" title="Pop out: separate window that stays on top '
                    '(Chrome / Edge, localhost or https)" onclick="window.bepPopOut(\'meeting\')">↗</button>', sanitize=False)
            ui.label("Recent meetings").classes("bep-float-title").tooltip(
                "How to use: the CE / PE meetings (the price at which the CE and PE of a strike became equal) of ATM -1, "
                "ATM and ATM +1 in the last few minutes, newest first. The arrow next to the strike = which leg went above the meeting price: "
                "green up = CE above = NIFTY moving UP, red down = PE above = DOWN. Updates once a minute. Display only, no alerts.")
        body = ui.element("div")
        with body:
            table = ui.html("", sanitize=False)
            with ui.row().classes("items-center gap-2").style("padding:2px 9px 6px"):
                ui.label("Last").classes("bep-float-foot").style("padding:0")
                ui.number(value=config.MEETING_RECENT_MIN, min=1, max=60, step=1, format="%d",
                                on_change=lambda e: set_minutes(e.value)).props("dense borderless").classes("w-14") \
                    .tooltip("Show meetings of the last N minutes (default 5, saved)")
                ui.label("minutes").classes("bep-float-foot").style("padding:0")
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
            render()
            ui.run_javascript("setTimeout(() => window.bepFloatClamp && window.bepFloatClamp(), 50)")

    def set_min(v):
        s["min"] = bool(v)
        _save(s)
        apply()

    def set_big(v):
        s["big"] = bool(v)
        _save(s)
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
            _save(s)
            panel.style(f"left:{s['x']}px;top:{s['y']}px")
    ui.on("bep_float_pos", on_pos)

    seen = {"sig": None}

    def render():
        if not s.get("open"):
            return
        names = engine.active()
        st = (engine.meeting.get(names[0]) if names else None) or {}
        now = datetime.now(IST).replace(tzinfo=None)
        minutes = config.MEETING_RECENT_MIN
        rows = mini_rows(st.get("log", []), now, minutes)
        sig = (tuple((r["time"], r["strike"], r["price"], r["dir"], r["ago"]) for r in rows), minutes, bool(st))
        if sig != seen["sig"]:
            seen["sig"] = sig
            table.set_content(table_html(rows, minutes) if st else
                              '<div class="bep-float-foot" style="padding:8px 9px">Waiting for the minute candles…</div>')
        foot.set_text(f"ATM {st['atm']} · updated {st['at']:%H:%M:%S}" if st.get("atm") else "")
    apply()
    render()
    ui.timer(2.0, render)
    return lambda: set_open(not s.get("open"))
