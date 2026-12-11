"""
bs_pages.py - the "Black-Scholes" nav group (read-only; no orders): the Strike calculator
(the Option chain page was removed on 1 Dec 2026: not used).

Live inputs come from Upstox through the engine's client (bs_market.snapshot: one option-chain call + one LTP call
for NIFTY and India VIX), every config.BS_REFRESH_SECONDS while the page is open and the market is open; outside
market hours the last prices are shown once. Every live input can be overridden for "what-if" checks (empty =
live). The math is in bs_calc.py.
"""
from datetime import datetime, timedelta
from math import exp

from nicegui import app, run, ui

import bs_calc as bs
import bs_market
import config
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
        ui.label(text).classes("text-md font-bold sec-title")


def stat(label, value, sub=""):
    with ui.card().classes("flex-1 min-w-[150px] gap-0"):
        ui.label(label).classes("stat-label")
        ui.label(value).classes("text-xl font-bold whitespace-nowrap")
        if sub:
            ui.label(sub).classes("text-xs opacity-60")


def table(columns, rows):
    cols = [{"name": c, "label": c, "field": c, "align": "right" if i else "left"} for i, c in enumerate(columns)]
    t = ui.table(columns=cols, rows=[dict(zip(columns, r)) for r in rows]).props("dense flat bordered") \
        .classes("w-full mono")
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
        self.with_hv = True                               # HV 10 / 20 / 30 row (one daily-candle call a day)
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
            closed = ("" if market_utils.is_market_open() else
                      " · pre-open: option LTPs are the last session's" if market_utils.is_pre_open() else
                      " · market closed: last prices")
            self.sync_manual()
            if self.with_hv:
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


def common_controls(st: Inputs, redraw, with_spot=True, with_vol=True):
    """Expiry, refresh, spot override, volatility source, risk-free rate, model, time. Returns (expiry select,
    status label). with_vol False: no volatility boxes and no HV row (a page that uses each strike's own IV)."""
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
                          on_change=lambda e: (setattr(st, "spot_override", e.value),
                                               st.sync_manual(), st.draw_hv(), redraw())).classes("w-40"))
        st.redraw = redraw
        if with_vol:
            def set_source(e):
                st.sigma_source = e.value
                st.sync_manual()
                redraw()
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
    if with_vol:
        st.hv_box = ui.row().classes("w-full items-center gap-2")
        st.draw_hv()
    return exp_sel, status


