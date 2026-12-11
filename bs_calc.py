"""
bs_calc.py - Black-Scholes math for the "Black-Scholes" pages (pure functions, no network, standard library only).

European options on an index (NIFTY options are European), no dividends, continuous compounding:
    C = S*N(d1) - K*e^(-rT)*N(d2)          P = K*e^(-rT)*N(-d2) - S*N(-d1)
    d1 = [ln(S/K) + (r + sigma^2/2)*T] / (sigma*sqrt(T)),   d2 = d1 - sigma*sqrt(T)
S = spot, K = strike, T = years to expiry (calendar days / 365), r and sigma as decimals (0.0588, 0.1655).
N(d2) = the risk-neutral chance the option ends in the money; N(d1) = the call delta (the hedge ratio).

Black-76 (on a forward F, e.g. implied from the option chain by put-call parity) gives the same prices as
Black-Scholes on the "spot equivalent" S' = F * e^(-rT) (`spot_equiv`), so every function below serves both models:
pass S' instead of the spot. Time can be calendar (`years_to_expiry`, /365) or trading time (`trading_years`:
market minutes only, TRADING_DAYS a year); with trading time pass year_days=TRADING_DAYS to greeks() so theta is
per trading day.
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
    if S <= 0 or K <= 0 or T <= 0 or sigma <= 0:
        raise ValueError(f"Black-Scholes needs spot, strike, time and volatility above 0 (S={S}, K={K}, T={T}, "
                         f"sigma={sigma})")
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


def greeks(S, K, T, r, sigma, opt=CE, year_days=365) -> dict:
    """delta, gamma, theta (₹ per day: calendar day with year_days 365, trading day with 252), vega (₹ per 1 volatility point, i.e. 1 %), d1, d2,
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
            "theta": theta / year_days, "vega": vega, "prob_itm": prob_itm}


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


def target_row(S, target, K, T, dt, r, sigma, opt=CE, basis=0.0) -> dict:
    """The option if NIFTY moves from S to `target`, reached `dt` years from now (T = years left now).
    change = move + decay: move = the jump at once (same time left), decay = the time value lost while waiting.
    basis (Black-76): spot equivalent - spot now; it shrinks in step with the time left (0 at expiry)."""
    now_px = price(S + basis, K, T, r, sigma, opt)
    at_once = price(target + basis, K, T, r, sigma, opt)
    left = T - dt
    later = price(target + basis * left / T, K, left, r, sigma, opt) if left > MIN_T else max(
        target - K if opt == CE else K - target, 0.0)
    return {"price": later, "change": later - now_px, "move": at_once - now_px, "decay": later - at_once}


def must_reach_within(S, target, K, T, r, sigma, opt=CE, basis=0.0):
    """How long (years) NIFTY can take to reach `target` and the option still be worth at least today's price.
    None = it loses even if reached at once; T = it still gains when reached at expiry."""
    now_px = price(S + basis, K, T, r, sigma, opt)

    def worth(dt):
        return target_row(S, target, K, T, dt, r, sigma, opt, basis)["price"]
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


# ---------------------------------------------------------------------------------------------- Black-76 / time
TRADING_DAYS = 252
SESSION_MINUTES = 375                  # 09:15-15:30


def black76_price(F, K, T, r, sigma, opt=CE) -> float:
    """Black-76 on the forward F (discounted at r). Equals price(spot_equiv(F, T, r), ...)."""
    v = sigma * sqrt(T)
    d1 = (log(F / K) + v * v / 2.0) / v
    d2 = d1 - v
    disc = exp(-r * T)
    if opt == CE:
        return disc * (F * norm_cdf(d1) - K * norm_cdf(d2))
    return disc * (K * norm_cdf(-d2) - F * norm_cdf(-d1))


def spot_equiv(F, T, r) -> float:
    """The spot that Black-Scholes (no dividends) needs to price like Black-76 on F."""
    return F * exp(-r * T)


def implied_forward(rows: dict, S, T, r, n=3):
    """The forward the option chain prices in, by put-call parity: F = K + (C - P) * e^(rT), averaged over the n
    strikes nearest S that have both LTPs. rows: {strike: {"CE": {"ltp"}, "PE": {"ltp"}}}. None if none has both."""
    fs = []
    for k in sorted(rows or {}, key=lambda k: abs(k - S)):
        c, p = (rows[k].get(CE) or {}).get("ltp"), (rows[k].get(PE) or {}).get("ltp")
        if c and p:
            fs.append(k + (c - p) * exp(r * T))
            if len(fs) >= n:
                break
    return sum(fs) / len(fs) if fs else None


def trading_minutes(start: datetime, end: datetime, is_trading_day=None) -> float:
    """Market minutes (09:15-15:30 on trading days) between start and end (naive or aware, IST wall clock)."""
    from datetime import timedelta
    trading = _trading(is_trading_day)
    start, end = start.replace(tzinfo=None), end.replace(tzinfo=None)
    total = 0.0
    d = start.date()
    while d <= end.date():
        if trading(d):
            a = max(start, datetime.combine(d, OPEN_TIME))
            b = min(end, datetime.combine(d, EXPIRY_TIME))
            if b > a:
                total += (b - a).total_seconds() / 60.0
        d += timedelta(days=1)
    return total


