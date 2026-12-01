"""
bs_pages.py - the "Black-Scholes" nav group (read-only; no orders): Strike calculator and Option chain.

Live inputs come from Upstox through the engine's client (bs_market.snapshot: one option-chain call + one LTP call
for NIFTY and India VIX), every config.BS_REFRESH_SECONDS while a page is open and the market is open; outside
market hours the last prices are shown once. Every live input can be overridden for "what-if" checks (empty =
live). The math is in bs_calc.py.
"""
from datetime import datetime, timedelta
from math import exp

from nicegui import app, run, ui

import bs_calc as bs
import bs_market
import config
import export_utils
import gift_pages
import market_utils
import page_memory
import settings_store
from engine import engine

SIGMA_SOURCES = {"vix": "India VIX", "iv": "Option IV", "manual": "Manual"}
MODELS = {"bs": "Black-Scholes (spot)", "b76": "Black-76 (forward)"}
MODEL_SHORT = {"bs": "BS", "b76": "B76"}
TIMES = {"cal": "Calendar", "trade": "Trading"}


# ---------------------------------------------------------------------------------------------- formatting
def f2(v, sign=False):
    if v is None:
        return "--"
    if abs(v) < 0.005:
        v = 0.0                                           # no "-0.00"
    return f"{v:+,.2f}" if sign else f"{v:,.2f}"


def pct(v, digits=1):
    return "--" if v is None else f"{v * 100:.{digits}f}%"


def left_text(T):
    """Years -> '2 d 7 h' / '5 h 12 m'."""
    mins = int(round(T * 365 * 24 * 60))
    d, rem = divmod(mins, 24 * 60)
    h, m = divmod(rem, 60)
    return f"{d} d {h} h" if d else f"{h} h {m} m"


def now_ist():
    return datetime.now(market_utils.IST)


def trading_day(d) -> bool:
    """A date is a trading day: Monday-Friday and not in config.MARKET_HOLIDAYS."""
    return market_utils.is_trading_day(datetime.combine(d, bs.EXPIRY_TIME))


def trade_text(T):
    """Trading years -> '1.9 trading days' / '3 h 10 m trading'."""
    days = T * bs.TRADING_DAYS
    if days >= 1:
        return f"{days:.1f} trading days"
    mins = int(round(T * bs.TRADING_DAYS * bs.SESSION_MINUTES))
    return f"{mins // 60} h {mins % 60} m trading"


def time_text(T):
    """Years in the chosen time (Setup of the page): calendar '2 d 7 h' or trading '1.9 trading days'."""
    return trade_text(T) if config.BS_TIME == "trade" else left_text(T)


def theta_unit():
    return "trading day" if config.BS_TIME == "trade" else "calendar day"


def title(text, icon=None):
    with ui.row().classes("items-center gap-2"):
        if icon:
            ui.icon(icon).classes("text-xl text-blue-5")
        ui.label(text).classes("text-md font-bold")


def stat(label, value, sub=""):
    with ui.card().classes("flex-1 min-w-[150px] gap-0"):
        ui.label(label).classes("stat-label")
        ui.label(value).classes("text-xl font-bold whitespace-nowrap")
        if sub:
            ui.label(sub).classes("text-xs opacity-60")


def table(columns, rows, mark=False):
    """mark: cells starting with '●' (near BEP) are shown amber and bold."""
    cols = [{"name": c, "label": c, "field": c, "align": "right" if i else "left"} for i, c in enumerate(columns)]
    t = ui.table(columns=cols, rows=[dict(zip(columns, r)) for r in rows]).props("dense flat bordered") \
        .classes("w-full mono")
    if mark:
        t.add_slot("body-cell", '''
            <q-td :props="props" :class="String(props.value).startsWith('●') ? 'text-amber-5 text-weight-bold' : ''">
                {{ props.value }}</q-td>''')
    return t


def safe_draw(draw, box):
    """Draws a page body; a bad input (e.g. a half-typed number) shows a message instead of breaking the page."""
    try:
        draw(box)
    except (ValueError, ZeroDivisionError, OverflowError) as ex:
        box.clear()
        with box:
            ui.label(f"Cannot calculate with these inputs: {ex}").classes("text-orange-6")


def stale_reasons(st, strikes=None, ltp_override=None, now=None) -> list:
    """Why the page's numbers may not be trustworthy right now (empty list = fine):
    market closed; Upstox data older than BS_STALE_DATA_SEC in market hours; an option LTP below its intrinsic
    value by more than BS_STALE_INTRINSIC (strikes to check; skipped with a spot override); Black-76 forward more
    than BS_STALE_FWD_PTS from NIFTY. ltp_override = {"CE": x, "PE": y} typed on the page (those are skipped)."""
    now = now or now_ist()
    out = []
    t = now.replace(tzinfo=None)
    open_now = trading_day(t.date()) and bs.OPEN_TIME <= t.time() < bs.EXPIRY_TIME
    if not open_now:
        out.append("Market closed: these are the last session's prices, while time to expiry keeps running, so the "
                   "results are rough. Use the page between 09:15 and 15:30.")
    elif st.snap and now.timestamp() - st.snap.get("time", 0) > config.BS_STALE_DATA_SEC:
        age = int(now.timestamp() - st.snap.get("time", 0))
        out.append(f"Upstox data is {age} s old (it should refresh every {config.BS_REFRESH_SECONDS} s): press ↻ or "
                   "check the Upstox connection.")
    S = st.spot()
    if S and not st.spot_override:
        bad = []
        for k in strikes or []:
            rw = st.row(k) or {}
            for o in (bs.CE, bs.PE):
                if (ltp_override or {}).get(o):
                    continue
                ltp = (rw.get(o) or {}).get("ltp")
                intrinsic = (S - k) if o == bs.CE else (k - S)
                if ltp is not None and intrinsic > 0 and ltp < intrinsic - config.BS_STALE_INTRINSIC:
                    bad.append((k, o, ltp, intrinsic))
        for k, o, ltp, intr in bad[:3]:
            out.append(f"{k} {o} LTP ₹{ltp:,.2f} is below its intrinsic value ₹{intr:,.2f} (NIFTY {S:,.2f}): this "
                       "price is stale or does not match NIFTY.")
        if len(bad) > 3:
            out.append(f"... and {len(bad) - 3} more option(s) below their intrinsic value.")
    if config.BS_MODEL == "b76" and S:
        F, src = st.forward()
        if F and src == "option chain" and abs(F - S) > config.BS_STALE_FWD_PTS:
            out.append(f"Black-76 forward {F:,.2f} is {abs(F - S):,.0f} points {'below' if F < S else 'above'} NIFTY: "
                       "the option prices look stale. Black-Scholes (spot) is safer now.")
    return out


def stale_box(reasons):
    """Yellow warning box listing why the numbers may not be reliable (nothing when the list is empty)."""
    if not reasons:
        return
    with ui.card().classes("w-full bg-amber-1 text-black border border-amber-6"):
        with ui.row().classes("items-center gap-2"):
            ui.icon("warning").classes("text-xl text-amber-9")
            ui.label("Check before you trust these numbers").classes("font-bold")
        for txt in reasons:
            ui.label("• " + txt).classes("text-sm")


