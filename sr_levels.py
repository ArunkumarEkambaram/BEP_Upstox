"""
sr_levels.py - option-price support / resistance levels (user, 31 Dec 2026, decision 108).

For the CE and PE of ATM -N .. ATM +N (the same strikes as the CE / PE meeting page) the CLOSED 5-minute candles of the
day are scanned for prices the option turned back from more than once:
    RESISTANCE at L: a candle's HIGH came within TOL points of L and the candle closed at or below L (turned back down).
    SUPPORT at L:    a candle's LOW came within TOL points of L and the candle closed at or above L (turned back up).
A level needs MIN_TOUCHES touches; two touches count only when they are at least GAP minutes apart (candles right next to
each other are one test, not two). A candle that closes more than TOL beyond the level BREAKS it (status Broken, the
time of the break). After a break, a later candle that comes back to the level from the other side and closes on that
side makes it "Flipped" (broken resistance now holding as support, or the reverse). Otherwise it is "Holding".
Where the CE and the PE of one strike have opposite levels (CE support + PE resistance, or the reverse) within TOL
of each other, both rows carry the tag "CE / PE agree" (the 25100 CE support / PE resistance at 137 on 31 Dec).
Pure helpers; the engine feeds the 1-minute candles (Engine.refresh_meeting). Display only: no alerts, no orders.
"""
from datetime import datetime, timedelta

TOL = 3.0            # points: how close a wick must come to the level (defaults, boxes on the CE / PE meeting page)
TOL_PCT = 2.5        # ... or this % of the level, whichever is larger (options at 200-300 need more than 3 points)
MIN_TOUCHES = 2
GAP_MIN = 10         # minutes between two counted touches
BAR_MIN = 5


def bars(candles, now=None, size=BAR_MIN):
    """1-minute candles [ts, o, h, l, c, ...] -> closed `size`-minute bars [{"time": "HH:MM", "t": datetime, "o", "h", "l", "c"}]
    in time order. A bar is closed when its whole interval has passed (`now`, naive IST); minutes are rolled up as they come."""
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
        if n is not None and b0 + timedelta(minutes=size) > n:
            continue
        g = sorted(groups[b0])
        out.append({"time": b0.strftime("%H:%M"), "t": b0, "o": g[0][1], "h": max(x[2] for x in g),
                    "l": min(x[3] for x in g), "c": g[-1][4]})
    return out


def _minutes(a, b):
    return (b - a).total_seconds() / 60.0


def zone(price, tol=TOL, pct=TOL_PCT):
    """Half-width of a level's zone: tol points, or pct % of the price when that is more."""
    return max(tol, abs(price) * pct / 100.0)


