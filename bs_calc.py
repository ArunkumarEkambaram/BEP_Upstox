"""
bs_calc.py - Black-Scholes math for the "Black-Scholes" pages (pure functions, no network, standard library only).

European options on an index (NIFTY options are European), no dividends, continuous compounding:
    C = S*N(d1) - K*e^(-rT)*N(d2)          P = K*e^(-rT)*N(-d2) - S*N(-d1)
    d1 = [ln(S/K) + (r + sigma^2/2)*T] / (sigma*sqrt(T)),   d2 = d1 - sigma*sqrt(T)
S = spot, K = strike, T = years to expiry (calendar days / 365), r and sigma as decimals (0.0588, 0.1655).
N(d2) = the risk-neutral chance the option ends in the money; N(d1) = the call delta (the hedge ratio).
"""
from datetime import datetime, time as dtime
from math import erf, exp, log, pi, sqrt

CE, PE = "CE", "PE"
EXPIRY_TIME = dtime(15, 30)            # NSE options expire at the 15:30 close (IST)
MIN_T = 60 / (365 * 24 * 3600)          # never less than one minute (avoids dividing by zero at expiry)


def norm_cdf(x: float) -> float:
    return 0.5 * (1.0 + erf(x / sqrt(2.0)))


def norm_pdf(x: float) -> float:
    return exp(-x * x / 2.0) / sqrt(2.0 * pi)


def years_to_expiry(now: datetime, expiry_date, close: dtime = EXPIRY_TIME) -> float:
    """Calendar time from `now` (naive or aware, IST wall clock) to expiry_date at 15:30, in years (/365).
    expiry_date: a date or a 'YYYY-MM-DD' string. Never below MIN_T."""
    if isinstance(expiry_date, str):
        expiry_date = datetime.strptime(expiry_date, "%Y-%m-%d").date()
    end = datetime.combine(expiry_date, close)
    secs = (end - now.replace(tzinfo=None)).total_seconds()
    return max(secs / (365 * 24 * 3600), MIN_T)


def d1_d2(S: float, K: float, T: float, r: float, sigma: float):
    v = sigma * sqrt(T)
    d1 = (log(S / K) + (r + sigma * sigma / 2.0) * T) / v
    return d1, d1 - v


def price(S, K, T, r, sigma, opt=CE) -> float:
    """Black-Scholes price. At sigma <= 0 or T <= 0: the discounted intrinsic value."""
    if sigma <= 0 or T <= 0:
        fwd = S - K * exp(-r * max(T, 0.0))
        return max(fwd, 0.0) if opt == CE else max(-fwd, 0.0)
    d1, d2 = d1_d2(S, K, T, r, sigma)
    disc = K * exp(-r * T)
    if opt == CE:
        return S * norm_cdf(d1) - disc * norm_cdf(d2)
    return disc * norm_cdf(-d2) - S * norm_cdf(-d1)


def greeks(S, K, T, r, sigma, opt=CE) -> dict:
    """delta, gamma, theta (₹ per calendar day), vega (₹ per 1 volatility point, i.e. 1 %), d1, d2,
    prob_itm (risk-neutral N(d2) for CE, N(-d2) for PE)."""
    d1, d2 = d1_d2(S, K, T, r, sigma)
    sq = sqrt(T)
    disc = exp(-r * T)
    gamma = norm_pdf(d1) / (S * sigma * sq)
    vega = S * norm_pdf(d1) * sq / 100.0
    common = -S * norm_pdf(d1) * sigma / (2.0 * sq)
    if opt == CE:
        delta = norm_cdf(d1)
        theta = common - r * K * disc * norm_cdf(d2)
        prob_itm = norm_cdf(d2)
    else:
        delta = norm_cdf(d1) - 1.0
        theta = common + r * K * disc * norm_cdf(-d2)
        prob_itm = norm_cdf(-d2)
    return {"d1": d1, "d2": d2, "nd1": norm_cdf(d1), "nd2": norm_cdf(d2), "delta": delta, "gamma": gamma,
            "theta": theta / 365.0, "vega": vega, "prob_itm": prob_itm}