# ---------------------------------------------------------------------------------------------- shared state
class Inputs:
    """The page's inputs + the last Upstox snapshot; `resolve()` gives the numbers the math uses."""

    KEEP = ("expiry", "spot_override", "sigma_source", "sigma_manual", "points_manual")

    def __init__(self, mem=None):
        self.expiries = []
        self.expiry = None
        self.snap = None
        self.busy = False
        self.msg = ""
        self.spot_override = None
        self.sigma_source = "vix"
        self.sigma_manual = None                          # %: follows India VIX until "Manual" is chosen
        self.manual_box = None
        self.points_box = None                            # "Expected move (pts/day)"
        self.points_manual = None                         # points typed by the user (kept fixed; sigma follows spot)
        self.source_sel = None
        self.hv = None                                    # bs_market.hist_vols result
        self.hv_box = None
        self.redraw = None
        self._syncing = False
        self.mem = page_memory.store(mem) if mem else None   # inputs remembered until the app restarts
        for k in self.KEEP if self.mem else ():
            if k in self.mem:
                setattr(self, k, self.mem[k])

    def keep(self):
        if self.mem is not None:
            self.mem.update({k: getattr(self, k) for k in self.KEEP})

    def _set_box(self, box, value):
        if box is not None and box.value != value:
            self._syncing = True
            try:
                box.set_value(value)
            finally:
                self._syncing = False

    def sync_manual(self):
        """Manual vol % box: while the source is not Manual it shows today's India VIX and is greyed out; choosing
        Manual keeps that value and makes it editable. Editable too when VIX is missing (it is the fallback)."""
        vix, S = self.vix(), self.spot()
        if self.sigma_source != "manual":
            self.points_manual = None
        if self.sigma_source != "manual" and vix:
            self.sigma_manual = round(vix * 100, 2)
        elif self.sigma_source == "manual" and self.points_manual and S:
            self.sigma_manual = round(bs.points_to_sigma(self.points_manual, S) * 100, 2)   # points fixed, σ follows
        self._set_box(self.manual_box, self.sigma_manual)
        if self.points_box is not None:
            pts = self.points_manual or (round(bs.sigma_to_points(self.sigma_manual / 100.0, S))
                                         if self.sigma_manual and S else None)
            self._set_box(self.points_box, pts)
            yours = self.sigma_source == "manual" or not vix
            self.points_box.props(f'suffix="{"yours" if yours else "= VIX"}"')
            self.points_box.classes(remove="opacity-60" if yours else "", add="" if yours else "opacity-60")
        if self.manual_box is not None:
            if self.sigma_source == "manual" or not vix:
                self.manual_box.enable()
            else:
                self.manual_box.disable()

    def use_manual(self, sigma_pct=None, points=None):
        """Switch to Manual with this σ (%) or this daily move (points); updates the boxes and redraws."""
        self.points_manual = points
        if sigma_pct is not None:
            self.sigma_manual = round(sigma_pct, 2)
        self.sigma_source = "manual"
        self._set_box(self.source_sel, "manual")
        self.sync_manual()
        if self.redraw:
            self.redraw()

    def draw_hv(self):
        """HV 10 / 20 / 30 chips (click = use as Manual vol), with the daily move in points and India VIX."""
        if self.hv_box is None:
            return
        self.hv_box.clear()
        S, hv = self.spot(), self.hv or {}
        with self.hv_box:
            ui.label("NIFTY moved (historical vol):").classes("text-xs opacity-70")
            if hv.get("err"):
                ui.label(f"HV not loaded: {hv['err']}").classes("text-xs text-orange-6")
            elif not hv.get("hv"):
                ui.label("HV loads with the Upstox data.").classes("text-xs opacity-60")
            for n, sig in (hv.get("hv") or {}).items():
                if not sig:
                    continue
                txt = f"HV {n} {sig * 100:.1f}%" + (f" · {bs.sigma_to_points(sig, S):,.0f} pts/day" if S else "")
                ui.button(txt, on_click=lambda _e, v=sig: self.use_manual(sigma_pct=v * 100)) \
                    .props("dense outline no-caps size=sm").classes("text-xs") \
                    .tooltip(f"How much NIFTY actually moved over the last {n} trading days (close to close, "
                             f"× √252), up to the {hv.get('last')} close. Click to use it as Manual vol.")
            vix = self.vix()
            if vix:
                ui.label(f"India VIX {vix * 100:.1f}%" + (f" · {bs.sigma_to_points(vix, S):,.0f} pts/day" if S else "")
                         + " (expected)").classes("text-xs opacity-70")

    async def load_hv(self):
        if not engine.connected:
            return
        today = now_ist().strftime("%Y-%m-%d")
        if self.hv and self.hv.get("day") == today and not self.hv.get("err"):
            return
        data = await run.io_bound(bs_market.hist_vols, engine.client, today)
        self.hv = {**data, "day": today}

    async def load_expiries(self):
        if not engine.connected:
            return
        lst, err = await run.io_bound(bs_market.expiries, engine.client)
        if lst:
            self.expiries = lst
            if self.expiry not in lst:
                self.expiry = lst[0]
        elif err:
            self.msg = f"Expiries not loaded: {err}"

    async def refresh(self):
        """Fetch a new snapshot (skipped when not connected, no expiry, or a fetch is still running)."""
        if self.busy:
            return
        if not engine.connected:
            self.msg = "Not connected to Upstox (Setup): type Spot, LTPs and Volatility below for a what-if."
            return
        if not self.expiries:
            await self.load_expiries()
        if not self.expiry:
            return
        self.busy = True
        try:
            self.snap = await run.io_bound(bs_market.snapshot, engine.client, self.expiry)
            when = datetime.fromtimestamp(self.snap["time"], market_utils.IST).strftime("%H:%M:%S")
            closed = "" if market_utils.is_market_open() else " · market closed: last prices"
            self.sync_manual()
            await self.load_hv()
            self.draw_hv()
            errs = "; ".join(self.snap["errors"])
            self.msg = f"Upstox data at {when}{closed}" + (f" · {errs}" if errs else "")
        finally:
            self.busy = False

    def spot(self):
        if self.spot_override:
            return float(self.spot_override)
        live = (self.snap or {}).get("spot")
        return live or engine.ltp.get("NIFTY")

    def vix(self):
        return (self.snap or {}).get("vix")

    def row(self, strike):
        return ((self.snap or {}).get("rows") or {}).get(int(strike)) if strike else None

    def T_cal(self):
        """Calendar years to expiry 15:30."""
        if not self.expiry:
            return None
        try:
            return bs.years_to_expiry(now_ist(), self.expiry)
        except ValueError:
            return None

    def T_trade(self):
        """Trading years to expiry 15:30 (market minutes only)."""
        if not self.expiry:
            return None
        try:
            return bs.trading_years(now_ist(), self.expiry, trading_day)
        except ValueError:
            return None

    def T(self):
        """Time to expiry used by the math: calendar or trading, as chosen (config.BS_TIME)."""
        return self.T_trade() if config.BS_TIME == "trade" else self.T_cal()

    @staticmethod
    def year_days():
        return bs.TRADING_DAYS if config.BS_TIME == "trade" else 365

    def forward(self):
        """(forward, source): the forward the option chain prices in (put-call parity, the strikes nearest the
        live spot); with a spot override it keeps the same gap to the spot. Without chain LTPs: spot x e^(rT)."""
        S, Tc, r = self.spot(), self.T_cal(), self.r()
        if not S or not Tc:
            return None, None
        live = (self.snap or {}).get("spot") or engine.ltp.get("NIFTY")
        f_live = bs.implied_forward((self.snap or {}).get("rows"), live, Tc, r, config.BS_FORWARD_STRIKES) \
            if live else None
        if f_live:
            return S + (f_live - live), "option chain"
        return S * exp(r * Tc), "spot + interest"

    def S_model(self):
        """The spot the formulas get: the spot (Black-Scholes) or the forward's spot equivalent F x e^(-rT)
        (Black-76: the same prices as Black-76 on F)."""
        S = self.spot()
        if config.BS_MODEL != "b76" or not S:
            return S
        F, _ = self.forward()
        T = self.T()
        return bs.spot_equiv(F, T, self.r()) if F and T else S

    def fwd_text(self):
        F, src = self.forward()
        S = self.spot()
        if not F or not S:
            return ""
        return f"fwd {F:,.2f} ({F - S:+,.2f}, {src})"

    @staticmethod
    def r():
        return config.BS_RISK_FREE_PCT / 100.0

    def sigma(self, own_iv=None):
        """The volatility for fair prices / probabilities: India VIX, the option's own IV, or the manual value."""
        if self.sigma_source == "manual":
            return (self.sigma_manual or 0) / 100.0 or None
        if self.sigma_source == "iv" and own_iv:
            return own_iv
        return self.vix() or ((self.sigma_manual or 0) / 100.0 or None)


