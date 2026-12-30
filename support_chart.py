"""
support_chart.py - BEP Support strike chart popup (user, 7 Dec: "whenever I click the strike a popup chart can be
displayed like Chartink"; all suggested answers).

Click a strike on BEP Support > Support board, a leg on BEP Pair cross or an option on Near BEP: a popup with that
option's candles of the day (today, or the replayed day), drawn with ECharts (built into NiceGUI):
  - candles + volume bars, 1 / 3 / 5 min buttons (5 min first), CE | PE switch for the same strike
  - BEP as a purple line, each support row of that option as a marker under its candle (green = held, red =
    failed; the clicked row amber) and its fail level as a dashed red line over its fail window
  - today: the forming candle follows the live LTP every 2 s (the cards' LTP batch / the live feed, no Upstox
    call); the candles are fetched again every 30 s while the popup is open (Engine.chart_data). A replayed day
    is static. Display only: no orders.
"""
from datetime import datetime, timedelta

from nicegui import ui

import config
import market_utils
from engine import engine

IST = market_utils.IST
UP, DOWN = "#089981", "#f23645"                 # TradingView-like candle colours
BEP_COLOUR, FAIL_COLOUR, FOCUS_COLOUR = "#9c27b0", "#ef5350", "#f59e0b"
MEET_COLOUR = "#2196f3"                         # CE / PE meeting points (blue diamonds, dashed line at the latest)
TEXT, GRID = "#8a8f98", "rgba(138,143,152,0.18)"
TF_CHOICES = {1: "1m", 3: "3m", 5: "5m"}
SUPPORT_TF = 5                                  # the Support board's candles
FAIL_WINDOW_MIN = SUPPORT_TF * (getattr(config, "SUPPORT_FAIL_WINDOW_CANDLES", 3) or 3)


def hhmm(ts: str) -> str:
    """'2026-12-07T09:35:00+05:30' -> '09:35'."""
    return ts[11:16]


def _plus(t: str, minutes: int) -> str:
    d = datetime.strptime(t, "%H:%M") + timedelta(minutes=minutes)
    return d.strftime("%H:%M")


def bucket(t: str, cats: list):
    """The candle (category, 'HH:MM' start) holding time t: the last start at or before t, else None."""
    best = None
    for c in cats:
        if c <= t:
            best = c
        else:
            break
    return best


def with_ltp(candles: list, ltp, tf: int, now: datetime) -> list:
    """The candles with the forming one (its end after `now`) moved to the live LTP: close = LTP, high / low
    stretched. Others unchanged. `now` is IST."""
    if not candles or ltp is None:
        return candles
    last = candles[-1]
    try:
        start = datetime.fromisoformat(last[0])
    except ValueError:
        return candles
    if not (start <= now < start + timedelta(minutes=tf)):
        return candles
    ltp = float(ltp)
    return candles[:-1] + [[last[0], last[1], max(last[2], ltp), min(last[3], ltp), ltp, last[5]]]


