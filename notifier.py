"""
notifier.py - alert texts. The engine turns them into events; every open browser tab shows them as a toast
and a browser notification (see app.py).
"""


def nth_text(n) -> str:
    """2 -> '2nd today' (a repeat support on the same strike); '' for the first."""
    n = int(n or 1)
    if n <= 1:
        return ""
    suf = "th" if 10 <= n % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{suf} today"


def support_label(e: dict) -> str:
    how = "failed breakdown" if e.get("rule") == 1 else "touch and go"
    rep = f" | {nth_text(e.get('nth'))} on this strike" if nth_text(e.get("nth")) else ""
    return (f"{e.get('index', 'NIFTY')} BEP Support {e['opt']}: {e['strike']} | BEP {e['bep']:.2f} | "
            f"close {e['close']:.2f} | {e['time']} ({how}){rep}")


def cross_label(e: dict) -> str:
    """BEP Pair cross signal (pair_cross.py): one leg closed above its BEP, the other below its BEP."""
    up, dn = e["up"], e["dn"]
    also = f" | also {', '.join(e['also'])}" if e.get("also") else ""
    return (f"{e.get('index', 'NIFTY')} BEP Pair cross {e['time']}: BUY {up['strike']}{up['opt']} (closed "
            f"{up['close']:.2f} above BEP {up['bep']:.2f}) | opponent {dn['strike']}{dn['opt']} closed "
            f"{dn['close']:.2f} below BEP {dn['bep']:.2f} | ATM {e.get('atm')}{also}")


# ---- short toast texts (PR #36): the full labels above go to the Log; the tables show BEP, close and time ----
_RULE = {1: "failed breakdown", 2: "touch and go"}


def support_short(alerts: list) -> list:
    """One short line per side for all support alerts of one scan, e.g. '⭐ Support PE: 26200, 26100 · touch and go'."""
    out = []
    for opt in ("CE", "PE"):
        es = [e for e in alerts if e["opt"] == opt]
        if not es:
            continue
        rules = {_RULE.get(e.get("rule"), "touch and go") for e in es}
        def name(e):
            return f"{e['strike']}" + (f" ({nth_text(e.get('nth'))})" if nth_text(e.get("nth")) else "")
        if len(es) == 1:
            rep = f" · {nth_text(es[0].get('nth'))}" if nth_text(es[0].get("nth")) else ""
            out.append(f"⭐ Support {es[0]['strike']}{opt} · {rules.pop()}{rep}")
        elif len(rules) == 1:
            out.append(f"⭐ Support {opt}: {', '.join(name(e) for e in es)} · {rules.pop()}")
        else:
            out.append(f"⭐ Support {opt}: " + ", ".join(
                f"{e['strike']} ({_RULE.get(e.get('rule'), 'touch and go')})" for e in es))
    return out


def cross_short(e: dict) -> str:
    up, dn = e["up"], e["dn"]
    return f"Pair cross: BUY {up['strike']}{up['opt']} · opp {dn['strike']}{dn['opt']}"


def common_short(r: dict) -> str:
    if r.get("kind") == "pair":
        return f"Pair {r['ce_strike']}CE/{r['pe_strike']}PE: {r['opt']} triggered → Place order"
    return f"{r['strike']}{r['opt']} triggered → Place order"


def common_label(r: dict) -> str:
    if r.get("trig_how") == "ltp":                    # Trigger on live LTP
        if r.get("kind") == "pair":
            opp = "PE" if r["opt"] == "CE" else "CE"
            line = (r["pe_price"] if r["opt"] == "CE" else r["ce_price"]) - r["buffer"]
            return (f"{r['index']} PAIR {r['ce_strike']}CE/{r['pe_strike']}PE: {r['strike']}{r['opt']} LTP above "
                    f"{r['price']:g} (LTP {r['trig_close']:.2f} at {r['trig_time']}) with {opp} LTP below {line:g}. "
                    "Use Place order to trade.")
        return (f"{r['index']} {r['strike']}{r['opt']} LTP above common price {r['price']:g}: "
                f"LTP {r['trig_close']:.2f} at {r['trig_time']}. Use Place order to trade.")
    if r.get("kind") == "pair":
        opp = "PE" if r["opt"] == "CE" else "CE"
        line = (r["pe_price"] if r["opt"] == "CE" else r["ce_price"]) - r["buffer"]
        return (f"{r['index']} PAIR {r['ce_strike']}CE/{r['pe_strike']}PE: {r['strike']}{r['opt']} closed above "
                f"{r['price']:g} (close {r['trig_close']:.2f} at {r['trig_time']}, {r['tf']} min) with {opp} below "
                f"{line:g}. Use Place order to trade.")
    return (f"{r['index']} {r['strike']}{r['opt']} closed above common price {r['price']:g}: "
            f"close {r['trig_close']:.2f} at {r['trig_time']} ({r['tf']} min). Use Place order to trade.")
