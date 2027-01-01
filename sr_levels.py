"""
sr_levels.py - option-price support / resistance levels (user, 31 Dec 2026, decision 108).

For the CE and PE of ATM -N .. ATM +N (the same strikes as the CE / PE meeting page) the CLOSED 5-minute candles of the
day are scanned for prices the option was REJECTED from again and again (decision 108, rule reworked 31 Dec):
    a touch is a turn: a bar whose high (resistance) / low (support) lies beyond the BODIES of the 2 bars before and after it
    (decision 119: not their wicks, so one spike next to it doesn't hide it). It counts at its own close when the bar closed back
    from its tip by at least the zone, else 2 bars later (decision 121: the level must show right after the 2nd touch);
    turns within the zone of one price (TOL points or TOL_PCT % of the price, whichever is more) are one level, but a
    new touch counts only when price has pulled away from the level by 2 zones since the previous touch and the touches are
    at least GAP minutes apart. A level needs MIN_TOUCHES touches. A bar closing more than a zone beyond it BREAKS it; a later
    bar that comes back to it from the other side and closes on that side FLIPS it (resistance now support or the reverse):
    the count starts again in the new role (the old touches are kept as "prior"), so the row shows only the touches of what
    it does now. Otherwise it is Holding.
Where the CE and the PE of one strike have opposite levels (CE support + PE resistance, or the reverse) within TOL
of each other, both rows carry the tag "CE / PE agree" (the 25100 CE support / PE resistance at 137 on 31 Dec).
Pure helpers; the engine feeds the 1-minute candles (Engine.refresh_meeting). Display only: no alerts, no orders.
"""
from datetime import datetime, timedelta

TOL = 3.0            # points: how close a wick must come to the level (defaults, boxes on the CE / PE meeting page)
TOL_PCT = 1.5        # ... or this % of the level, whichever is larger (options at 200-300 need more than 3 points)
MIN_TOUCHES = 2
GAP_MIN = 5          # minutes between two counted touches
BAR_MIN = 5
FRESH_MIN = 30       # a level touched within this many minutes shows in the tables next to the main ones (decision 121)
PIVOT = 2            # a touch is a turn: the highest / lowest of this many bars before and after it


def bars(candles, now=None, size=BAR_MIN, forming=False):
    """1-minute candles [ts, o, h, l, c, ...] -> closed `size`-minute bars [{"time": "HH:MM", "t": datetime, "o", "h", "l", "c"}]
    in time order. A bar is closed when its whole interval has passed (`now`, naive IST); minutes are rolled up as they come.
    forming=True also returns the bar still running, as it stands now."""
    groups = {}
    for c in candles or []:
        try:
            ts = str(c[0])
            start = datetime.fromisoformat(ts[:19])
            o, h, l, cl = float(c[1]), float(c[2]), float(c[3]), float(c[4])
        except (TypeError, ValueError, IndexError):
            continue
        b0 = start.replace(minute=start.minute - start.minute % size, second=0, microsecond=0)
        groups.setdefault(b0, []).append((start, o, h, l, cl))
    out = []
    n = now.replace(tzinfo=None) if now is not None else None
    for b0 in sorted(groups):
        if n is not None and not forming and b0 + timedelta(minutes=size) > n:
            continue
        g = sorted(groups[b0])
        out.append({"time": b0.strftime("%H:%M"), "t": b0, "o": g[0][1], "h": max(x[2] for x in g),
                    "l": min(x[3] for x in g), "c": g[-1][4]})
    return out


def last_close(candles):
    """The close of the newest 1-minute candle, None without candles."""
    return float(max(candles, key=lambda c: str(c[0]))[4]) if candles else None


def _minutes(a, b):
    return (b - a).total_seconds() / 60.0


def zone(price, tol=TOL, pct=TOL_PCT):
    """Half-width of a level's zone: tol points, or pct % of the price when that is more."""
    return max(tol, abs(price) * pct / 100.0)


def _mean(xs):
    return sum(xs) / len(xs)