def implied_vol(market_price, S, K, T, r, opt=CE, lo=1e-4, hi=5.0, tol=1e-6):
    """The sigma that makes price() equal market_price (bisection). None when the price is at or below the
    discounted intrinsic value (no volatility explains it) or above what sigma = 500 % gives."""
    if market_price is None or market_price <= 0 or T <= 0:
        return None
    if market_price <= price(S, K, T, r, lo, opt) + 1e-9 or market_price >= price(S, K, T, r, hi, opt):
        return None
    for _ in range(200):
        mid = (lo + hi) / 2.0
        if price(S, K, T, r, mid, opt) < market_price:
            lo = mid
        else:
            hi = mid
        if hi - lo < tol:
            break
    return (lo + hi) / 2.0


def prob_above(S, level, T, r, sigma) -> float:
    """Risk-neutral chance that the index ends above `level` at expiry (lognormal, drift r)."""
    if level <= 0:
        return 1.0
    v = sigma * sqrt(T)
    return norm_cdf((log(S / level) + (r - sigma * sigma / 2.0) * T) / v)


def breakeven(K, premium, opt=CE) -> float:
    return K + premium if opt == CE else K - premium


def chance_of_profit(S, K, premium, T, r, sigma, opt=CE) -> float:
    """Buyer's chance of ending past the break-even at expiry."""
    be = breakeven(K, premium, opt)
    p = prob_above(S, be, T, r, sigma)
    return p if opt == CE else 1.0 - p


def one_sd_points(S, T, sigma) -> float:
    """The expected move (one standard deviation) in index points: S * sigma * sqrt(T)."""
    return S * sigma * sqrt(T)


def bands(S, T, r, sigma, ks=(1, 2, 3)) -> list:
    """[{k, low, high, inside}] for ±k standard deviations (in log terms around the drift, as in the model)."""
    v = sigma * sqrt(T)
    m = (r - sigma * sigma / 2.0) * T
    return [{"k": k, "low": S * exp(m - k * v), "high": S * exp(m + k * v),
             "inside": norm_cdf(k) - norm_cdf(-k)} for k in ks]


def move_table(S, T, r, sigma, moves=(100, 150, 200, 300, 400, 500, 600, 750)) -> list:
    """[{move, up, down, within}]: chance of ending at least `move` points up / down, or within ± move."""
    out = []
    for m in moves:
        up = prob_above(S, S + m, T, r, sigma)
        down = 1.0 - prob_above(S, S - m, T, r, sigma) if S - m > 0 else 0.0
        out.append({"move": m, "up": up, "down": down, "within": max(0.0, 1.0 - up - down)})
    return out


def view_stats(target, S, K, premium, T, sigma, opt=CE) -> dict:
    """"Your view": the index is expected to end around `target` (the median moves from S to target, same
    uncertainty). Returns your chance of ending in the money, of profit (past the break-even), and the expected
    value of the option at expiry under that view (no discounting: a few days)."""
    v = sigma * sqrt(T)
    m = log(target / S)                                   # median of ln(S_T / S)

    def p_above(level):
        return norm_cdf((m - log(level / S)) / v) if level > 0 else 1.0
    fwd = target * exp(v * v / 2.0)                        # mean of S_T under that view
    d1 = (log(fwd / K) + v * v / 2.0) / v
    d2 = d1 - v
    if opt == CE:
        ev = fwd * norm_cdf(d1) - K * norm_cdf(d2)
        itm, profit = p_above(K), p_above(breakeven(K, premium, CE))
    else:
        ev = K * norm_cdf(-d2) - fwd * norm_cdf(-d1)
        itm, profit = 1.0 - p_above(K), 1.0 - p_above(breakeven(K, premium, PE))
    return {"prob_itm": itm, "prob_profit": profit, "ev": ev, "edge": ev - premium}


def scenario_grid(K, r, sigma, spots, times, opt=CE) -> list:
    """[[price at spot s with t years left for t in times] for s in spots]."""
    return [[price(s, K, t, r, sigma, opt) for t in times] for s in spots]


# ---------------------------------------------------------------------------------------------- target move
YEAR_SECONDS = 365 * 24 * 3600