def common_controls(st: Inputs, redraw, with_spot=True):
    """Expiry, refresh, spot override, volatility source, risk-free rate. Returns the status label."""
    with ui.row().classes("w-full items-end gap-3"):
        exp_sel = ui.select(st.expiries or ([st.expiry] if st.expiry else []), value=st.expiry, label="Expiry",
                            new_value_mode="add-unique").classes("w-40")

        async def on_expiry(e):
            st.expiry = e.value
            await st.refresh()
            redraw()
        exp_sel.on_value_change(on_expiry)

        async def manual_refresh():
            await st.load_expiries()
            exp_sel.set_options(st.expiries or ([st.expiry] if st.expiry else []), value=st.expiry)
            await st.refresh()
            redraw()
        ui.button(icon="refresh", on_click=manual_refresh).props("dense flat").tooltip("Refresh from Upstox now")
        if with_spot:
            page_memory.mark_override(
                ui.number("Spot (empty = live)", value=st.spot_override, step=1, format="%.2f",
                          on_change=lambda e: (setattr(st, "spot_override", e.value), page_memory.mark_override(e.sender),
                                               st.sync_manual(), st.draw_hv(), redraw())).classes("w-40"))
        def set_source(e):
            st.sigma_source = e.value
            st.sync_manual()
            redraw()
        st.redraw = redraw
        st.source_sel = ui.select(SIGMA_SOURCES, value=st.sigma_source, label="Volatility for fair price",
                                  on_change=lambda e: None if st._syncing else set_source(e)).classes("w-48") \
            .tooltip("India VIX = the market's 30-day NIFTY volatility. Option IV = each option's own implied "
                     "volatility (fair price = LTP). Manual = your own σ in the box on the right (also used when "
                     "VIX is missing).")

        def set_manual(e):
            if st._syncing:
                return
            st.sigma_manual = e.value
            st.points_manual = None                       # typed σ: the points box follows it
            st.sync_manual()
            redraw()
        st.manual_box = ui.number("Manual vol %", value=st.sigma_manual, min=0.5, max=200, step=0.5,
                                  on_change=set_manual).classes("w-32") \
            .tooltip("Starts at today's India VIX and follows it (greyed out). Choose Manual under 'Volatility for "
                     "fair price' to type your own σ: Shiller's way to judge whether an option is cheap or dear.")

        def set_points(e):
            if st._syncing or not e.value or e.value <= 0:
                return
            st.use_manual(points=float(e.value))
        st.points_box = ui.number("Expected move (pts/day)", value=st.points_manual, min=1, max=5000, step=10, format="%.0f",
                                  on_change=set_points).classes("w-40") \
            .tooltip("Your expected NIFTY move in one trading day, in points (one standard deviation: about 2 days "
                     "in 3 stay inside it). Typing here switches to Manual: σ = points ÷ NIFTY × √252 (300 at "
                     "25,600 → 18.6 %). The points stay fixed; σ follows the spot. Shows India VIX in points "
                     "('= VIX') until you type. With Time = Calendar the '1σ move' card shows a bit less, as the "
                     "move is spread over calendar days.")
        st.sync_manual()

        def set_rate(e):
            if e.value is None or not 0 <= e.value <= 25:
                return
            config.BS_RISK_FREE_PCT = float(e.value)
            settings_store.save()
            redraw()
        ui.number("Risk-free rate %", value=config.BS_RISK_FREE_PCT, min=0, max=25, step=0.01, format="%.2f",
                  on_change=set_rate).classes("w-36").tooltip("91-day T-bill yield; saved for the next start")

        def set_cfg(key, value):
            setattr(config, key, value)
            settings_store.save()
            redraw()
        ui.select(MODELS, value=config.BS_MODEL, label="Model",
                  on_change=lambda e: set_cfg("BS_MODEL", e.value)).classes("w-48") \
            .tooltip("Black-Scholes = on the NIFTY spot, rate r, no dividends. Black-76 = on the forward the option "
                     "chain prices in (put-call parity: strike + CE − PE, the 3 strikes nearest the spot), so "
                     "interest and dividends are already inside. Saved for the next start.")
        ui.select(TIMES, value=config.BS_TIME, label="Time",
                  on_change=lambda e: set_cfg("BS_TIME", e.value)).classes("w-32") \
            .tooltip("Calendar = days / 365 (nights and weekends decay too). Trading = only market minutes count "
                     "(09:15–15:30 on trading days, 252 a year; holidays from config.MARKET_HOLIDAYS); theta is "
                     "then per trading day. Saved for the next start.")
    status = ui.label("").classes("text-xs opacity-70")
    st.hv_box = ui.row().classes("w-full items-center gap-2")
    st.draw_hv()
    return exp_sel, status


def start(st: Inputs, exp_sel, status, redraw):
    """First load, then refresh every BS_REFRESH_SECONDS while the page is open and the market is open."""
    async def first():
        await st.load_expiries()
        exp_sel.set_options(st.expiries or ([st.expiry] if st.expiry else []), value=st.expiry)
        await st.refresh()
        redraw()

    async def tick():
        if engine.connected and market_utils.is_market_open():
            await st.refresh()
            redraw()
        else:
            status.set_text(st.msg)
    ui.timer(0.1, first, once=True)
    ui.timer(config.BS_REFRESH_SECONDS, tick)


# ---------------------------------------------------------------------------------------------- Strike calculator
def clear_button(*stores):
    """'Clear inputs': forget this page's remembered inputs and show it fresh (live prices, no overrides)."""
    def go():
        for n in stores:
            page_memory.clear(n)
        ui.navigate.reload()
    return ui.button("Clear inputs", icon="restart_alt", on_click=go).props("dense flat no-caps size=sm") \
        .tooltip("Inputs on this page are remembered until the app restarts (shared by your browsers). This "
                 "resets them to live prices.")


