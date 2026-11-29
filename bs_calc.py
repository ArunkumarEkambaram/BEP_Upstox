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