def next_slot(now, seconds):
    """The next clock-aligned moment after `now` on a `seconds` grid from midnight (300 s: 09:10, 09:15, ...)."""
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
    done = (now - midnight).total_seconds()
    return midnight + timedelta(seconds=(int(done // seconds) + 1) * seconds)


def start(st: Inputs, exp_sel, status, redraw, live_from=None, every=None, next_lbl=None):
    """First load, then refresh every BS_REFRESH_SECONDS while the page is open and the market is open (from
    `live_from` HH:MM on trading days when given, e.g. the Common price page from the pre-open). With `every`
    (seconds) the refresh runs on the clock grid instead (300: 09:10, 09:15, ...; user, 9 Dec) and `next_lbl`
    shows the next update. Returns an async "refresh now" for a button."""
    async def first():
        await st.load_expiries()
        exp_sel.set_options(st.expiries or ([st.expiry] if st.expiry else []), value=st.expiry)
        await st.refresh()
        redraw()

    def is_live():
        return market_utils.in_window(live_from) if live_from else market_utils.is_market_open()

    async def tick():
        if engine.connected and is_live():
            await st.refresh()
            redraw()
        else:
            status.set_text(st.msg)

    async def refresh_now():
        await st.refresh()
        redraw()
    ui.timer(0.1, first, once=True)
    if not every:
        ui.timer(config.BS_REFRESH_SECONDS, tick)
        return refresh_now
    slot = {"next": next_slot(now_ist(), every)}

    def show_next():
        if next_lbl is not None:
            next_lbl.set_text(f"Next update {slot['next']:%H:%M}" if is_live() else
                              f"Updates every {every // 60} min from {live_from or config.MARKET_OPEN} on trading days")

    async def grid_tick():
        now = now_ist()
        if now >= slot["next"]:
            slot["next"] = next_slot(now, every)
            await tick()
        show_next()
    show_next()
    ui.timer(1, grid_tick)
    return refresh_now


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
    view = page_memory.store("bs_strike_view")    # strike, ce, pe, trigger, target: remembered until a restart
    for k in ("strike", "ce", "pe", "trigger", "target"):
        view.setdefault(k, None)
    sent = gift_pages.take_target()                       # GIFT page's "Use as Target NIFTY"
    if sent:
        view["target"] = sent
    with ui.row().classes("w-full items-center justify-between"):
        ui.label("Black-Scholes — Strike calculator").classes("text-2xl font-bold page-title")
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
        ui.number("Strike (empty = ATM / trigger)", value=view["strike"], step=config.STRIKE_INTERVAL, format="%d",
                  on_change=lambda e: (view.update(strike=e.value), redraw())).classes("w-40")
        for leg in ("ce", "pe"):
            page_memory.mark_override(
                ui.number(f"{leg.upper()} LTP (empty = live)", value=view[leg], step=0.05, format="%.2f",
                          on_change=lambda e, leg=leg: (view.update({leg: e.value}),
                                                        redraw())).classes("w-40"))
        ui.number("Trigger NIFTY", value=view["trigger"], step=config.STRIKE_INTERVAL, format="%.0f",
                  on_change=lambda e: (view.update(trigger=e.value), redraw())).classes("w-48") \
            .tooltip("The NIFTY level where you would enter (e.g. NIFTY crosses 25,690). With a Target NIFTY, the "
                     "'Trigger → Target plan' section shows the CE / PE at the trigger and at the target.")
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
            K, k_from = page_strike(view, S)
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
                stat("Strike", f"{K}", {"box": "", "trigger": "nearest the trigger · ", "atm": ""}[k_from]
                     + ("ATM" if K == market_utils.nearest_strike(S) else f"{K - S:+,.0f} vs spot")
                     + f" · {left_text(st.T_cal())} · {trade_text(st.T_trade())} to expiry")
                stat("CE fair price", f2(legs["CE"]["fair"]), fair_sub(legs["CE"]))
                stat("PE fair price", f2(legs["PE"]["fair"]), fair_sub(legs["PE"]))
                stat("1σ move by expiry", f"±{sd:,.0f} pts",
                     f"vol {pct(idx_sig, 2)} ({SIGMA_SOURCES[st.sigma_source]}) · r {config.BS_RISK_FREE_PCT:.2f}% · "
                     f"{MODELS[config.BS_MODEL]}, {TIMES[config.BS_TIME].lower()} time")

            # ---- Trigger -> Target plan (decision 82)
            plan_card(st, S, T, r, view, K, legs, idx_sig, basis)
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
            title(f"What if NIFTY goes to {Y:,.0f}?  ({move:+,.0f} points from {S:,.0f}) · {K} CE / PE", "flag")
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


def page_strike(view, S):
    """The Strike calculator's strike, used by every section (decision 83): the Strike box; else, with a Trigger
    NIFTY typed (within half to 1.5 x spot), the strike nearest the trigger; else ATM (nearest spot).
    Returns (strike, "box" | "trigger" | "atm")."""
    if view.get("strike"):
        return int(view["strike"]), "box"
    trig = view.get("trigger")
    if trig and S * 0.5 <= float(trig) <= S * 1.5:
        return market_utils.nearest_strike(float(trig)), "trigger"
    return market_utils.nearest_strike(S), "atm"


def plan_legs(st, K, Sm, T, r, legs, page_K):
    """Each leg's LTP and vol for the plan's strike: the page's legs when it is the page's strike (LTP boxes
    included), else that strike's live LTPs (its own IV) or the page's vol."""
    if K == page_K:
        return {o: {"ltp": legs[o]["ltp"], "sigma": legs[o]["iv"] or legs[o]["sigma"]} for o in (bs.CE, bs.PE)}
    row = st.row(K) or {"CE": {}, "PE": {}}
    out = {}
    for o in (bs.CE, bs.PE):
        ltp = (row.get(o) or {}).get("ltp")
        iv = bs.implied_vol(ltp, Sm, K, T, r, o) if ltp else None
        out[o] = {"ltp": ltp, "sigma": iv or st.sigma(iv)}
    return out


def _duration_text(years):
    """Market time (trading years) as '2 h 05 min' or '1 trading day 3 h 10 min' (a day = 09:15-15:30)."""
    d, m = divmod(int(round(years * bs.TRADING_DAYS * bs.SESSION_MINUTES)), bs.SESSION_MINUTES)
    h, m = divmod(m, 60)
    return (f"{d} trading day{'s' if d != 1 else ''} " if d else "") + (f"{h} h " if h else "") + f"{m:02d} min"


def plan_card(st, S, T, r, view, page_K, legs, idx_sig, basis=0.0):
    """'Trigger → Target plan' (decision 82): the strike's CE / PE now, when NIFTY crosses the trigger (the entry),
    and when it reaches the target (the gaining leg's target price, the other leg's decayed value) for each time it
    might take, with the chance NIFTY gets there by then and the 'likely' (50 %) time. Planning only."""
    trig = float(view["trigger"]) if view.get("trigger") else None
    tgt = float(view["target"]) if view.get("target") else None
    with ui.card().classes("w-full plan-card"):
        title("Trigger → Target plan", "route")
        if not trig or not tgt:
            ui.label("Type a Trigger NIFTY (where you enter, e.g. NIFTY crosses 25,690) and a Target NIFTY (where you "
                     "exit, e.g. 25,830) above. This section then shows: ① the CE / PE now, ② their prices when NIFTY "
                     "crosses the trigger (your entry), ③ the CE target price and the PE decayed value when NIFTY "
                     "reaches the target, for each time it might take, ④ how likely and how long. Planning only: "
                     "nothing is sent.").classes("text-sm opacity-80")
            return
        bad = [f"{name} {v:,.0f}" for name, v in (("Trigger", trig), ("Target", tgt)) if not S * 0.5 <= v <= S * 1.5]
        if bad:
            ui.label(f"{' and '.join(bad)} too far from NIFTY {S:,.0f}: type a full NIFTY level such as "
                     f"{market_utils.nearest_strike(S)}.").classes("text-orange-6")
            return
        if trig == tgt:
            ui.label("Trigger and Target are the same level: type a Target beyond the trigger.").classes("text-orange-6")
            return
        K, _ = page_strike(view, S)
        plegs = plan_legs(st, K, S + basis, T, r, legs, page_K)
        sig = {o: plegs[o]["sigma"] for o in (bs.CE, bs.PE)}
        if not all(sig.values()):
            ui.label(f"Waiting for the {K} CE / PE prices or a volatility (India VIX / Manual).").classes("opacity-70")
            return
        now = now_ist().replace(tzinfo=None)
        lot = int(config.INDEXES.get("NIFTY", {}).get("lot_size", 1) or 1)
        points = bs.timeline_points(now, st.expiry, trading_day)
        hit_sig = idx_sig or sig[bs.CE]
        dist = tgt - trig
        # the chance and the likely time run on market minutes from now (or the next open), whatever the Time
        # setting: NIFTY moves only while the market is open; prices follow the page's time (dt)
        start = bs.next_open(now, trading_day)
        year_min = bs.TRADING_DAYS * bs.SESSION_MINUTES

        def mkt(when):
            return bs.trading_minutes(start, when, trading_day) / year_min
        likely = bs.median_hit_years(trig, dist, hit_sig)
        likely_ok = likely < mkt(datetime.combine(_expiry_date(st.expiry), bs.EXPIRY_TIME))
        rows = [(label, when, _years_between(now, when, T), False) for label, when in points]
        if likely_ok:
            when = bs.last_market_time(bs.add_trading_years(start, likely, trading_day), trading_day)
            rows.append(("Likely (50 %)", when, _years_between(now, when, T), True))
            rows.sort(key=lambda x: (x[1], x[3]))
        plan = bs.trigger_plan(S, trig, tgt, K, T, r, sig, [x[2] for x in rows], basis, hit_sig,
                               [mkt(x[1]) for x in rows])
        win, lose = plan["win"], plan["lose"]
        entry = plan["trigger"][win]
        ui.label(f"NIFTY now {S:,.0f} → crosses {trig:,.0f} (entry) → reaches {tgt:,.0f} (target): {dist:+,.0f} pts "
                 f"after the trigger. Strike {K} = "
                 + ("the Strike box above." if view.get("strike") else "the strike nearest the trigger, used by every "
                                                                       "section on this page (type a Strike above to "
                                                                       "change it).")
                 + f" You buy the {K} {win}; the {K} {lose} is its opponent.").classes("text-sm opacity-80")
        if (plan["up"] and S >= trig) or (not plan["up"] and S <= trig):
            ui.label(f"NIFTY {S:,.0f} is already {'above' if plan['up'] else 'below'} the trigger {trig:,.0f}: "
                     "step ② shows the prices at the trigger level, not today's.").classes("text-sm text-amber-5")

        # ① and ②
        ui.label(f"① Now and ② at the trigger (your entry) · {K} CE / PE").classes("text-sm font-bold mt-2")
        now_ltp = {o: plegs[o]["ltp"] for o in (bs.CE, bs.PE)}
        table(["Step", "NIFTY", f"{K} CE", f"{K} PE"], [
            ["① Now", f"{S:,.2f}",
             *[f2(now_ltp[o]) if now_ltp[o] else f"{f2(plan['now'][o])} (model)" for o in (bs.CE, bs.PE)]],
            [f"② NIFTY crosses {trig:,.0f} (entry)", f"{trig:,.0f}",
             *[f"{f2(plan['trigger'][o])}  ({plan['trigger'][o] - plan['now'][o]:+,.2f})" for o in (bs.CE, bs.PE)]],
        ])
        ui.label(f"Entry: buy the {K} {win} at about ₹{entry:,.2f} when NIFTY crosses {trig:,.0f} "
                 f"(₹{entry * lot:,.0f} per lot of {lot}).").classes("text-sm")

        # ③
        ui.label(f"③ At the target · NIFTY reaches {tgt:,.0f} (time unknown: one row per time it might take)") \
            .classes("text-sm font-bold mt-2")
        out = []
        for (label, when, dt, is_likely), pr in zip(rows, plan["rows"]):
            w, lo = pr[win], pr[lose]
            gain = w["price"] - entry
            out.append([("★ " if is_likely else "") + _when_text(label, when, now),
                        f2(w["price"]), f"{gain:+,.2f} ({_money(gain * lot)}/lot)",
                        f2(lo["price"]), f"{lo['price'] - plan['trigger'][lose]:+,.2f} (decay {lo['decay']:+,.2f})",
                        pct(pr["chance"], 0)])
        table([f"NIFTY reaches {tgt:,.0f} …", f"{win} target price", f"{win} gain from entry",
               f"{lose} decayed value", f"{lose} change from entry", "Chance"], out)
        ui.label(f"{win} = the {K} {win} you bought at the trigger; {lose} = the {K} {lose} (opponent). "
                 f"'{lose} change from entry' = its fall since the trigger, of which 'decay' is the time decay. "
                 "Chance = NIFTY has touched the target by that time (★ Likely = the 50 % time).").classes("text-xs opacity-60")

        # ④
        ui.label("④ How likely, how long").classes("text-sm font-bold mt-2")
        sd_day = bs.sigma_to_points(hit_sig, trig)
        if likely_ok:
            by = bs.last_market_time(bs.add_trading_years(start, likely, trading_day), trading_day)
            ui.label(f"Likely time to cover {abs(dist):,.0f} pts: about {_duration_text(likely)} of market time "
                     f"(★ row, by {by.strftime('%a %d %b %H:%M')}): a 50 % chance NIFTY touches {tgt:,.0f} by "
                     "then.").classes("text-sm")
        else:
            ui.label(f"Less than a 50 % chance NIFTY touches {tgt:,.0f} before expiry "
                     f"({pct(plan['rows'][-1]['chance'], 0)} by expiry).").classes("text-sm text-amber-5")
        ui.label(f"Based on vol {pct(hit_sig, 1)} (about ±{sd_day:,.0f} pts a trading day), market minutes only "
                 "(09:15–15:30) and no trend: your chart reason for the move is what should beat these "
                 "odds.").classes("text-sm")
        ui.label("Prices: Black-Scholes at each leg's own IV (from its LTP; else the vol used), held unchanged. The "
                 "trigger is taken as reached soon (no decay before it). Decayed value = the opponent's price at the "
                 "target, after the move and the time decay; CE − PE at the target = target − strike (put-call "
                 "parity). Chance = NIFTY touches the target from the trigger within that time. IV often drops "
                 "after a rally and rises on a fall, so real prices can differ. Planning only: nothing is "
                 "sent.").classes("text-xs opacity-60")


def _expiry_date(expiry):
    return datetime.strptime(expiry, "%Y-%m-%d").date() if isinstance(expiry, str) else expiry