def strike_page():
    st = Inputs("bs_strike")
    prefs = {"details_open": False, "advanced": False}
    try:
        prefs["details_open"] = bool(app.storage.user.get("bs_details_open", False))
        prefs["advanced"] = bool(app.storage.user.get("bs_advanced", False))
    except Exception:                                    # no browser storage (e.g. tests): closed
        pass

    def save_pref(key, value):
        prefs[key] = bool(value)
        try:
            app.storage.user["bs_" + key] = bool(value)
        except Exception:
            pass
    view = page_memory.store("bs_strike_view")             # strike, ce, pe, target: remembered until a restart
    for k in ("strike", "ce", "pe", "target"):
        view.setdefault(k, None)
    sent = gift_pages.take_target()                       # GIFT page's "Use as Target NIFTY"
    if sent:
        view["target"] = sent
    with ui.row().classes("w-full items-center justify-between"):
        ui.label("Black-Scholes — Strike calculator").classes("text-2xl font-bold")
        with ui.row().classes("items-center gap-3"):
            clear_button("bs_strike", "bs_strike_view")
            ui.label("Read-only: no orders from this page").classes("text-xs opacity-60")
    body = None

    def redraw():
        st.keep()
        status.set_text(st.msg)
        if body is not None:
            safe_draw(draw, body)

    exp_sel, status = common_controls(st, redraw)
    with ui.row().classes("w-full items-end gap-3"):
        ui.number("Strike (empty = ATM)", value=view["strike"], step=config.STRIKE_INTERVAL, format="%d",
                  on_change=lambda e: (view.update(strike=e.value), redraw())).classes("w-40")
        for leg in ("ce", "pe"):
            page_memory.mark_override(
                ui.number(f"{leg.upper()} LTP (empty = live)", value=view[leg], step=0.05, format="%.2f",
                          on_change=lambda e, leg=leg: (view.update({leg: e.value}), page_memory.mark_override(e.sender),
                                                        redraw())).classes("w-40"))
        ui.number("Target NIFTY", value=view["target"], step=config.STRIKE_INTERVAL, format="%.0f",
                  on_change=lambda e: (view.update(target=e.value), redraw())).classes("w-48") \
            .tooltip("A level you expect NIFTY to reach (e.g. a support / resistance). Shows the strike's CE / PE "
                     "value if it gets there at once, later today, on later days or at expiry, and your chance "
                     "and expected value if it ends there.")
    body = ui.column().classes("w-full gap-4")

    def draw(box):
        box.clear()
        with box:
            S, T, r = st.spot(), st.T(), st.r()
            if not S or not T:
                ui.label("Waiting for NIFTY spot and an expiry (connect on Setup, or type Spot and pick an "
                         "expiry date).").classes("opacity-70")
                return
            Sm, yd, ms = st.S_model(), st.year_days(), MODEL_SHORT[config.BS_MODEL]
            basis = Sm - S                                # Black-76: forward's spot equivalent - spot (else 0)
            K = int(view["strike"]) if view["strike"] else market_utils.nearest_strike(S)
            if not S * 0.5 <= K <= S * 1.5:                # a half-typed / wrong strike (e.g. 0, 25, 2565)
                ui.label(f"Strike {view['strike']:g} is too far from NIFTY {S:,.0f}: type a full strike such as "
                         f"{market_utils.nearest_strike(S)} (empty = ATM).").classes("text-orange-6")
                return
            stale_box(stale_reasons(st, [K], {"CE": view["ce"], "PE": view["pe"]}))
            row = st.row(K) or {"CE": {}, "PE": {}}
            ltp = {"CE": view["ce"] or row["CE"].get("ltp"), "PE": view["pe"] or row["PE"].get("ltp")}
            legs = {}
            for o in (bs.CE, bs.PE):
                iv = bs.implied_vol(ltp[o], Sm, K, T, r, o) if ltp[o] else None
                sig = st.sigma(iv)
                g = bs.greeks(Sm, K, T, r, sig, o, yd) if sig else None
                legs[o] = {"ltp": ltp[o], "iv": iv, "sigma": sig, "g": g, "up": row[o],
                           "fair": bs.price(Sm, K, T, r, sig, o) if sig else None}
            idx_sig = st.sigma(None) if st.sigma_source != "iv" else \
                (legs["CE"]["iv"] or legs["PE"]["iv"] or st.vix())
            if not idx_sig:
                ui.label("No volatility: India VIX not loaded; choose Manual.").classes("text-orange-6")
                return
            sd = bs.one_sd_points(S, T, idx_sig)

            def fair_sub(leg):
                if leg["ltp"] is None or leg["fair"] is None:
                    return "LTP --"
                return f"LTP {f2(leg['ltp'])} ({f2(leg['ltp'] - leg['fair'], True)})"
            with ui.row().classes("w-full gap-3"):
                stat("NIFTY spot", f2(S), ("override" if st.spot_override else "live") + f" · VIX {pct(st.vix(), 2)}"
                     + f" · {st.fwd_text()}")
                stat("Strike", f"{K}", ("ATM" if K == market_utils.nearest_strike(S) else f"{K - S:+,.0f} vs spot")
                     + f" · {left_text(st.T_cal())} · {trade_text(st.T_trade())} to expiry")
                stat("CE fair price", f2(legs["CE"]["fair"]), fair_sub(legs["CE"]))
                stat("PE fair price", f2(legs["PE"]["fair"]), fair_sub(legs["PE"]))
                stat("1σ move by expiry", f"±{sd:,.0f} pts",
                     f"vol {pct(idx_sig, 2)} ({SIGMA_SOURCES[st.sigma_source]}) · r {config.BS_RISK_FREE_PCT:.2f}% · "
                     f"{MODELS[config.BS_MODEL]}, {TIMES[config.BS_TIME].lower()} time")

            # ---- beginner view: what if NIFTY goes to X? + time decay
            simple_view(S, K, T, r, legs, view, st.expiry, basis)
            adv = ui.switch("Show advanced details (Greeks, scenarios, your view)", value=prefs["advanced"])
            adv.on_value_change(lambda e: (save_pref("advanced", e.value), redraw()))
            if not prefs["advanced"]:
                return
            if True:                                          # advanced (hidden by default)
                # ---- CE / PE side by side (collapsible; closed by default, remembered in this browser)
                with ui.card().classes("w-full"):
                    details = ui.expansion(f"NIFTY {K} CE / PE details", icon="functions", value=prefs["details_open"]) \
                        .classes("w-full").props('dense header-class="font-bold"')
                    details.on_value_change(lambda e: save_pref("details_open", e.value))
                with details:
                    ce, pe = legs["CE"], legs["PE"]

                    def both(fn):
                        return [fn(ce), fn(pe)]

                    def g(leg, key):
                        return leg["g"][key] if leg["g"] else None

                    def up(leg, key):
                        return leg["up"].get(key) if leg["up"] else None
                    rows = [
                        ["LTP", *both(lambda l: f2(l["ltp"]))],
                        [f"Fair price ({ms})", *both(lambda l: f2(l["fair"]))],
                        ["LTP − fair", *both(lambda l: f2(l["ltp"] - l["fair"], True)
                                             if l["ltp"] is not None and l["fair"] is not None else "--")],
                        ["Implied vol (from LTP)", *both(lambda l: pct(l["iv"], 2))],
                        ["Implied vol (Upstox)", *both(lambda l: pct(up(l, "iv"), 2))],
                        ["Vol used", *both(lambda l: pct(l["sigma"], 2))],
                        ["d1", *both(lambda l: f"{g(l, 'd1'):+.3f}" if l["g"] else "--")],
                        ["d2", *both(lambda l: f"{g(l, 'd2'):+.3f}" if l["g"] else "--")],
                        ["Chance in the money", *both(lambda l: pct(g(l, "prob_itm")))],
                        ["Break-even at expiry", *both(lambda l: f2(bs.breakeven(K, l["ltp"], "CE" if l is ce else "PE"))
                                                      if l["ltp"] else "--")],
                        ["Chance of profit (buyer)", *both(lambda l: pct(bs.chance_of_profit(
                            Sm, K, l["ltp"], T, r, l["sigma"], "CE" if l is ce else "PE")) if l["ltp"] and l["sigma"]
                            else "--")],
                        ["Upstox chance of profit", *both(lambda l: pct(up(l, "pop")))],
                        [f"Delta ({ms} / Upstox)", *both(lambda l: f"{f2(g(l, 'delta'))} / {f2(up(l, 'delta'))}")],
                        ["Gamma", *both(lambda l: f"{g(l, 'gamma'):.5f}" if l["g"] else "--")],
                        [f"Theta ₹/{theta_unit()} ({ms} / Upstox)", *both(lambda l: f"{f2(g(l, 'theta'))} / {f2(up(l, 'theta'))}")],
                        [f"Vega ₹ per 1% ({ms} / Upstox)", *both(lambda l: f"{f2(g(l, 'vega'))} / {f2(up(l, 'vega'))}")],
                    ]
                    table(["", f"{K} CE", f"{K} PE"], rows)
                    ui.label("Chance in the money = N(d2) for CE, N(−d2) for PE (risk-neutral: the market's odds, "
                             f"not a forecast). Delta CE = N(d1). Theta per {theta_unit()}. "
                             + ("Black-76: priced on the forward (its spot equivalent F·e^(−rT)); delta is per point "
                                "of NIFTY with the forward–spot gap held." if config.BS_MODEL == "b76" else "")) \
                        .classes("text-xs opacity-60")

                # ---- target move: the strike's value if NIFTY reaches the target, by when
                if view["target"]:
                    target_card(S, float(view["target"]), K, T, r, legs, st.expiry, basis)

                # ---- your view
                if view["target"]:
                    Y = float(view["target"])
                    with ui.card().classes("w-full"):
                        title(f"Your view: NIFTY ends near {Y:,.0f} ({Y - S:+,.0f} pts)", "insights")
                        rows = []
                        for o in (bs.CE, bs.PE):
                            leg = legs[o]
                            if not leg["ltp"] or not leg["sigma"]:
                                rows.append([f"{K} {o}", "--", "--", "--", "--", "--"])
                                continue
                            mine = bs.view_stats(Y, S, K, leg["ltp"], T, leg["sigma"], o)
                            mkt = bs.chance_of_profit(Sm, K, leg["ltp"], T, r, leg["sigma"], o)
                            rows.append([f"{K} {o}", pct(mkt), pct(mine["prob_profit"]), f2(leg["ltp"]), f2(mine["ev"]),
                                         f2(mine["edge"], True)])
                        table(["Option", "Market: chance of profit", "Your view: chance of profit", "Price paid",
                               "Your expected value at expiry", "Expected gain per unit"], rows)
                        ui.label("Same uncertainty (vol used), centre moved to your level. Positive gain = cheap for "
                                 "your view (buy); negative = expensive (selling fits better). Only an edge if your "
                                 "view is better than the market's.").classes("text-xs opacity-60")

                # ---- scenarios
                step = max(config.STRIKE_INTERVAL, round(sd / 2 / config.STRIKE_INTERVAL) * config.STRIKE_INTERVAL)
                base = market_utils.nearest_strike(S)
                spots = [base + k * step for k in (3, 2, 1, 0, -1, -2, -3)]
                times = [T, T * 2 / 3, T / 3, 0.0]
                heads = ["now"] + [time_text(t) + " left" for t in times[1:3]] + ["at expiry"]
                with ui.row().classes("w-full gap-4"):
                    for o in (bs.CE, bs.PE):
                        sig = legs[o]["sigma"]
                        if not sig:
                            continue
                        grid = [[bs.price(sp + basis * t / T, K, t, r, sig, o) for t in times] for sp in spots]
                        with ui.card().classes("flex-1 min-w-[420px]"):
                            title(f"{K} {o}: price if NIFTY is at … (vol {pct(sig, 1)} held)", "grid_on")
                            table(["NIFTY"] + heads,
                                  [[f"{s:,}" + (" ← ATM" if s == base else "")] + [f2(v) for v in vals]
                                   for s, vals in zip(spots, grid)])

    start(st, exp_sel, status, redraw)