def find(bar_list, tol=TOL, min_touches=MIN_TOUCHES, gap=GAP_MIN, pct=TOL_PCT):
    """Levels of one option from its closed bars. -> [{"kind": "R" | "S", "price", "touches", "times", "first", "last",
    "status": "Holding" | "Broken" | "Flipped", "at": time of the break / flip or ""}], strongest first."""
    out = []
    tol0 = tol
    for kind in ("R", "S"):
        levels = []
        for b in bar_list:
            ext = b["h"] if kind == "R" else b["l"]
            for lv in levels:                                          # break / flip of existing levels
                p = lv["price"]
                tol = zone(p, tol0, pct)
                beyond = b["c"] > p + tol if kind == "R" else b["c"] < p - tol
                if lv["state"] == "live" and beyond:
                    lv["state"], lv["at"] = "broken", b["time"]
                elif lv["state"] == "flipped":                         # a flipped level can break again, on its new side
                    if (b["c"] < p - tol) if kind == "R" else (b["c"] > p + tol):
                        lv["state"], lv["at"], lv["was_flipped"] = "broken", b["time"], True
                elif lv["state"] == "broken":                          # a retest from the other side flips it
                    other = b["l"] if kind == "R" else b["h"]
                    held = b["c"] >= p if kind == "R" else b["c"] <= p
                    if abs(other - p) <= tol and held:
                        lv["state"], lv["at"] = "flipped", b["time"]
            turned = b["c"] < ext if kind == "R" else b["c"] > ext      # closed back away from the wick
            best = None
            for lv in levels:                                          # touch of a live level (nearest one)
                if lv["state"] != "live":
                    continue
                p = lv["price"]
                ok = abs(ext - p) <= zone(p, tol0, pct) and (b["c"] <= p if kind == "R" else b["c"] >= p)
                if ok and (best is None or abs(ext - p) < abs(ext - best["price"])):
                    best = lv
            if best is not None:
                if _minutes(best["t"][-1], b["t"]) >= gap:
                    best["t"].append(b["t"])
                    best["times"].append(b["time"])
                    best["ext"].append(ext)
                    best["n"] += 1
                    best["price"] = sum(best["ext"]) / len(best["ext"])
            elif turned:
                levels.append({"price": ext, "t": [b["t"]], "times": [b["time"]], "ext": [ext], "n": 1, "state": "live",
                               "at": ""})
        kept = []
        for lv in sorted(levels, key=lambda v: (-v["n"], v["times"][-1])):      # near-duplicates: the stronger level only
            if lv["n"] >= min_touches and not any(abs(lv["price"] - k["price"]) <= zone(max(lv["price"], k["price"]), tol0, pct) and
                                                  (lv["state"] == "broken") == (k["state"] == "broken") for k in kept):
                kept.append(lv)
        for lv in kept:
            out.append({"flipped": lv.get("was_flipped", False) or lv["state"] == "flipped", "kind": kind,
                        "price": round(round(lv["price"] / 0.05) * 0.05, 2), "touches": lv["n"],
                        "times": lv["times"], "first": lv["times"][0], "last": lv["times"][-1],
                        "status": {"live": "Holding", "broken": "Broken", "flipped": "Flipped"}[lv["state"]],
                        "at": lv["at"]})
    out.sort(key=lambda r: (-r["touches"], r["last"]))
    return out


def role(row):
    """What the level does NOW: a Flipped level is the other kind (resistance that held as support). A Broken one: None."""
    if row["status"] == "Broken":
        return None
    if row["status"] == "Flipped":
        return "S" if row["kind"] == "R" else "R"
    return row["kind"]


def build(raw, ltps, now, tol=TOL, min_touches=MIN_TOUCHES, gap=GAP_MIN, pct=TOL_PCT):
    """raw: {(strike, "CE" | "PE"): 1-minute candles}; ltps: {(strike, opt): ltp}. -> rows, one per level:
    {"strike", "opt", "kind", "role", "price", "touches", "first", "last", "status", "at", "agree", "ltp", "dist", "main"}.
    Per option at most ONE support and ONE resistance row has main = True: the standing (Holding / Flipped) level of that
    role with the most touches (a CE / PE agree level first; ties: the latest last touch). Every other level (weaker, older or broken) has main = False
    and goes to the page's folded "Earlier levels" list. Rows are sorted strike, CE before PE, resistance before support."""
    rows = []
    for (k, o), cand in raw.items():
        ltp = ltps.get((k, o))
        found = []
        for lv in find(bars(cand, now), tol, min_touches, gap, pct):
            found.append({"strike": k, "opt": o, **{x: lv[x] for x in ("kind", "flipped", "price", "touches", "first", "last", "status", "at")},
                          "role": role(lv), "agree": False, "ltp": ltp, "main": False,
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
            stand = [x for x in rows if (x["strike"], x["opt"]) == k_o and x["role"] == r_]
            if stand:
                max(stand, key=lambda x: (x["agree"], x["touches"], x["last"]))["main"] = True
    rows.sort(key=lambda r: (r["strike"], r["opt"] != "CE", r["role"] != "R" if r["role"] else True, -r["touches"]))
    return rows


def short(rows, limit=6):
    """The small table: the main levels (one support and one resistance per option), nearest to the option's price first, at most `limit`."""
    live = [r for r in rows if r["main"]]
    live.sort(key=lambda r: (abs(r["dist"]) if r["dist"] is not None else 1e9, -r["touches"]))
    return live[:limit]


def label(r):
    """'Support' / 'Resistance' for the level's role now; a broken level keeps its old kind in brackets."""
    names = {"S": "Support", "R": "Resistance"}
    if r["role"] is None:                                  # broken: the role it had last (a flipped one was the other kind)
        k = {"S": "R", "R": "S"}[r["kind"]] if r.get("flipped") else r["kind"]
        return names[k]
    return names[r["role"]]
