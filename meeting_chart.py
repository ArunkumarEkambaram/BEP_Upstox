"""
meeting_chart.py - CE / PE meeting chart (user, 30 Dec 2026: "similar chart as in the NIFTY_HistoricalData backtest,
only the chart, no backtest").

Click a strike on Strike Signals > CE / PE meeting: one popup with the CE candles above the PE candles of that strike
on one time axis (ECharts, built into NiceGUI):
  - Candle dropdown 1 / 3 / 5 minutes (opens on 5); rising candles hollow, falling candles filled
  - a "Met" dot on both legs at every meeting (meeting.py) and a teal line at the meeting price, from the meeting to
    the next one (or the last candle); the latest meeting's price is written on its line
  - the O / H / L / C of both legs for the candle under the mouse (the last candle when the mouse is off the chart)
  - drag to move, wheel to zoom, "Reset chart"
  - today: the forming candle follows the live LTP every 2 s, candles re-read every 30 s (Engine.chart_data)
Display only: no orders, no trade marks (the backtest's buy / sell / stop loss are not part of this app).
"""
import json
from datetime import datetime

from nicegui import ui

import config
import market_utils
from engine import engine
from support_chart import DOWN, GRID, TEXT, UP, bucket, hhmm, with_ltp

IST = market_utils.IST
MEET_LINE = "#00b894"                              # teal line at the meeting price
MEET_DOT = "#111111"                               # the "Met" dot
TF_CHOICES = {1: "1 minute", 3: "3 minutes", 5: "5 minutes"}
DEFAULT_TF = 5
HOLLOW = "rgba(0,0,0,0)"                           # rising candles are hollow: direction not by colour alone
PANES = ({"top": "6%", "height": "36%"}, {"top": "54%", "height": "36%"})


def _fmt(x) -> str:
    return "–" if x is None else f"{x:,.2f}"


def readout_map(ce: list, pe: list) -> dict:
    """{"HH:MM": "13:40   CE O .. H .. L .. C ..   PE O .. H .. L .. C .."} for every candle time of either leg."""
    by = [{hhmm(c[0]): c for c in legs} for legs in (ce, pe)]
    out = {}
    for t in sorted(set(by[0]) | set(by[1])):
        parts = []
        for name, d in zip(("CE", "PE"), by):
            c = d.get(t)
            parts.append(f"{name} " + (f"O {_fmt(c[1])} H {_fmt(c[2])} L {_fmt(c[3])} C {_fmt(c[4])}" if c else "no trades"))
        out[t] = f"{t}   " + "   ".join(parts)
    return out


def meet_lines(meets: list, cats: list) -> list:
    """[(meeting, from_candle, to_candle)] oldest first: each meeting price line runs to the next meeting's candle, the
    last one to the last candle. Meetings outside the candles are left out."""
    rows = sorted((m for m in meets or [] if bucket(m["time"], cats)), key=lambda m: m["time"])
    out = []
    for i, m in enumerate(rows):
        a = bucket(m["time"], cats)
        b = bucket(rows[i + 1]["time"], cats) if i + 1 < len(rows) else cats[-1]
        out.append((m, a, max(a, b) if b else a))
    return out


