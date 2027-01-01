"""
config.py — central configuration for the BEP Support monitor.
"""

# App identity (BEP Upstox, PR 1). It runs next to the BEP AlgoDelta app (port 8083) on its own port; each app
# keeps its own settings.json, upstox_token.json, orders_*.csv and common_watch_*.json in its own folder.
APP_NAME = "BEP Algo"          # shown name (user, 2 Dec; was "BEP Upstox"); service / repo names unchanged
APP_PORT = 8084
# PR 5: the cloud server runs the app behind Tailscale with BEP_HOST=127.0.0.1 (deploy/bep-upstox.service); on the
# PC the default stays NiceGUI's 0.0.0.0 (reachable from this PC and the home network).
import os as _os
APP_HOST = _os.environ.get("BEP_HOST", "0.0.0.0")

# Nifty index instrument key (spot LTP)
NIFTY_INDEX_KEY = "NSE_INDEX|Nifty 50"

# Underlying key used for option-chain / option-expiry lookups
NIFTY_OPTION_UNDERLYING_KEY = "NSE_INDEX|Nifty 50"

# Indices. "enabled" = BEP Support scans, Pair / BEP cross / star cards, Near panels, Common price (NIFTY only).
# "manual" = Manual Entry cards only (user, 10 Dec, decision 75): SENSEX has no scans, its own BEP CSV upload
# (missing strikes calculated), its own expiry and order defaults. Its lot size is read from the Upstox option
# contracts of the current expiry (BSE moves SENSEX from 20 to 25 for January 2027 expiries); 20 until then.
INDEXES = {
    "NIFTY":  {"index_key": "NSE_INDEX|Nifty 50", "underlying_key": "NSE_INDEX|Nifty 50",
               "strike_interval": 50,  "enabled": True, "lot_size": 65},
    "SENSEX": {"index_key": "BSE_INDEX|SENSEX", "underlying_key": "BSE_INDEX|SENSEX",
               "strike_interval": 100, "enabled": False, "manual": True, "lot_size": 20},
}

STRIKE_INTERVAL = 50        
STRIKES_EACH_SIDE = 2       # nearest strike +/- 2 -> 5 strikes total

OPTION_LTP_SECONDS = 2                 # live LTP on the Order Management cards (one batched call)

# Upstox WebSocket market feed (market_feed.py, user 1 Dec): option LTPs pushed in real time, candle closes
# from the trades (CANDLE SL / Target ~1 s after the close instead of ~15 s). The 2 s REST call stays as fallback.
FEED_ENABLED = True
FEED_FROM = "09:00"                    # the connection runs on trading days from ...
FEED_TO = "15:50"                      # ... until (IST)
FEED_CLOSE_GRACE_SEC = 1.0             # a candle close is decided this long after the boundary (or at the next trade)
FEED_STALE_SEC = 15                    # no message for this long -> the feed counts as down (REST fallback)
FEED_CHECK_SECONDS = 0.5               # how often the engine looks for an exit / candle close due on the feed

# Limit / Stop-limit entries (broker orders, positions.py).
LIMIT_SANITY_PCT = 20                  # ask first when the limit price is this % or more away from the LTP
STOP_LIMIT_GAP = 1.0              # Manual Stop-limit: default limit price = trigger + this (editable)

PAIR_AUTO_FROM = "09:15:00"        # Pair "Auto at 09:15": active from (incl.) ...
PAIR_AUTO_TO = "09:30:00"          # ... until (excl.); after it the row is a normal Pair (alert + ⚡)
PAIR_OPEN_B_END = "09:20:00"      # 09:15 rule, both legs opened below: a close above must come by this time
PAIR_OPEN_WAIT_MIN = 5            # 09:15 rule, a leg opened above but too far: wait this long for the LTP

# Live scan interval (seconds).
SCAN_INTERVAL_SECONDS = 10
RECALC_INTERVAL_SECONDS = 60      

# Candle timing used by the BEP monitor
TRACK_FINALIZE_DELAY_SECONDS = 10   
TRACK_GIVE_UP_SECONDS = 180         

# Upstox
UPSTOX_ACCESS_TOKEN = ""   # paste a pre-generated access token