def find(bar_list, tol=TOL, min_touches=MIN_TOUCHES, gap=GAP_MIN, pct=TOL_PCT, k=PIVOT):
    """Levels of one option from its closed bars. A touch is a TURN: a bar whose high (resistance) or low (support) is
    beyond the bodies of the k bars before and after it . It is known at once when the
    bar closed back from its tip by the zone (a quick rejection), else k bars later. Price must have pulled away
    from the level (2 zones) since the previous touch, else it is the same rejection, not a new one.
    -> [{"role": "R" | "S" (what it does now; the last role when broken), "price", "touches", "hits": [(time, price)],
    "first", "last", "past": bars since the first touch whose wick went more than a zone past it, "status": "Holding" | "Broken" | "Flipped", "at", "flipped", "prior": touches it had in its old role,
    "prior_role"}], strongest first."""
    tol0 = tol
    levels = []

    def price(lv):
        return _mean([e for _, e in lv["hits"]]) if lv["hits"] else lv["p0"]

    for t, b in enumerate(bar_list):
        for lv in levels:                                          # break / flip of existing levels
            p = price(lv)
            z = zone(p, tol0, pct)
            if lv["state"] == "live":
                if (b["c"] > p + z) if lv["role"] == "R" else (b["c"] < p - z):
                    lv["state"], lv["at"] = "broken", b["time"]
            elif lv["state"] == "broken":                          # a retest from the other side that holds = flipped
                res = lv["role"] == "R"                            # a broken resistance is retested from above
                if (abs(b["l"] - p) <= z and b["c"] >= p) if res else (abs(b["h"] - p) <= z and b["c"] <= p):
                    lv["prior"], lv["prior_role"] = len(lv["hits"]), lv["role"]
                    lv["p0"] = p
                    lv["role"] = "S" if res else "R"
                    lv["hits"] = [(t, b["l"] if res else b["h"])]
                    lv["state"], lv["flipped"], lv["at"] = "live", True, b["time"]
        # the bar k back, confirmed by the bars since, and the newest bar when it turned back by itself (decision 121)
        for i, role in [(x, r) for x in dict.fromkeys((t - k, t)) if x >= 1 for r in ("R", "S")]:
            # the wick tip against the neighbours' BODIES (decision 119): a spike on a bar next to it doesn't hide a touch
            body = max if role == "R" else min
            ext = bar_list[i]["h" if role == "R" else "l"]
            before = [body(x["o"], x["c"]) for x in bar_list[max(0, i - k):i]]
            after = [body(x["o"], x["c"]) for x in bar_list[i + 1:i + k + 1]]
            if role == "R":
                turn = all(x < ext for x in before) and all(x <= ext for x in after)
            else:
                turn = all(x > ext for x in before) and all(x >= ext for x in after)
            if not turn or (i == t and abs(ext - bar_list[i]["c"]) < zone(ext, tol0, pct)):
                continue
            if any(lv["role"] == role and any(j == i for j, _ in lv["hits"]) for lv in levels):
                continue                                           # counted already at its own close
            best = None
            for lv in levels:
                p = price(lv)
                if lv["state"] == "live" and lv["role"] == role and abs(ext - p) <= zone(p, tol0, pct):
                    if best is None or abs(ext - p) < abs(ext - price(best)):
                        best = lv
            if best is None:
                levels.append({"role": role, "state": "live", "hits": [(i, ext)], "p0": ext, "prior": 0, "prior_role": None,
                               "flipped": False, "at": ""})
                continue
            p = price(best)
            li, le = best["hits"][-1]
            if i <= li:                                            # a flip's retest touch can be newer than this turn
                continue
            far = 2 * zone(p, tol0, pct)
            if role == "R":
                pulled = min(x["l"] for x in bar_list[li:i + 1]) <= le - far
            else:
                pulled = max(x["h"] for x in bar_list[li:i + 1]) >= le + far
            if pulled and _minutes(bar_list[li]["t"], bar_list[i]["t"]) >= gap:
                best["hits"].append((i, ext))
    out = []
    kept = []
    for lv in sorted(levels, key=lambda v: (-len(v["hits"]), v["hits"][-1][0])):
        if len(lv["hits"]) < min_touches:
            continue
        p = price(lv)
        if any(k_["role"] == lv["role"] and (k_["state"] == "broken") == (lv["state"] == "broken")
               and abs(p - price(k_)) <= zone(max(p, price(k_)), tol0, pct) for k_ in kept):
            continue                                               # near-duplicate: the stronger level only
        kept.append(lv)
    for lv in kept:
        hits = [(bar_list[i]["time"], round(e, 2)) for i, e in lv["hits"]]
        p, z = price(lv), zone(price(lv), tol0, pct)
        span = bar_list[lv["hits"][0][0]:]
        past = sum(1 for x in span if (x["h"] > p + z if lv["role"] == "R" else x["l"] < p - z))
        status = "Broken" if lv["state"] == "broken" else ("Flipped" if lv["flipped"] else "Holding")
        out.append({"role": lv["role"], "price": round(round(price(lv) / 0.05) * 0.05, 2), "touches": len(hits),
                    "hits": hits, "times": [x[0] for x in hits], "first": hits[0][0], "last": hits[-1][0], "past": past,
                    "status": status, "at": lv["at"], "flipped": lv["flipped"], "prior": lv["prior"],
                    "prior_role": lv["prior_role"]})
    out.sort(key=lambda r: (-r["touches"], r["last"]))
    return out