def chart_options(candles: list, bep, rows: list, focus: str = None, meets: list = None) -> dict:
    """ECharts option for one option's candles. candles = [[ts, o, h, l, c, vol], ...] oldest first; rows = its
    support rows ({time, state, rule, active_flush_low, fail_time}); focus = the clicked row's time."""
    cats = [hhmm(c[0]) for c in candles]
    ohlc = [[c[1], c[4], c[3], c[2]] for c in candles]          # ECharts: open, close, low, high
    vols = [{"value": c[5], "itemStyle": {"color": (UP if c[4] >= c[1] else DOWN) + "88"}} for c in candles]
    lows = {hhmm(c[0]): c[3] for c in candles}
    levels = [c[3] for c in candles] + [c[2] for c in candles]

    mark_lines, points = [], []
    if bep is not None:
        levels.append(float(bep))
        mark_lines.append({"yAxis": round(float(bep), 2), "name": "BEP",
                           "lineStyle": {"color": BEP_COLOUR, "width": 2, "type": "solid"},
                           "label": {"formatter": f"BEP {float(bep):.2f}", "color": "#fff",
                                     "backgroundColor": BEP_COLOUR, "padding": [2, 4], "position": "end"}})
    for r in rows:
        t = r.get("time")
        at = bucket(t, cats) if t else None
        if at is None:
            continue
        failed = r.get("state") == "red"
        how = "Failed breakdown" if r.get("rule") == 1 else "Touch and go"
        colour = FOCUS_COLOUR if focus and t == focus else (FAIL_COLOUR if failed else UP)
        label = f"{how} {t}" + (f" · failed {r['fail_time']}" if failed and r.get("fail_time") else " · held")
        points.append({"name": label, "coord": [at, lows.get(at)], "value": "S",
                       "symbol": "triangle", "symbolSize": 12 if colour != FOCUS_COLOUR else 16,
                       "symbolOffset": [0, 14], "itemStyle": {"color": colour},
                       "label": {"show": False}})
        fl = r.get("active_flush_low")
        if fl is not None:
            levels.append(float(fl))
            end = bucket(r["fail_time"], cats) if failed and r.get("fail_time") else \
                bucket(_plus(t, FAIL_WINDOW_MIN), cats)
            end = end if end and end > at else (cats[-1] if cats and cats[-1] > at else at)
            mark_lines.append([
                {"coord": [at, round(float(fl), 2)], "name": f"fail {float(fl):.2f}",
                 "lineStyle": {"color": FAIL_COLOUR, "type": "dashed", "width": 1.5},
                 "label": {"formatter": f"fail {float(fl):.2f}", "color": FAIL_COLOUR, "position": "end"}},
                {"coord": [end, round(float(fl), 2)]}])
    for m in meets or []:                       # CE / PE meeting points (meeting.py, decision 99)
        at = bucket(m["time"], cats)
        levels.append(float(m["price"]))
        if at is not None:
            points.append({"name": f"CE = PE meeting {m['price']:.2f} at {m['time']}", "coord": [at, round(m["price"], 2)],
                           "value": "M", "symbol": "diamond", "symbolSize": 16 if m.get("latest") else 12,
                           "itemStyle": {"color": MEET_COLOUR if m.get("latest") else MEET_COLOUR + "99"},
                           "label": {"show": True, "color": "#fff", "fontSize": 9}})
        if m.get("latest"):
            mark_lines.append({"yAxis": round(m["price"], 2), "name": "Meeting",
                               "lineStyle": {"color": MEET_COLOUR, "width": 1.5, "type": "dashed"},
                               "label": {"formatter": f"Meeting {m['price']:.2f}", "color": "#fff",
                                         "backgroundColor": MEET_COLOUR, "padding": [2, 4], "position": "insideEndTop"}})
    if candles:
        last = candles[-1]
        mark_lines.append({"yAxis": round(last[4], 2), "name": "LTP",
                           "lineStyle": {"color": UP if last[4] >= last[1] else DOWN, "type": "dotted"},
                           "label": {"formatter": f"{last[4]:.2f}", "color": "#fff", "position": "end",
                                     "backgroundColor": UP if last[4] >= last[1] else DOWN, "padding": [2, 4]}})
    lo, hi = (min(levels), max(levels)) if levels else (0, 1)
    pad = max((hi - lo) * 0.06, 1)

    return {
        "animation": False,
        "backgroundColor": "transparent",
        "textStyle": {"color": TEXT},
        "tooltip": {"trigger": "axis", "axisPointer": {"type": "cross"}},
        "axisPointer": {"link": [{"xAxisIndex": "all"}]},
        "grid": [{"left": 56, "right": 84, "top": 16, "height": "66%"},
                 {"left": 56, "right": 84, "top": "78%", "height": "14%"}],
        "xAxis": [
            {"type": "category", "data": cats, "boundaryGap": True, "axisLine": {"lineStyle": {"color": GRID}},
             "axisLabel": {"color": TEXT}, "splitLine": {"show": True, "lineStyle": {"color": GRID}}},
            {"type": "category", "gridIndex": 1, "data": cats, "axisLabel": {"show": False},
             "axisTick": {"show": False}, "axisLine": {"lineStyle": {"color": GRID}}},
        ],
        "yAxis": [
            {"scale": True, "position": "right", "min": round(lo - pad, 2), "max": round(hi + pad, 2),
             "axisLabel": {"color": TEXT, "showMinLabel": False, "showMaxLabel": False},
             "splitLine": {"lineStyle": {"color": GRID}}},
            {"min": 0, "gridIndex": 1, "position": "right", "axisLabel": {"show": False},
             "splitLine": {"show": False}},
        ],
        "dataZoom": [{"type": "inside", "xAxisIndex": [0, 1]}],
        "series": [
            {"name": "Price", "type": "candlestick", "data": ohlc,
             "itemStyle": {"color": UP, "color0": DOWN, "borderColor": UP, "borderColor0": DOWN},
             "markLine": {"symbol": ["none", "none"], "silent": True, "data": mark_lines},
             "markPoint": {"data": points, "tooltip": {"formatter": "{b}"}}},
            {"name": "Volume", "type": "bar", "xAxisIndex": 1, "yAxisIndex": 1, "data": vols},
        ],
    }