# Broker orders (brokers/, positions.py). Mode "dry" (paper broker, nothing sent) / "sandbox" (api-sandbox.upstox.com,
# the 30-day sandbox token) / "live" (needs the static IP registered in the user's Upstox app). The app starts
# in BROKER_START_MODE (Setup › Order mode › "Start in", saved in settings.json "broker_start"; decision 69); a mode
# chosen on the toggle is not saved.
BROKER_MODE = "dry"
BROKER_START_MODE = "dry"
BROKER = {
    "broker": "upstox",          # the only adapter for now (brokers.BROKERS)
    "market_protection": -1,     # market / SL-M orders: -1 = automatic, 1-25 = percent (saved)
    "algo_name": "",             # X-Algo-Name header, empty until Upstox gives one (saved)
}

# Black-Scholes pages (read-only calculator). The risk-free rate (91-day T-bill yield, %) is editable there and
# saved in settings.json ("bs_rate"); the pages refresh every BS_REFRESH_SECONDS while open, in market hours.
BS_RISK_FREE_PCT = 5.88

# GIFT -> NIFTY page (gift_levels.py / gift_pages.py). The last GIFT - NIFTY gap seen in market hours is saved in
# settings.json ("gift_gap": {"gap", "gift", "nifty", "date", "time"}) and used before the open / after the close.
# The fair carry gap counts days to the last GIFT_EXPIRY_WEEKDAY of the month (0 = Mon; 1 = Tuesday, like NSE's
# NIFTY monthly expiry; NSE IX's own GIFT expiry day not confirmed: approximate).
GIFT_LAST_GAP = None
GIFT_EXPIRY_WEEKDAY = 1
GIFT_GAP_SAVE_SECONDS = 300
# BEP Support > Near BEP: strikes compared around ATM (5 / 7 / 9 / 11 = ATM +- 2 .. 5); saved ("near_strikes")
NEAR_BEP_STRIKES = 5
# BEP Support > CE / PE meeting (meeting.py, decision 99): "sideways?" tag = this many crossings within this many
# minutes; saved ("meeting_sideways_n" / "meeting_sideways_min")
MEETING_SIDEWAYS_N = 3
MEETING_SIDEWAYS_MIN = 15
# CE / PE meeting: strikes each side of the 09:15 ATM (decision 103; 1 = ATM -1 / ATM / ATM +1); saved ("meeting_strikes")
MEETING_STRIKES = 1
MEETING_STRIKES_MAX = 5
MEETING_ATM_BUFFER = 10      # decision 115: the meeting ATM follows live NIFTY once it is this many points past the midpoint
# Recent meetings panel (meeting_float.py, decision 101): meetings of the last N minutes; saved ("meeting_recent_min")
MEETING_RECENT_MIN = 5
# Support / resistance levels of the option prices (sr_levels.py, decision 108); saved ("sr_tol" / "sr_touch_n" / "sr_gap_min")
SR_TOL = 3.0            # points a wick may be from the level
SR_TOL_PCT = 1.5        # ... or this % of the level, whichever is larger (options at 200-300 need more)
SR_MIN_TOUCHES = 2
SR_GAP_MIN = 5          # minutes between two counted touches (5 = back-to-back candles count, decision 121)
SR_SHORT_ROWS = 6       # rows of the small Manual Entry table