def role(row):
    """What the level does NOW (R / S); None when it is broken."""
    return None if row["status"] == "Broken" else row["role"]


def build(raw, ltps, now, tol=TOL, min_touches=MIN_TOUCHES, gap=GAP_MIN, pct=TOL_PCT, old=()):
    """raw: {(strike, "CE" | "PE"): 1-minute candles}; ltps: {(strike, opt): ltp}. -> rows, one per level:
    {"strike", "opt", "kind", "role", "price", "touches", "first", "last", "status", "at", "agree", "ltp", "dist", "main"}.
    Per option at most ONE support and ONE resistance row has main = True: the standing (Holding / Flipped) level of that
    role with the most touches, less the bars that went past it since its first touch (a CE / PE agree level first; ties: more touches, then
    the latest last touch). Strikes in `old` (tracked earlier today, now out of range) never get a main level.
    fresh = True: a standing level touched in the last FRESH_MIN minutes, shown next to the main ones (decision 121).
    early = True: a level that reached its touches only through the candle still forming; it can vanish at the close. Every other level (weaker, older or broken) has main = False
    and goes to the page's folded "Earlier levels" list. Rows are sorted strike, CE before PE, resistance before support."""
    rows = []
    for (k, o), cand in raw.items():
        ltp = ltps.get((k, o))
        found = []
        closed = find(bars(cand, now), tol, min_touches, gap, pct)
        running = bars(cand, now, forming=True)
        early = [lv for lv in find(running, tol, min_touches, gap, pct)
                 if lv["status"] != "Broken" and lv["last"] == running[-1]["time"]
                 and not any(c["role"] == lv["role"] and c["status"] != "Broken"
                             and abs(c["price"] - lv["price"]) <= zone(max(c["price"], lv["price"]), tol, pct) for c in closed)]
        for lv in closed + early:
            ago = _minutes(datetime.combine(now.date(), datetime.strptime(lv["last"], "%H:%M").time()), now) - BAR_MIN
            found.append({"strike": k, "opt": o, "old": k in old, "early": any(lv is e for e in early),
                          "fresh": k not in old and lv["status"] != "Broken" and ago <= FRESH_MIN, **{x: lv[x] for x in ("flipped", "prior", "prior_role", "hits", "past", "price", "touches", "first", "last", "status", "at")},
                          "kind": lv["role"], "role": role(lv), "agree": False, "ltp": ltp, "main": False,
                          "dist": None if ltp is None else round(ltp - lv["price"], 2)})
        rows += found
    for a in rows:                                                      # CE / PE agree: opposite roles, same price
        if a["role"] is None or a["opt"] != "CE":
            continue
        for b in rows:
            if (b["opt"] == "PE" and b["strike"] == a["strike"] and b["role"] is not None and b["role"] != a["role"]
                    and abs(a["price"] - b["price"]) <= zone(max(a["price"], b["price"]), tol, pct)):
                a["agree"] = b["agree"] = True
    for k_o in {(r["strike"], r["opt"]) for r in rows}:                 # one main level per role: agree first, then touches
        for r_ in ("R", "S"):
            stand = [x for x in rows if (x["strike"], x["opt"]) == k_o and x["role"] == r_ and not x["early"]]
            if stand and k_o[0] not in old:
                max(stand, key=lambda x: (x["agree"], x["touches"] - x["past"], x["touches"], x["last"]))["main"] = True
    rows.sort(key=lambda r: (r["strike"], r["opt"] != "CE", r["role"] != "R" if r["role"] else True, -r["touches"]))
    return rows


def short(rows, limit=6):
    """The small table: the main levels (one support and one resistance per option) and the fresh ones, the latest last touch
    first (user, 1 Jan 2027; same time: nearest to the option's price first), at most `limit`."""
    live = [r for r in rows if r["main"] or r.get("fresh")]
    live.sort(key=lambda r: (abs(r["dist"]) if r["dist"] is not None else 1e9, -r["touches"]))
    live.sort(key=lambda r: r["last"], reverse=True)               # stable: the order above stays within one time
    return live[:limit]


def label(r):
    """'Support' / 'Resistance': the role now, or the last role of a broken level."""
    return {"S": "Support", "R": "Resistance"}[r["kind"]]