def chart_options(ce: list, pe: list, strike, meets: list = None) -> dict:
    """ECharts option: CE candles (top grid) over PE candles (bottom grid), one shared category axis.
    ce / pe = [[ts, o, h, l, c, vol], ...] oldest first."""
    cats = sorted({hhmm(c[0]) for c in list(ce) + list(pe)})
    series, y_axes, x_axes, grids, titles = [], [], [], [], []
    lines = meet_lines(meets, cats)
    for i, (name, candles) in enumerate((("CE", ce), ("PE", pe))):
        by = {hhmm(c[0]): c for c in candles}
        data = [[by[t][1], by[t][4], by[t][3], by[t][2]] if t in by else "-" for t in cats]
        lo = min([c[3] for c in candles] + [m["price"] for m, _, _ in lines], default=0)
        hi = max([c[2] for c in candles] + [m["price"] for m, _, _ in lines], default=1)
        pad = max((hi - lo) * 0.08, 1)
        mark_lines, points = [], []
        for m, a, b in lines:
            y = round(float(m["price"]), 2)
            latest = bool(m.get("latest"))
            first = {"coord": [a, y], "lineStyle": {"color": MEET_LINE, "width": 2, "type": "solid"}}
            if latest:
                first["label"] = {"show": True, "formatter": f"Meeting {y:.2f}", "color": "#fff", "position": "end",
                                  "backgroundColor": MEET_LINE, "padding": [2, 4]}
            else:
                first["label"] = {"show": False}
            mark_lines.append([first, {"coord": [b, y]}])
            c = by.get(a)
            top = c[2] if c else y
            points.append({"name": f"Met {m['price']:.2f} at {m['time']}", "coord": [a, round(top, 2)], "value": "Met",
                           "symbol": "circle", "symbolSize": 16, "symbolOffset": [0, -16],
                           "itemStyle": {"color": MEET_DOT, "borderColor": "#ffffff", "borderWidth": 1.5},
                           "label": {"show": True, "formatter": "Met", "position": "top", "color": TEXT, "fontSize": 11,
                                     "offset": [0, -2]}})
        if candles:
            last = candles[-1]
            col = UP if last[4] >= last[1] else DOWN
            y = round(last[4], 2)
            mark_lines.append([{"coord": [cats[0], y], "lineStyle": {"color": col, "type": "dotted"},
                                "label": {"show": True, "formatter": f"{int(float(strike))} {name}  {last[4]:.2f}",
                                          "color": "#fff", "position": "end", "backgroundColor": col,
                                          "padding": [2, 4], "distance": 4}},
                               {"coord": [cats[-1], y]}])
        grids.append({"left": 56, "right": 120, **PANES[i]})
        x_axes.append({"type": "category", "gridIndex": i, "data": cats, "boundaryGap": True,
                       "axisLine": {"lineStyle": {"color": GRID}}, "axisTick": {"show": i == 1},
                       "axisLabel": {"color": TEXT, "show": i == 1},
                       "splitLine": {"show": True, "lineStyle": {"color": GRID}},
                       "axisPointer": {"show": True, "label": {"show": i == 1}}})
        y_axes.append({"scale": True, "gridIndex": i, "position": "right", "min": round(lo - pad, 2),
                       "max": round(hi + pad, 2),
                       "axisLabel": {"color": TEXT, "showMinLabel": False, "showMaxLabel": False},
                       "splitLine": {"lineStyle": {"color": GRID}}})
        series.append({"name": f"{int(float(strike))} {name}", "type": "candlestick", "xAxisIndex": i, "yAxisIndex": i,
                       "data": data,
                       "itemStyle": {"color": HOLLOW, "color0": DOWN, "borderColor": UP, "borderColor0": DOWN},
                       "markLine": {"symbol": ["none", "none"], "silent": True, "animation": False, "data": mark_lines},
                       "markPoint": {"data": points, "silent": True}})
        titles.append({"text": f"{int(float(strike))} {name}", "left": 60, "top": f"{3 + 48 * i}%",
                       "textStyle": {"color": TEXT, "fontSize": 12, "fontWeight": "normal"}})
    return {
        "animation": False,
        "backgroundColor": "transparent",
        "textStyle": {"color": TEXT},
        "title": titles,
        "tooltip": {"show": False},
        "axisPointer": {"link": [{"xAxisIndex": "all"}], "snap": True},
        "grid": grids,
        "xAxis": x_axes,
        "yAxis": y_axes,
        "dataZoom": [{"type": "inside", "xAxisIndex": [0, 1], "zoomOnMouseWheel": True, "moveOnMouseMove": True}],
        "series": series,
    }


def detail(meets: list) -> str:
    """'Met 13:37 at 163.50, 13:52 at 160.10' - every meeting of this strike today, oldest first."""
    rows = sorted(meets or [], key=lambda m: m["time"])
    if not rows:
        return "No CE / PE meeting yet today at this strike."
    return "Met " + ", ".join(f"{m['time']} at {m['price']:.2f}" for m in rows) + "."


def day_title(day: str, strike) -> str:
    try:
        d = datetime.strptime(day, "%Y-%m-%d")
        return f"{d:%a, %d %b, %Y}: {int(float(strike)):,} CE and PE"
    except ValueError:
        return f"{int(float(strike)):,} CE and PE"