# BEP Support strike chart popup (support_chart.py): click a strike on the Support board, BEP Pair cross or
# Near BEP. Today's candles are fetched again at most every CHART_REFRESH_SECONDS while the popup is open; the
# forming candle follows the live LTP every CHART_LTP_SECONDS (no Upstox call).
CHART_REFRESH_SECONDS = 30
CHART_LTP_SECONDS = 2
NEAR_BEP_CHOICES = (5, 7, 9, 11)
BS_REFRESH_SECONDS = 5
# Black-Scholes › Common price (decision 68): refreshes from this time on trading days (the pre-open NIFTY price is
# set by ~09:08); before MARKET_OPEN every strike uses India VIX (option LTPs are still the last session's).
BS_COMMON_FROM = "09:08"
# The Common price page refreshes on a clock grid of this many seconds (300: 09:10, 09:15, ...; user, 9 Dec), plus
# when the page opens and on "Refresh now". The Strike calculator stays on BS_REFRESH_SECONDS.
BS_COMMON_REFRESH_SECONDS = 300
# Near common price (decision 73): at each 5-min close a CE / PE leg within this many points of its strike's common
# price is listed in the floating panel (Common price page box, saved in settings.json "common_near_pts").
COMMON_NEAR_PTS = 10
# Near common price alerts (user, 10 Dec, decision 76): OFF by default. OFF = no toast / notification at the 5-min
# check and the floating panel does not open by itself (it still updates; the Log has the line). Switch on the Common
# price page, saved ("alerts_cnear").
COMMON_NEAR_ALERTS = False
COMMON_NEAR_DELAY_SEC = 3          # wait after the 5-min close so the feed has the candle's close
# Black-Scholes › Levels (user, 11 Dec, decision 81): NIFTY levels typed on the page (saved, "levels"), the SL points
# below each leg's price ("level_sl_pts") and rate 0 (ON by default, "level_rate_zero"; OFF = BS_RISK_FREE_PCT).
LEVELS = []
LEVEL_SL_PTS = 2.0
LEVEL_RATE_ZERO = True
LEVEL_EACH_SIDE = 2                # strikes each side of the one nearest the level (2 = level ± 100 on NIFTY)
# Model: "bs" = Black-Scholes on the spot, "b76" = Black-76 on the forward implied by the option chain (put-call
# parity). Time: "cal" = calendar days / 365, "trade" = market minutes only (09:15-15:30 on trading days,
# BS_TRADING_DAYS a year; holidays from MARKET_HOLIDAYS). Both chosen on the pages and saved ("bs_model", "bs_time").
BS_MODEL = "bs"
BS_TIME = "cal"
BS_TRADING_DAYS = 252
BS_FORWARD_STRIKES = 3           # strikes nearest the spot averaged for the implied forward
# "Check before you trust these numbers" box on the Black-Scholes pages (user, 30 Nov): an option LTP more than
# BS_STALE_INTRINSIC rupees below its intrinsic value, a Black-76 forward more than BS_STALE_FWD_PTS from NIFTY, or
# Upstox data older than BS_STALE_DATA_SEC in market hours (plus: market closed).
BS_STALE_INTRINSIC = 2.0
BS_STALE_FWD_PTS = 30
BS_STALE_DATA_SEC = 60

# Header ticker (user, 2 Dec 2026; ticker.py): NIFTY + GIFT NIFTY and up to TICKER_MAX items of your own (index /
# stock / future, found with the Upstox instrument search), one quote call every TICKER_SECONDS in market hours.
TICKER_ITEMS = []                    # [{"key": "NSE_INDEX|Nifty Bank", "label": "BANKNIFTY"}, ...] (saved)
TICKER_MAX = 10
TICKER_SECONDS = 5
TICKER_CLOSED_SECONDS = 300          # outside market hours: refreshed this rarely (last values shown)
# Dashboard Funds available / Upstox account P&L (decision 58): read while a Dashboard is open
FUNDS_SECONDS = 30                   # in market hours
FUNDS_CLOSED_SECONDS = 300           # outside market hours

# Market hours (IST).
MARKET_OPEN = "09:15"
MARKET_CLOSE = "15:45"         # F&O trades until 15:45 since 7 Dec 2026 (SEBI CAS 2.0; decision 77)
MARKET_HOLIDAYS = [           # "YYYY-MM-DD" NSE trading holidays (also used by Black-Scholes Trading time).
    "2026-12-25",               # Christmas. Add 2027 from the official NSE circular (not yet published, 30 Nov 2026).
]

# Alert pause switch. While True, BEP Support rows are still found and tabled, but NO toast or 
# browser notification is sent.
ALERTS_PAUSED = False

# BEP Support boards: True = check EVERY strike in the uploaded BEP CSV on every candle;
# False = only strikes inside that candle's ATM window.
SUPPORT_SCAN_ALL_CSV_STRIKES = True

# BEP Support failure window: 3 five-minute candles = 15 minutes, on every timeframe (1m: 15 candles, 3m: 5).
SUPPORT_FAIL_WINDOW_CANDLES = 3

# BEP Support board timeframe (decision 59): 1 / 3 / 5-min candles, chosen above the board, saved ("support_tf").
# SUPPORT_TF_LOG = today's switches {"date": "YYYY-MM-DD", "log": [["HH:MM:SS", tf], ...]} (saved): a candle
# belongs to the timeframe chosen before its close, so rows found before a switch stay and a restart rebuilds
# the same board. BEP Pair cross and Near BEP stay on 5-min candles.
# BEP Support "after a breakout" (decision 86): False (default) = the candle right after a breakout candle (one that
# opened at / below BEP and closed above it) that dips back to BEP gets no row (the price was not yet clear above BEP).
# True = that first retest counts as a support (rule 2, fail level = its own low). Switch above the Support board, saved.
SUPPORT_AFTER_BREAKOUT = False
SUPPORT_TF_CHOICES = (1, 3, 5)
SUPPORT_TF = 5
SUPPORT_TF_LOG = {}