def trading_years(now: datetime, expiry_date, is_trading_day=None) -> float:
    """Trading time to expiry 15:30 in years (TRADING_DAYS x 375 market minutes); never below MIN_T."""
    if isinstance(expiry_date, str):
        expiry_date = datetime.strptime(expiry_date, "%Y-%m-%d").date()
    mins = trading_minutes(now, datetime.combine(expiry_date, EXPIRY_TIME), is_trading_day)
    return max(mins / (TRADING_DAYS * SESSION_MINUTES), MIN_T)


def add_trading_years(start: datetime, years: float, is_trading_day=None) -> datetime:
    """The moment `years` of trading time after start (only market minutes count); the inverse of trading_years.
    A result exactly at a close stays at that 15:30."""
    from datetime import timedelta
    trading = _trading(is_trading_day)
    left = years * TRADING_DAYS * SESSION_MINUTES
    t = next_open(start, trading)
    while True:
        close = datetime.combine(t.date(), EXPIRY_TIME)
        avail = (close - t).total_seconds() / 60.0
        if left <= avail:
            return t + timedelta(minutes=left)
        left -= avail
        t = next_open(close, trading)


# ---------------------------------------------------------- expected move (points / day) and historical volatility
def points_to_sigma(points, S) -> float:
    """A daily move of `points` (one trading day, one standard deviation) at index level S -> yearly sigma
    (decimal): points / S * sqrt(252)."""
    return points / S * sqrt(TRADING_DAYS)


def sigma_to_points(sigma, S) -> float:
    """Yearly sigma (decimal) -> the one-trading-day move in points at index level S."""
    return sigma * S / sqrt(TRADING_DAYS)


def hist_vol(closes, n):
    """Close-to-close historical volatility over the last n daily returns (needs n + 1 closes), annualised with
    sqrt(252); sample standard deviation of ln(close / previous close). None if there are too few closes."""
    closes = [c for c in (closes or []) if c and c > 0]
    if n < 2 or len(closes) < n + 1:
        return None
    rets = [log(b / a) for a, b in zip(closes[-n - 1:-1], closes[-n:])]
    mean = sum(rets) / n
    var = sum((x - mean) ** 2 for x in rets) / (n - 1)
    return sqrt(var) * sqrt(TRADING_DAYS)


# ---------------------------------------------------------------------------------- trigger -> target (decision 82)
MEDIAN_Z = 0.6744897501960817          # N^-1(0.75): the touch chance is 50 % when distance = MEDIAN_Z x 1 sd


def hit_chance(S, distance, t, sigma) -> float:
    """Chance NIFTY touches a level `distance` points away within t years (no drift; reflection rule:
    2 x (1 - N(distance / (S x sigma x sqrt t)))). 1 for distance 0, 0 for no time."""
    d = abs(distance)
    if d == 0:
        return 1.0
    if t <= 0 or not sigma or sigma <= 0:
        return 0.0
    return min(1.0, 2.0 * (1.0 - norm_cdf(d / (S * sigma * sqrt(t)))))


def median_hit_years(S, distance, sigma) -> float:
    """The time (years) by which NIFTY has a 50 % chance of touching a level `distance` points away."""
    return (abs(distance) / (MEDIAN_Z * S * sigma)) ** 2


def trigger_plan(S, trigger, target, K, T, r, sigma, dts, basis=0.0, hit_sigma=None, hit_ts=None) -> dict:
    """Now -> trigger -> target for one strike. sigma = {CE: s, PE: s} (each leg's vol). The trigger is taken as
    reached soon (no decay before it); the target is reached dt years from now for each dt in dts.
    Returns {"up", "win", "lose", "now": {CE, PE}, "trigger": {CE, PE},
             "rows": [{"dt", "chance", CE: {price, decay}, PE: {price, decay}}]};
    chance = the touch chance from the trigger to the target within hit_ts[i] (default dt; the page passes market
    time, as NIFTY moves only while the market is open), at hit_sigma (default: the gaining leg's vol)."""
    up = target >= trigger
    out = {"up": up, "win": CE if up else PE, "lose": PE if up else CE,
           "now": {o: price(S + basis, K, T, r, sigma[o], o) for o in (CE, PE)},
           "trigger": {o: target_row(S, trigger, K, T, 0.0, r, sigma[o], o, basis)["price"] for o in (CE, PE)},
           "rows": []}
    for i, dt in enumerate(dts):
        th = hit_ts[i] if hit_ts is not None else dt
        row = {"dt": dt, "chance": hit_chance(trigger, target - trigger, th, hit_sigma or sigma[out["win"]])}
        for o in (CE, PE):
            t = target_row(S, target, K, T, dt, r, sigma[o], o, basis)
            row[o] = {"price": t["price"], "decay": t["decay"]}
        out["rows"].append(row)
    return out