def _years_between(now, when, T):
    """Time from now to `when` in the page's time (calendar or trading), never more than T."""
    if config.BS_TIME == "trade":
        y = bs.trading_minutes(now, when, trading_day) / (bs.TRADING_DAYS * bs.SESSION_MINUTES)
    else:
        y = (when - now).total_seconds() / bs.YEAR_SECONDS
    return max(0.0, min(y, T))


def _by_time(now, years):
    """The moment `years` (page time) after now, pulled back into market hours."""
    t = bs.add_trading_years(now, years, trading_day) if config.BS_TIME == "trade" \
        else now + timedelta(seconds=years * bs.YEAR_SECONDS)
    return bs.last_market_time(t, trading_day)


def _when_text(label, when, now):
    clock = when.strftime("%H:%M") if when.date() == now.date() else when.strftime("%a %d %b %H:%M")
    nice = {"At once": "Right now", "At the open": "At the next open", "Today's close": "At today's close",
            "At expiry": "At expiry"}.get(label)
    if nice:
        return f"{nice} ({clock})"
    if label.startswith(("In ", "Open + ")):
        return label.replace("Open + ", "Open + ") + f" ({clock})"
    return label.replace(" close", f" close ({clock})") if "close" in label else f"{label} ({clock})"


def _money(v):
    return f"{'+' if v >= 0 else '−'}₹{abs(v):,.0f}"


def simple_view(S, K, T, r, legs, view, expiry, basis):
    """Beginner view: 'What if NIFTY goes to X?' (price and profit / loss per lot by when it gets there) and
    'Time decay' (what the option loses if NIFTY does not move). Each option is priced from its own LTP (its
    implied volatility), so 'Right now' starts from today's real price."""
    now = now_ist().replace(tzinfo=None)
    lot = int(config.INDEXES.get("NIFTY", {}).get("lot_size", 1) or 1)
    sig = {o: legs[o]["iv"] or legs[o]["sigma"] for o in (bs.CE, bs.PE)}
    base = {o: legs[o]["ltp"] if legs[o]["ltp"] else (bs.price(S + basis, K, T, r, sig[o], o) if sig[o] else None)
            for o in (bs.CE, bs.PE)}
    if not all(sig.values()):
        ui.label("Waiting for the CE / PE prices (connect on Setup, or type the LTPs above).").classes("opacity-70")
        return
    unit = "trading day" if config.BS_TIME == "trade" else "day"
    points = bs.timeline_points(now, expiry, trading_day)

    def cell(price, o):
        pl = (price - base[o]) * lot
        colour = "text-green-5" if pl > 0.5 else "text-red-5" if pl < -0.5 else "opacity-70"
        with ui.column().classes("gap-0 items-end"):
            ui.label(f"₹{price:,.2f}").classes("font-bold")
            ui.label(f"{_money(pl)} per lot").classes(f"text-xs {colour}")

    def table_rows(target):
        cols = ["When NIFTY gets there", f"{K} CE", f"{K} PE"]
        with ui.grid(columns=3).classes("w-full max-w-3xl gap-x-8 gap-y-1 items-center"):
            for c in cols:
                ui.label(c).classes("text-xs opacity-60 font-bold" + ("" if c == cols[0] else " text-right"))
            for label, when in points:
                dt = _years_between(now, when, T)
                ui.label(_when_text(label, when, now)).classes("text-sm")
                for o in (bs.CE, bs.PE):
                    cell(bs.target_row(S, target, K, T, dt, r, sig[o], o, basis)["price"], o)

    # ---- 1. What if NIFTY goes to ...?
    Y = float(view["target"]) if view["target"] else None
    with ui.card().classes("w-full"):
        if not Y:
            title("What if NIFTY goes to …?", "help_outline")
            ui.label("Type a Target NIFTY above (the level you think NIFTY is heading to). This card then shows what "
                     f"the {K} CE and PE would be worth if NIFTY gets there now, in 30 minutes, later today, on later "
                     "days or at expiry - and your profit or loss per lot.").classes("text-sm opacity-80")
        else:
            move = Y - S
            up = move >= 0
            title(f"What if NIFTY goes to {Y:,.0f}?  ({move:+,.0f} points from {S:,.0f})", "flag")
            ui.label(("NIFTY going UP helps the CE and hurts the PE." if up else
                      "NIFTY going DOWN helps the PE and hurts the CE")
                     + f" Profit / loss is per lot ({lot} units), compared with buying now at the LTP "
                     f"(CE ₹{base['CE']:,.2f}, PE ₹{base['PE']:,.2f}).").classes("text-sm opacity-80")
            table_rows(Y)
            win = bs.CE if up else bs.PE
            w = bs.must_reach_within(S + 0.0, Y, K, T, r, sig[win], win, basis)
            if w is None:
                txt, cls = (f"✗ The {K} {win} would LOSE money even if NIFTY reached {Y:,.0f} right now "
                            f"(the move is too small for its price)."), "text-red-5"
            elif w >= T:
                txt, cls = f"✓ The {K} {win} is still in profit even if NIFTY reaches {Y:,.0f} only at expiry.", \
                    "text-green-5"
            else:
                by = _by_time(now, w)
                if by < bs.next_open(now, trading_day):
                    txt, cls = (f"⏱ Time decay before the next open already eats the gain: the {K} {win} makes "
                                f"money only if NIFTY OPENS at or beyond {Y:,.0f}."), "text-amber-5"
                else:
                    txt, cls = (f"⏱ The {K} {win} makes money only if NIFTY reaches {Y:,.0f} before "
                                f"{by.strftime('%a %d %b %H:%M')}. After that, time decay eats more than the move "
                                f"gives."), "text-amber-5"
            ui.label(txt).classes(f"text-md font-bold {cls}")

    # ---- 2. Time decay: if NIFTY does not move
    with ui.card().classes("w-full"):
        title(f"Time decay: what the options lose if NIFTY stays at {S:,.0f}", "hourglass_bottom")
        with ui.grid(columns=3).classes("w-full max-w-3xl gap-x-8 gap-y-1 items-center"):
            for c in ("If NIFTY doesn't move …", f"{K} CE", f"{K} PE"):
                ui.label(c).classes("text-xs opacity-60 font-bold" + ("" if c.startswith("If") else " text-right"))
            for label, when in points:
                if label.startswith(("In ", "Open + ")):
                    continue                               # keep it short: now, closes, expiry
                dt = _years_between(now, when, T)
                ui.label(_when_text(label, when, now)).classes("text-sm")
                for o in (bs.CE, bs.PE):
                    cell(bs.target_row(S, S, K, T, dt, r, sig[o], o, basis)["price"], o)
        for o in (bs.CE, bs.PE):
            g = bs.greeks(S + basis, K, T, r, sig[o], o, st_year_days())
            ui.label(f"{K} {o}: each 1-point NIFTY move changes it by about ₹{abs(g['delta']):.2f} "
                     f"(₹{abs(g['delta']) * lot:,.0f} per lot, {'up' if o == bs.CE else 'down'} with NIFTY "
                     f"{'up' if o == bs.CE else 'down'}) · time decay about ₹{abs(g['theta']):,.2f} per {unit} "
                     f"(₹{abs(g['theta']) * lot:,.0f} per lot)").classes("text-sm")
        ui.label("Why the price falls while you wait: part of an option's price is 'time value' - the chance NIFTY "
                 "still moves before expiry. Every minute that passes, that chance shrinks, so the option loses "
                 "value even if NIFTY stands still. It speeds up near expiry. Priced from each option's own LTP; "
                 "real prices also move with the market's mood (volatility), so treat these as estimates.") \
            .classes("text-xs opacity-60")