OPEN_TIME = dtime(9, 15)


def _trading(is_trading_day):
    return is_trading_day or (lambda d: d.weekday() < 5)


def next_open(now: datetime, is_trading_day=None) -> datetime:
    """`now` if the market is open (09:15-15:30 on a trading day), else the next 09:15 open."""
    from datetime import timedelta
    trading = _trading(is_trading_day)
    now = now.replace(tzinfo=None)
    if trading(now.date()) and OPEN_TIME <= now.time() < EXPIRY_TIME:
        return now
    d = now.date() if now.time() < OPEN_TIME else now.date() + timedelta(days=1)
    while not trading(d):
        d += timedelta(days=1)
    return datetime.combine(d, OPEN_TIME)


def last_market_time(t: datetime, is_trading_day=None) -> datetime:
    """The latest moment at or before `t` when the market is open (a time after the close -> that day's 15:30)."""
    from datetime import timedelta
    trading = _trading(is_trading_day)
    t = t.replace(tzinfo=None)
    if trading(t.date()) and OPEN_TIME <= t.time() <= EXPIRY_TIME:
        return t
    d = t.date() if t.time() > EXPIRY_TIME else t.date() - timedelta(days=1)
    while not trading(d):
        d -= timedelta(days=1)
    return datetime.combine(d, EXPIRY_TIME)


def timeline_points(now: datetime, expiry_date, is_trading_day=None) -> list:
    """When the target might be reached, as [(label, datetime)]: at once (or at the next open when the market is
    closed), +30 min, +1 h, +2 h, each trading day's 15:30 close before expiry, and expiry itself. Points at /
    after expiry are dropped (the expiry row covers them). is_trading_day(date) -> bool; default Monday-Friday."""
    from datetime import timedelta
    if isinstance(expiry_date, str):
        expiry_date = datetime.strptime(expiry_date, "%Y-%m-%d").date()
    now = now.replace(tzinfo=None)
    end = datetime.combine(expiry_date, EXPIRY_TIME)
    trading = _trading(is_trading_day)
    start = next_open(now, trading)
    pts = [("At once" if start == now else "At the open", start)]
    for mins, label in ((30, "In 30 min"), (60, "In 1 hour"), (120, "In 2 hours")):
        pts.append((label if start == now else label.replace("In ", "Open + "), start + timedelta(minutes=mins)))
    d = start.date()
    while d < expiry_date:
        close = datetime.combine(d, EXPIRY_TIME)
        if close > start + timedelta(minutes=120) and trading(d):
            pts.append(("Today's close" if d == now.date() else close.strftime("%a %d %b close"), close))
        d += timedelta(days=1)
    pts = [(lab, t) for lab, t in pts if t < end]
    pts.append(("At expiry", end))
    return pts


def target_row(S, target, K, T, dt, r, sigma, opt=CE) -> dict:
    """The option if NIFTY moves from S to `target`, reached `dt` years from now (T = years left now).
    change = move + decay: move = the jump at once (same time left), decay = the time value lost while waiting."""
    now_px = price(S, K, T, r, sigma, opt)
    at_once = price(target, K, T, r, sigma, opt)
    left = T - dt
    later = price(target, K, left, r, sigma, opt) if left > MIN_T else max(
        target - K if opt == CE else K - target, 0.0)
    return {"price": later, "change": later - now_px, "move": at_once - now_px, "decay": later - at_once}


def must_reach_within(S, target, K, T, r, sigma, opt=CE):
    """How long (years) NIFTY can take to reach `target` and the option still be worth at least today's price.
    None = it loses even if reached at once; T = it still gains when reached at expiry."""
    now_px = price(S, K, T, r, sigma, opt)

    def worth(dt):
        return target_row(S, target, K, T, dt, r, sigma, opt)["price"]
    if worth(0.0) <= now_px:
        return None
    if worth(T) >= now_px:
        return T
    lo, hi = 0.0, T
    for _ in range(60):
        mid = (lo + hi) / 2.0
        if worth(mid) >= now_px:
            lo = mid
        else:
            hi = mid
    return lo