# Order Management cards from BEP Support ⭐ (decision 60): switch above the Support board ("Add ⭐ cards"), saved
# ("add_star_cards"). OFF: a first support still shows on the board, alerts and is logged, but adds no card.
STAR_ADD_CARDS = True

# Signal alerts per page (user, 8 Dec, decision 64): an "Alerts" switch on the Support board, the BEP Pair cross page and
# Order Management > Pair & ⭐, saved ("alerts_support" / "alerts_cross" / "alerts_pair"). OFF: no toast and no
# notification for that page's signals (rows / cards / Log stay); order alerts are never muted by these.
SUPPORT_ALERTS = True
CROSS_ALERTS = True
PAIR_ALERTS = True


# BEP Pair cross (BEP Support > BEP Pair cross, pair_cross.py): a CE and a PE near ATM split around their BEPs.
BEP_CROSS_ITM_STRIKES = 2        # the buy leg (closing above BEP) may be ATM or up to this many strikes ITM
BEP_CROSS_TOUCH_TOL = 1.0         # a leg "touched" its BEP when low <= BEP + this and high >= BEP - this
BEP_CROSS_TOUCH_CANDLES = 3       # the touch must be on the signal candle or the 2 candles before it
BEP_CROSS_WATCH_CANDLES = 6       # watched for 6 candles (30 min) after the signal: HELD or FAILED
BEP_CROSS_ADD_PAIR = True         # a live signal also adds a TRIGGERED Pair row to Order Management (buffer 0);
                                  # switch above the BEP Pair cross table ("Add BEP cross cards", decision 60), saved
                                  # ("add_cross_cards")

# ---------------------------------------------------------------- ORDERS (broker layer, BEP Upstox PR 3)
AUTO_ORDER_DRY_RUN = True         # True while the order mode is "dry" (set with BROKER_MODE; the app starts there)
AUTO_ORDER_PAUSED = False         # "Pause algo trade" button.
AUTO_ORDER_DAILY_LIMIT = 5       # "Max trades/day" box (Sandbox / Live): past it ⚡ asks first, unclicked orders are BLOCKED (8 Dec).
AUTO_ORDER_SL_LIMIT_GAP = 5      # exchange SL: if Upstox rejects SL-M, an SL limit at trigger - this many points
EOD_EXIT_TIME = "15:20"          # open positions are closed (SL order -> MARKET) and unfilled entries cancelled
# (decision 77: Setup > Broker orders "Exit time", saved "eod_exit", 09:30-15:24; Upstox squares off F&O intraday at
# 3:25 PM since 11 Sep 2026). A DELIVERY position (Manual Entry) is held overnight and exits here on its expiry day only.

# Per-index order defaults (Setup > Order defaults). "tgt_type" / "sl_type" can be "POINT" or "LTP".
def _default_auto_order() -> dict:
    return {
        "tgt": 50, "sl": 12, "tgt_type": "POINT", "sl_type": "POINT", "qty": 1,
        # ⚡ on a BEP card (⭐ / BEP cross Pair / Manual Entry): "Check before placing" when the LTP (or the limit
        # price) is more than this many points above the strike's BEP (PR #43; 0 = off)
        "warn_above_bep": 10,
        "pair_open_max": 10,          # 09:15 Pair Auto order: LTP at most this many points above the price (0 = no limit)
        # CANDLE SL (user, 3 Dec): the candle close is the real exit (the app); the exchange only holds a far
        # safety SL-M at candle level - candle_max_sl (switch OFF = no exchange SL for a CANDLE SL)
        "candle_safety": True,
        "expire_min": 15,             # Pair & ⭐: a TRIGGERED card not placed / an armed or unfilled entry -> EXPIRED
        "star_window": 4,             # ⭐ cards: a first support gets an Order Management card within ATM +- this many strikes
        # Max loss per day (₹, 0 = off; DRY RUN orders only for now): once today's closed + open P&L of the
        # dry-run orders is a loss of this much, ⚡ asks first and a PENDING card that fires later is not placed.
        "max_loss_day": 2000,
        # default targets per Order Management type
        # each row can override value and type until it is ordered
        "tgt_pair": 50, "tgt_star": 50, "tgt_manual": 50,
        "trail": False, "trail_type": "LTP", "trail_trigger": 20, "trail_point": 1, "trail_gap": 19,
    }

AUTO_ORDER = {name: _default_auto_order() for name in INDEXES}