def st_year_days():
    return bs.TRADING_DAYS if config.BS_TIME == "trade" else 365


def target_card(S, Y, K, T, r, legs, expiry, basis=0.0):
    """"If NIFTY reaches Y": CE / PE price at each point in time (move + decay), and how long the gaining side
    can wait before decay wipes out the move's gain. Vol held at each leg's vol used. T and the waits are in the
    chosen time (calendar or trading); basis = Black-76 forward gap (spot equivalent - spot)."""
    now = now_ist().replace(tzinfo=None)
    trading = trading_day
    trade = config.BS_TIME == "trade"
    points = bs.timeline_points(now, expiry, trading)
    with ui.card().classes("w-full"):
        title(f"Target NIFTY {Y:,.0f} ({Y - S:+,.0f} pts from {S:,.0f}): {K} CE / PE if it gets there …", "flag")
        sig = {o: legs[o]["sigma"] for o in (bs.CE, bs.PE)}
        if not all(sig.values()):
            ui.label("No volatility for one of the legs.").classes("text-orange-6")
            return
        now_px = {o: bs.price(S + basis, K, T, r, sig[o], o) for o in sig}
        rows = [["Now (NIFTY " + f"{S:,.0f})", f2(now_px["CE"]), "", f2(now_px["PE"]), ""]]

        def cell(t):
            return f"{t['change']:+,.2f}  (move {t['move']:+,.2f}, decay {t['decay']:+,.2f})"
        for label, when in points:
            dt = min(bs.trading_minutes(now, when, trading) / (bs.TRADING_DAYS * bs.SESSION_MINUTES) if trade
                     else (when - now).total_seconds() / bs.YEAR_SECONDS, T)
            clock = when.strftime("%H:%M") if when.date() == now.date() else when.strftime("%a %d %b %H:%M")
            tr = {o: bs.target_row(S, Y, K, T, dt, r, sig[o], o, basis) for o in sig}
            rows.append([f"{label} ({clock})" if label.startswith(("At once", "At the open", "In ", "Open +"))
                         else label,
                         f2(tr["CE"]["price"]), cell(tr["CE"]), f2(tr["PE"]["price"]), cell(tr["PE"])])
        table(["NIFTY reaches the target …", f"{K} CE", "CE change", f"{K} PE", "PE change"], rows)
        for o in (bs.CE, bs.PE):
            w = bs.must_reach_within(S, Y, K, T, r, sig[o], o, basis)
            if w is None:
                txt, cls = f"{K} {o}: loses even if NIFTY reaches {Y:,.0f} at once; the later, the bigger the loss.", \
                    "text-red-5"
            elif w >= T:
                txt, cls = f"{K} {o}: still worth more than now even if NIFTY reaches {Y:,.0f} only at expiry.", \
                    "text-green-5"
            else:
                by = bs.last_market_time(bs.add_trading_years(now, w, trading) if trade
                                         else now + timedelta(seconds=w * bs.YEAR_SECONDS), trading)
                if by < bs.next_open(now, trading):
                    txt, cls = (f"{K} {o}: decay overtakes the move before the market even opens: it gains only if "
                                f"NIFTY opens at or beyond {Y:,.0f}."), "text-orange-5"
                else:
                    txt, cls = (f"{K} {o}: gains only if NIFTY reaches {Y:,.0f} by {by.strftime('%a %d %b %H:%M')} "
                                f"(market time); after that, decay eats more than the move gives."), "text-green-5"
            ui.label(txt).classes(f"text-sm {cls}")
        ui.label("Change = move (the jump if NIFTY got there at once) + decay (time value lost while waiting). Prices "
                 "at each leg's vol used (India VIX by default; choose Option IV to start from the LTP). "
                 + ("Trading time: only market minutes decay. " if trade else
                    "Calendar time: nights and weekends decay too. ")
                 + "On sharp falls IV usually rises (puts most), so real PE "
                 "prices often beat these.").classes("text-xs opacity-60")


# ---------------------------------------------------------------------------------------------- Option chain
def _r(v, digits=2):
    return None if v is None else round(v, digits)


def _frac(v):
    """Percent number back to a fraction for pct() (None stays None)."""
    return None if v is None else v / 100.0


CHAIN_LEG_FIELDS = ("LTP", "fair", "IV (BS) %", "IV Upstox %", "delta", "ITM %", "vol used %",
                    "at target Rs/lot", "decay Rs/lot/day", "price at target", "at target - BEP", "NIFTY at BEP",
                    "near BEP")
NEAR_BEP_PTS = 10          # option points: price at target within +- this of the BEP
NEAR_NIFTY_PTS = 10        # NIFTY points: the level where it reaches its BEP within +- this of the target


def lot_size():
    return int(config.INDEXES.get("NIFTY", {}).get("lot_size", 1) or 1)