def open_chart(name: str, strike, meets=None):
    """The popup. Built on the page layout (not inside a table row), so a table redraw can't close it.
    meets() -> this strike's meetings (rows of Engine.meeting[name]["log"])."""
    try:
        strike = int(float(strike))
    except (TypeError, ValueError):
        ui.notify("No strike to chart.", type="warning")
        return
    state = {"tf": DEFAULT_TF, "data": {}, "ready": False}
    with ui.context.client.layout, ui.dialog() as dlg, \
            ui.card().classes("p-3").style("width: min(1150px, 96vw); max-width: 96vw"):
        with ui.row().classes("w-full items-start gap-3 no-wrap"):
            with ui.column().classes("gap-0"):
                title = ui.label("").classes("text-lg font-bold")
                line = ui.label("").classes("text-sm opacity-70")
            ui.space()
            ui.button(icon="refresh", on_click=lambda: load(True)).props("flat round dense") \
                .tooltip("Read the candles again now")
            ui.button(icon="close", on_click=dlg.close).props("flat round dense")
        with ui.row().classes("w-full items-center gap-4"):
            tf_s = ui.select(TF_CHOICES, value=DEFAULT_TF, label="Candle").props("dense outlined").classes("w-40")
            ui.html(f'<span style="color:{MEET_LINE};font-weight:700">━</span> Meeting price &nbsp;&nbsp; '
                    f'<span style="background:{MEET_DOT};color:#fff;border-radius:9px;padding:0 6px;font-size:11px;'
                    f'border:1px solid #fff">Met</span> a CE / PE meeting').classes("text-sm")
            ui.space()
            ui.button("Reset chart", on_click=lambda: chart.run_chart_method(
                "dispatchAction", {"type": "dataZoom", "start": 0, "end": 100})).props("flat dense no-caps")
        ui.label("Drag to move, and use the mouse wheel to zoom.").classes("text-xs opacity-60")
        read = ui.label("").classes("text-sm font-mono")
        chart = ui.echart(chart_options([], [], strike)).classes("w-full").style("height: 66vh; min-height: 380px")
        note = ui.label("").classes("text-xs opacity-60")

    def live() -> bool:
        d = state["data"].get("CE")
        return bool(d) and not d["replay"] and market_utils.is_market_open()

    def legs() -> tuple:
        """CE and PE candles, the forming candle moved to the live LTP while the market is open."""
        out = []
        for o in ("CE", "PE"):
            d = state["data"].get(o) or {"candles": []}
            c = d["candles"]
            if live():
                c = with_ltp(c, engine.chart_ltp(name, strike, o, d.get("ik")), state["tf"], datetime.now(IST))
            out.append(c)
        return out[0], out[1]

    def draw():
        if not state["data"]:
            return
        ce, pe = legs()
        m = meets() if meets else []
        chart.options.clear()
        chart.options.update(chart_options(ce, pe, strike, m))
        chart.update()
        rd = readout_map(ce, pe)
        last = rd[max(rd)] if rd else ""
        ui.run_javascript(f"window.__mcRead = window.__mcRead || {{}}; window.__mcRead[{chart.id}] = "
                          f"{{map: {json.dumps(rd)}, last: {json.dumps(last)}, cats: {json.dumps(sorted(rd))}}};")
        d = state["data"].get("CE") or {}
        title.set_text(day_title(d.get("day", ""), strike))
        line.set_text(detail(m))
        if not state["ready"] or not read.text:
            read.set_text(last)
        errs = [f"{o}: {state['data'][o]['err']}" for o in ("CE", "PE") if state["data"].get(o, {}).get("err")]
        note.set_text((" · ".join(errs) + " · " if errs else "")
                      + ("Live: the last candle follows the LTP; candles re-read every "
                         f"{config.CHART_REFRESH_SECONDS} s. " if live() else
                         "Replayed day. " if d.get("replay") else "Market closed: last candles. ")
                      + "Display only.")
        if not state["ready"]:                                  # mouse readout, wired once
            state["ready"] = True
            rid = getattr(read, "html_id", f"c{read.id}")
            ui.run_javascript(                                    # wait for the chart to exist, then listen once
                f"(function w(n) {{ const c = getElement({chart.id}); "
                f"if (!c || !c.chart) {{ if (n < 50) setTimeout(() => w(n + 1), 100); return; }} "
                f"c.chart.on('updateAxisPointer', (e) => {{ const r = (window.__mcRead || {{}})[{chart.id}]; "
                f"const el = document.getElementById('{rid}'); if (!r || !el) return; "
                f"const a = (e.axesInfo || [])[0]; "
                f"const k = a && (typeof a.value === 'number' ? r.cats[a.value] : a.value); "
                f"el.textContent = (k && r.map[k]) || r.last; }}); }})(0);")

    async def load(force=False):
        for o in ("CE", "PE"):
            state["data"][o] = await engine.chart_data(name, strike, o, state["tf"], force=force)
        draw()

    async def tf_changed(_=None):
        state["tf"] = int(tf_s.value)
        await load()

    tf_s.on_value_change(tf_changed)
    with dlg:
        t_ltp = ui.timer(config.CHART_LTP_SECONDS, lambda: draw() if live() else None)
        t_load = ui.timer(config.CHART_REFRESH_SECONDS, lambda: load() if live() else None)
        ui.timer(0.05, load, once=True)

    def closed(e):
        if not e.value:
            t_ltp.cancel()
            t_load.cancel()
            dlg.delete()
    dlg.on_value_change(closed)
    dlg.open()
