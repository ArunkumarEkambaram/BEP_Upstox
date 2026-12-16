"""pnl_pages.py - the "P&L report" card on the Dashboard (decision 84): From / To date, order mode, summary tiles,
a per-day table, a per-trade table, CSV download. Read only; the figures come from pnl_report.py."""
from datetime import datetime, timedelta

from nicegui import run, ui

import market_utils
import pnl_report
from engine import HERE, engine

HOW_TO = [
    ("What it counts",
     "Closed options trades of the order mode you pick, from the From date to the To date (both days included), "
     "read from the app's daily orders files. A trade is counted on the day it closed (a Delivery position carried "
     "overnight counts on its exit day). Trades still open are not counted."),
    ("Mode",
     "Opens on Live. Live reads Upstox's own Trade P&L report, F&O only (options and futures), so it matches the "
     "Upstox app, including trades made outside this app; charges are Upstox's own. Today's trades may show only "
     "after Upstox settles the day. Sandbox / Dry run / All modes still read the app's own order files (estimated "
     "charges)."),
    ("Gross, charges, net",
     "Gross = exit − entry × units. Charges are an ESTIMATE (brokerage, STT, exchange, SEBI, GST, stamp; the table in "
     "tools/edge_check.py, not yet checked against a contract note). Net = gross − charges. Your Upstox contract "
     "note is the final word."),
    ("How to use",
     "1. Choose From and To (the same day = one day).\n2. Choose the mode.\n3. Press Show. The tiles sum the range; "
     "'Per day' and 'Per trade' show the detail.\n4. CSV downloads the day or trade table."),
]


def _fmt(v) -> str:
    return f"{'-' if v < 0 else ''}₹{abs(v):,.2f}"


def pnl_report_card():
    today = datetime.now(market_utils.IST).date()
    state = {"data": None}
    with ui.card().classes("w-full"), \
            ui.expansion("P&L report", icon="assessment", value=True).classes("w-full sec-title font-bold"):
        with ui.row().classes("w-full items-end gap-4"):
            d_from = ui.input("From", value=(today - timedelta(days=7)).isoformat()).props("dense type=date") \
                .classes("w-40")
            d_to = ui.input("To", value=today.isoformat()).props("dense type=date").classes("w-40")
            mode = ui.select(pnl_report.MODES, value="live", label="Mode").props("dense").classes("w-36")
            ui.button("Show", icon="search", on_click=lambda: show()).props("dense")
            ui.button("Reset", icon="restart_alt", on_click=lambda: reset()).props("dense outline")
            ui.space()
            ui.button("CSV · days", icon="download", on_click=lambda: download("days")).props("dense outline")
            ui.button("CSV · trades", icon="download", on_click=lambda: download("trades")).props("dense outline")

        with ui.expansion("How to use", icon="help_outline").classes("w-full"):
            for head, text in HOW_TO:
                ui.label(head).classes("text-sm font-bold")
                ui.label(text).classes("text-sm opacity-80 whitespace-pre-line")

        tiles = ui.row().classes("w-full gap-4")
        body = ui.column().classes("w-full gap-2")

    def tile(label, value, sub="", colour=""):
        with tiles, ui.card().classes("flex-1 min-w-[150px]"):
            ui.label(label).classes("stat-label")
            ui.label(value).classes(f"stat-value whitespace-nowrap {colour}")
            if sub:
                ui.label(sub).classes("text-xs opacity-60")

    def reset():
        """Back to the opening state: last 7 days, Live, no results."""
        d_from.set_value((today - timedelta(days=7)).isoformat())
        d_to.set_value(today.isoformat())
        mode.set_value("live")
        state["data"] = None
        tiles.clear()
        body.clear()

    async def show():
        f, t = (d_from.value or "").strip(), (d_to.value or "").strip()
        if not f or not t:
            ui.notify("Pick both dates", type="warning")
            return
        if mode.value == "live":
            # Live = Upstox's own Trade P&L report, F&O only (decision 85)
            try:
                data = await run.io_bound(pnl_report.build_upstox, engine.client, f, t)
            except Exception as e:
                ui.notify(f"Upstox P&L report: {e}", type="negative", multi_line=True)
                return
        else:
            data = pnl_report.build(HERE, f, t, mode.value)
        state["data"] = data
        s = data["summary"]
        tiles.clear()
        body.clear()
        colour = "text-green-6" if s["net"] >= 0 else "text-red-6"
        tile("Net P&L" if s.get("source") == "upstox" else "Net P&L (est.)", _fmt(s["net"]), f"{s['from']} to {s['to']} · {pnl_report.MODES[s['mode']]}", colour)
        tile("Gross P&L", _fmt(s["gross"]))
        tile("Charges" if s.get("source") == "upstox" else "Charges (est.)", _fmt(s["charges"]))
        tile("Trades", str(s["trades"]), f"{s['wins']} won ({s['win_rate']:.0%}) · {s['days']} day(s)")
        if s["best_day"]:
            tile("Best day", _fmt(s["best_day"]["net"]), s["best_day"]["date"])
            tile("Worst day", _fmt(s["worst_day"]["net"]), s["worst_day"]["date"])
        with body:
            if s.get("source") == "upstox":
                ui.label("Source: Upstox Trade P&L report · F&O only (options and futures) · charges are Upstox's own"
                         " (per day; per trade not given). Today's trades may appear only after Upstox settles the"
                         " day.").classes("text-xs opacity-70")
            for n in data.get("notes", []):
                ui.label(n).classes("text-xs text-orange-8")
            if s["open"]:
                ui.label(f"{s['open']} trade(s) still open, not counted.").classes("text-xs text-orange-8")
            if not data["trades"]:
                ui.label("No closed trades of this mode between these dates.").classes("opacity-70")
                return
            ui.label("Per day").classes("text-sm font-bold")
            ui.table(columns=[{"name": k, "label": lb, "field": k, "align": "left", "sortable": True}
                              for k, lb in pnl_report.DAY_COLUMNS],
                     rows=data["days"], row_key="date").props("dense flat").classes("w-full")
            ui.label("Per trade").classes("text-sm font-bold")
            ui.table(columns=[{"name": k, "label": lb, "field": k, "align": "left", "sortable": True}
                              for k, lb in pnl_report.TRADE_COLUMNS],
                     rows=[dict(r, _i=i) for i, r in enumerate(data["trades"])], row_key="_i") \
                .props("dense flat").classes("w-full")

    def download(which):
        data = state["data"]
        if not data or not data["trades"]:
            ui.notify("Press Show first (nothing to download yet)", type="warning")
            return
        s = data["summary"]
        rows, cols = (data["days"], pnl_report.DAY_COLUMNS) if which == "days" else \
            (data["trades"], pnl_report.TRADE_COLUMNS)
        ui.download(pnl_report.to_csv(rows, cols), f"pnl_{which}_{s['from']}_to_{s['to']}_{s['mode']}.csv")