def chain_data(st, n, target=None, beps=None, near_pts=NEAR_BEP_PTS, near_nifty=NEAR_NIFTY_PTS):
    """The option chain as plain numbers (one dict per strike, ATM +- n strikes) from the last snapshot; the
    table and the CSV both use it. Empty when there is no spot / time / snapshot.
    Like the Strike calculator's beginner view, each option is priced from its own LTP (its IV; the vol used
    when there is no LTP): 'at target' = profit / loss per lot if NIFTY reaches `target` at once, vs buying at
    the LTP; 'decay' = theta per lot (per calendar or trading day, the Time setting).
    beps {strike: BEP}: 'price at target' (the option's price if NIFTY reaches the target at once), its gap to
    the BEP, 'NIFTY at BEP' (the NIFTY level where it would trade at its BEP) and 'near BEP' ("Y" when the price
    at target is within near_pts of the BEP or NIFTY at BEP within near_nifty of the target)."""
    S, T, r = st.spot(), st.T(), st.r()
    if not S or not T or not st.snap:
        return []
    Sm, yd = st.S_model(), st.year_days()
    basis, lot = Sm - S, lot_size()
    atm = market_utils.nearest_strike(S)
    out = []
    for k in range(atm - n * config.STRIKE_INTERVAL, atm + (n + 1) * config.STRIKE_INTERVAL, config.STRIKE_INTERVAL):
        rw = st.row(k)
        if not rw:
            continue
        bep_k = (beps or {}).get(k)
        d = {"Strike": k, "ATM": "Y" if k == atm else "", "BEP": _r(bep_k)}
        for o in (bs.CE, bs.PE):
            ltp = rw[o].get("ltp")
            iv = bs.implied_vol(ltp, Sm, k, T, r, o) if ltp else None
            sig = st.sigma(iv)
            g = bs.greeks(Sm, k, T, r, sig, o, yd) if sig else None
            up_iv = rw[o].get("iv")
            own = iv or sig                              # priced from its own LTP (as the beginner view)
            tgt = dec = at_px = lvl = None
            if own:
                base = ltp if ltp else bs.price(Sm, k, T, r, own, o)
                if target and (iv or not ltp):         # an LTP whose IV can't be solved (below intrinsic): "--"
                    at_px = bs.target_row(S, float(target), k, T, 0.0, r, own, o, basis)["price"]
                    tgt = (at_px - base) * lot
                dec = bs.greeks(Sm, k, T, r, own, o, yd)["theta"] * lot
                if bep_k and (iv or not ltp):
                    lvl = bs.level_for_price(S, bep_k, k, T, r, own, o, basis)
            gap = at_px - bep_k if at_px is not None and bep_k else None
            near = target and ((gap is not None and abs(gap) <= near_pts)
                               or (lvl is not None and abs(lvl - float(target)) <= near_nifty))
            d.update({f"{o} price at target": _r(at_px), f"{o} at target - BEP": _r(gap),
                      f"{o} NIFTY at BEP": _r(lvl, 0), f"{o} near BEP": "Y" if near else "",f"{o} at target Rs/lot": _r(tgt, 0), f"{o} decay Rs/lot/day": _r(dec, 0),
                      f"{o} LTP": _r(ltp), f"{o} fair": _r(bs.price(Sm, k, T, r, sig, o)) if sig else None,
                      f"{o} IV (BS) %": _r(iv * 100) if iv else None,
                      f"{o} IV Upstox %": _r(up_iv * 100) if up_iv else None,
                      f"{o} delta": _r(g["delta"], 4) if g else None,
                      f"{o} ITM %": _r(g["prob_itm"] * 100) if g else None,
                      f"{o} vol used %": _r(sig * 100) if sig else None})
        out.append(d)
    return out


def chain_csv(st, n, when=None, target=None, beps=None, near_pts=NEAR_BEP_PTS, near_nifty=NEAR_NIFTY_PTS):
    """CSV bytes of chain_data plus the inputs on every row (saved time, expiry, spot, forward, VIX, vol source,
    rate, model, time, target NIFTY)."""
    when = when or now_ist()
    vix = st.vix()
    fwd, _ = st.forward()
    ctx = {"Saved at": when.strftime("%Y-%m-%d %H:%M:%S"), "Expiry": st.expiry, "NIFTY spot": _r(st.spot()),
           "Forward": _r(fwd), "India VIX %": _r(vix * 100) if vix else None,
           "Vol source": SIGMA_SOURCES[st.sigma_source], "Rate %": config.BS_RISK_FREE_PCT,
           "Model": MODELS[config.BS_MODEL], "Time": TIMES[config.BS_TIME],
           "Target NIFTY": _r(float(target)) if target else None}
    rows = [{**ctx, **d} for d in chain_data(st, n, target, beps, near_pts, near_nifty)]
    keys = (list(ctx) + ["Strike", "ATM", "BEP"]
            + [f"{o} {f}" for o in (bs.CE, bs.PE) for f in CHAIN_LEG_FIELDS])
    return export_utils.build_csv([{k: ("" if v is None else v) for k, v in r.items()} for r in rows],
                                  [(k, k) for k in keys])


def chain_csv_name(expiry, when=None):
    return f"bs_option_chain_{expiry}_{(when or now_ist()).strftime('%Y-%m-%d_%H%M')}.csv"


def bep_cells(d, o, tgt):
    """The table cells of one leg: [NIFTY at BEP, vs BEP at the target]; '●' marks a near one."""
    dot = "● " if d[f"{o} near BEP"] else ""
    lvl, gap = d[f"{o} NIFTY at BEP"], d[f"{o} at target - BEP"]
    cells = [(dot if lvl is not None else "") + (f"{lvl:,.0f}" if lvl is not None else "--")]
    if tgt:
        cells.append((dot if gap is not None else "") + (f"{gap:+.2f}" if gap is not None else "--"))
    return cells


def near_card(data, tgt, bep_ok, mon, bmap, src):
    """Summary above the chain: which CE / PE trade near their BEP if NIFTY reaches the Target NIFTY."""
    if not tgt:
        return
    with ui.card().classes("w-full gap-1"):
        title(f"Near BEP if NIFTY reaches {float(tgt):,.0f}", "my_location")
        if not bep_ok:
            ui.label(f"BEPs belong to the BEP Support board's expiry ({getattr(mon, 'expiry', None) or '--'}): "
                     "choose that expiry to compare.").classes("text-sm text-orange-6")
            return
        if not bmap:
            ui.label("Loading BEPs …").classes("text-sm opacity-70")
            return
        hits = []
        for d in data:
            for o in (bs.CE, bs.PE):
                if d[f"{o} near BEP"]:
                    lvl = d[f"{o} NIFTY at BEP"]
                    hits.append((abs(lvl - float(tgt)) if lvl is not None else 1e9, d, o))
        if not hits:
            ui.label("None of these strikes would trade near its BEP there (see NIFTY at BEP in the table).") \
                .classes("text-sm opacity-70")
        for _, d, o in sorted(hits, key=lambda h: h[0]):
            k, lvl = d["Strike"], d[f"{o} NIFTY at BEP"]
            est, gap = d[f"{o} price at target"], d[f"{o} at target - BEP"]
            parts = [f"{k}{o}: est {f2(est)} vs BEP {f2(d['BEP'])}" + (f" ({gap:+.2f})" if gap is not None else "")]
            if lvl is not None:
                parts.append(f"reaches its BEP at NIFTY ≈ {lvl:,.0f} ({lvl - float(tgt):+,.0f} from the target)")
            if src.get(k) == "calc":
                parts.append("BEP calculated")
            ui.label(" · ".join(parts)).classes("text-sm text-amber-5 font-medium")
        ui.label("Priced as if NIFTY got there now, from each option's own IV; waiting costs decay (lower prices), "
                 "and on fast falls PE IV usually rises (higher PE prices).").classes("text-xs opacity-60")