def summary(candles: list, bep, opt: str, strike) -> str:
    """'25750 CE · O 129.70 H 131.85 L 121.75 C 124.30 · BEP 138.05 (−13.75)' for the last candle."""
    if not candles:
        return f"{strike} {opt} · no candles yet"
    c = candles[-1]
    s = f"{strike} {opt} · {hhmm(c[0])} O {c[1]:.2f} H {c[2]:.2f} L {c[3]:.2f} C {c[4]:.2f}"
    if bep is not None:
        s += f" · BEP {float(bep):.2f} ({c[4] - float(bep):+.2f})"
    return s


def open_chart(name: str, strike, opt: str, focus: str = None, tf=None, meets=None):
    """The popup. Built on the page layout (not inside a table row), so a table redraw can't close it."""
    try:
        strike = int(float(strike))
    except (TypeError, ValueError):
        ui.notify("No strike to chart.", type="warning")
        return
    try:
        tf = int(str(tf).rstrip("m")) if tf else SUPPORT_TF          # the clicked row's timeframe (decision 59)
    except ValueError:
        tf = SUPPORT_TF
    tf = tf if tf in TF_CHOICES else SUPPORT_TF
    state = {"opt": opt, "tf": tf, "data": None, "focus": focus}
    with ui.context.client.layout, ui.dialog() as dlg, \
            ui.card().classes("p-3").style("width: min(1150px, 96vw); max-width: 96vw"):
        with ui.row().classes("w-full items-center gap-3 no-wrap"):
            title = ui.label("").classes("text-lg font-bold")
            ui.space()
            opt_t = ui.toggle(["CE", "PE"], value=opt).props("dense no-caps")
            tf_t = ui.toggle(TF_CHOICES, value=tf).props("dense no-caps")
            ui.button(icon="refresh", on_click=lambda: load(True)).props("flat round dense") \
                .tooltip("Read the candles again now")
            ui.button(icon="close", on_click=dlg.close).props("flat round dense")
        line = ui.label("").classes("text-sm")
        chart = ui.echart(chart_options([], None, [])).classes("w-full").style("height: 62vh; min-height: 340px")
        note = ui.label("").classes("text-xs opacity-60")

    def live() -> bool:
        d = state["data"]
        return bool(d) and not d["replay"] and market_utils.is_market_open()

    def draw():
        d = state["data"]
        if not d:
            return
        candles = d["candles"]
        if live():
            candles = with_ltp(candles, engine.chart_ltp(name, strike, state["opt"], d.get("ik")), state["tf"],
                               datetime.now(IST))
        rows = d["rows"]                                    # that option's support rows (Engine.chart_data)
        chart.options.clear()
        chart.options.update(chart_options(candles, d["bep"], rows, state["focus"] if state["opt"] == opt else None,
                                           meets() if meets else None))
        chart.update()
        day = "replay " + d["day"] if d["replay"] else "today"
        title.set_text(f"{name} {strike} {state['opt']} · {TF_CHOICES[state['tf']]} · {day}")
        line.set_text(summary(candles, d["bep"], state["opt"], strike)
                      + (" (calc)" if d.get("bep_src") == "calc" else ""))
        n = len(rows)
        note.set_text((f"Error: {d['err']} · " if d["err"] else "")
                      + f"{n} support row(s) on this option (▲ under the candle: green held, red failed"
                      + (", amber = the row you clicked" if state["focus"] and state["opt"] == opt else "")
                      + "; dashed = its fail level). "
                      + ("Blue diamonds = CE / PE meeting points of this strike (dashed line = the latest). " if meets else "")
                      + ("Live: the last candle follows the LTP; candles re-read every "
                         f"{config.CHART_REFRESH_SECONDS} s. " if live() else
                         "Replayed day. " if d["replay"] else "Market closed: last candles. ")
                      + "Scroll / pinch on the chart to zoom.")

    async def load(force=False):
        state["data"] = await engine.chart_data(name, strike, state["opt"], state["tf"], force=force)
        draw()

    async def changed(_=None):
        state["opt"], state["tf"] = opt_t.value, tf_t.value
        await load()

    opt_t.on_value_change(changed)
    tf_t.on_value_change(changed)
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