def chain_page():
    st = Inputs("bs_chain")
    opts = page_memory.store("bs_chain_view")             # strikes each side, target: remembered until a restart
    opts.setdefault("n", config.BS_STRIKES_EACH_SIDE)
    opts.setdefault("target", None)
    opts.setdefault("near_pts", NEAR_BEP_PTS)
    opts.setdefault("near_nifty", NEAR_NIFTY_PTS)
    sent = gift_pages.take_target("chain")               # GIFT page's "Check BEPs at this level"
    if sent:
        opts["target"] = sent
    beps = {"expiry": None, "map": {}, "src": {}, "busy": False}

    async def load_beps():
        """BEP per chain strike (uploaded CSV, else calculated and cached for the day; bep.get_bep), only for the
        expiry the BEP Support board uses: a BEP belongs to that expiry."""
        mon = engine.monitors.get("NIFTY")
        S = st.spot()
        if beps["busy"] or not mon or not S or not engine.connected or st.expiry != mon.expiry:
            return
        if beps["expiry"] != st.expiry:
            beps.update(expiry=st.expiry, map={}, src={})
        atm = market_utils.nearest_strike(S)
        want = [atm + i * config.STRIKE_INTERVAL for i in range(-opts["n"], opts["n"] + 1)]
        todo = [k for k in want if k not in beps["map"]]
        if not todo:
            return
        beps["busy"] = True
        try:
            for k in todo:
                try:
                    v, src = await run.io_bound(mon.get_bep, engine.client, k)
                except Exception:
                    v, src = None, None
                beps["map"][k], beps["src"][k] = (float(v) if v is not None else None), src
        finally:
            beps["busy"] = False
        redraw()
    with ui.row().classes("w-full items-center justify-between"):
        ui.label("Black-Scholes — Option chain").classes("text-2xl font-bold")
        with ui.row().classes("items-center gap-3"):
            clear_button("bs_chain", "bs_chain_view")
            ui.label("Read-only: no orders from this page").classes("text-xs opacity-60")
    body = None

    def redraw():
        st.keep()
        status.set_text(st.msg)
        if body is not None:
            safe_draw(draw, body)

    exp_sel, status = common_controls(st, redraw)
    with ui.row().classes("w-full items-end gap-3"):
        ui.number("Strikes each side of ATM", value=opts["n"], min=1, max=20, step=1, format="%d",
                  on_change=lambda e: (opts.update(n=int(e.value or 5)), redraw())).classes("w-48")
        ui.number("Target NIFTY", value=opts["target"], step=config.STRIKE_INTERVAL, format="%.0f",
                  on_change=lambda e: (opts.update(target=e.value or None), redraw())).classes("w-48") \
            .tooltip("A level you expect NIFTY to reach. The 'At target ₹/lot' columns show each option's profit / "
                     "loss per lot if NIFTY gets there right now (vs buying at the LTP). For later times see the "
                     "Strike calculator.")
        ui.number("Near BEP ± (option pts)", value=opts["near_pts"], min=0, step=1, format="%g",
                  on_change=lambda e: (opts.update(near_pts=float(e.value or 0)), redraw())).classes("w-44") \
            .tooltip("Highlight an option whose price at the Target NIFTY is within this many points of its BEP.")
        ui.number("NIFTY near target ± (pts)", value=opts["near_nifty"], min=0, step=5, format="%g",
                  on_change=lambda e: (opts.update(near_nifty=float(e.value or 0)), redraw())).classes("w-44") \
            .tooltip("Highlight an option whose 'NIFTY at BEP' (the NIFTY level where it would trade at its BEP) is "
                     "within this many NIFTY points of the Target NIFTY.")
    body = ui.column().classes("w-full gap-4")

    def draw(box):
        box.clear()
        with box:
            S, T = st.spot(), st.T()
            if not S or not T or not st.snap:
                ui.label("Waiting for Upstox data (connect on Setup).").classes("opacity-70")
                return
            atm = market_utils.nearest_strike(S)
            stale_box(stale_reasons(st, [atm + i * config.STRIKE_INTERVAL
                                         for i in range(-opts["n"], opts["n"] + 1)]))
            idx_sig = st.sigma(None)
            with ui.row().classes("w-full gap-3"):
                stat("NIFTY spot", f2(S), st.fwd_text())
                stat("ATM strike", f"{atm}")
                stat("India VIX", pct(st.vix(), 2))
                stat("Time to expiry", left_text(st.T_cal()), f"{trade_text(st.T_trade())} · {st.expiry} 15:30")
                if idx_sig:
                    stat("1σ move by expiry", f"±{bs.one_sd_points(S, T, idx_sig):,.0f} pts",
                         f"vol {pct(idx_sig, 2)}")
            tgt = opts["target"]
            mon = engine.monitors.get("NIFTY")
            bep_ok = bool(mon and st.expiry == mon.expiry)
            bmap = beps["map"] if bep_ok else {}
            data = chain_data(st, opts["n"], tgt, bmap, opts["near_pts"], opts["near_nifty"])
            near_card(data, tgt, bep_ok, mon, bmap, beps["src"])
            rows = []

            def rs(v):
                return "--" if v is None else _money(v)
            for d in data:
                ce, pe = (([f2(d[f"{o} LTP"]), f2(d[f"{o} fair"]), pct(_frac(d[f"{o} IV (BS) %"]), 1),
                            pct(_frac(d[f"{o} IV Upstox %"]), 1), f2(d[f"{o} delta"]),
                            pct(_frac(d[f"{o} ITM %"])), rs(d[f"{o} decay Rs/lot/day"]),
                            rs(d[f"{o} at target Rs/lot"])]) for o in (bs.CE, bs.PE))
                strike_txt = f"{d['Strike']}" + (" ATM" if d["ATM"] == "Y" else "")
                bx = {o: bep_cells(d, o, tgt) for o in (bs.CE, bs.PE)}
                rows.append(([ce[7]] if tgt else []) + bx["CE"][::-1] + [ce[6], ce[5], ce[4], ce[3], ce[2], ce[1],
                                                                         ce[0], strike_txt, f2(d["BEP"]),
                                                                         pe[0], pe[1], pe[2], pe[3], pe[4], pe[5],
                                                                         pe[6]] + bx["PE"]
                            + ([pe[7]] if tgt else []))
            ms = MODEL_SHORT[config.BS_MODEL]
            day = "trading day" if config.BS_TIME == "trade" else "day"
            at = f"at {float(tgt):,.0f} ₹/lot" if tgt else ""
            bh = {o: [f"{o} NIFTY at BEP"] + ([f"{o} vs BEP at {float(tgt):,.0f}"] if tgt else [])
                  for o in (bs.CE, bs.PE)}
            cols = (([f"CE {at}"] if tgt else []) + bh["CE"][::-1] + [f"CE decay ₹/lot/{day}", "CE ITM %", "CE Δ",
                                                                      "CE IV Upstox", f"CE IV ({ms})", "CE fair",
                                                                      "CE LTP", "Strike", "BEP",
                    "PE LTP", "PE fair", f"PE IV ({ms})", "PE IV Upstox", "PE Δ", "PE ITM %",
                    f"PE decay ₹/lot/{day}"] + bh["PE"] + ([f"PE {at}"] if tgt else []))
            with ui.card().classes("w-full"):
                with ui.row().classes("w-full items-center justify-between"):
                    title(f"NIFTY {st.expiry} · fair price at {SIGMA_SOURCES[st.sigma_source]} · "
                          f"{MODELS[config.BS_MODEL]}, {TIMES[config.BS_TIME].lower()} time", "table_chart")
                    if data:
                        ui.button("CSV", icon="download", on_click=lambda: ui.download(
                            chain_csv(st, opts["n"], target=opts["target"], beps=bmap, near_pts=opts["near_pts"],
                                      near_nifty=opts["near_nifty"]), chain_csv_name(st.expiry))) \
                            .props("dense outline").tooltip("Download this table (the prices of the last refresh)")
                if rows:
                    table(cols, rows, mark=True)
                else:
                    ui.label("No strikes near ATM in the option chain.").classes("opacity-70")
                ui.label(f"IV ({ms}) = implied volatility solved from the LTP with this app's inputs (model and time "
                         "above); IV Upstox = "
                         "Upstox's own figure. ITM % = risk-neutral chance of ending in the money (N(d2)). "
                         "Higher PE IV below ATM = the volatility skew. "
                         f"Decay = what one lot ({lot_size()} units) loses per {day} if NIFTY does not move (theta). "
                         "At target = profit / loss per lot if NIFTY reaches the Target NIFTY right now, vs buying "
                         "at the LTP. Both priced from each option's own LTP (its IV), like the Strike calculator; "
                         "the timeline (+30 min … expiry) is on the Strike calculator. BEP = the strike's BEP "
                         "(uploaded CSV, else calculated), shown for the BEP Support board's expiry only. NIFTY at "
                         "BEP = the NIFTY level where that option would trade at its BEP if NIFTY got there now; vs "
                         "BEP = its price at the target − BEP. ● = near (the boxes above).").classes("text-xs opacity-60")

    start(st, exp_sel, status, redraw)
    ui.timer(0.5, load_beps, once=True)
    ui.timer(5.0, load_beps)
