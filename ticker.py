"""
ticker.py - the scrolling ticker under the header (user, 2 Dec 2026; like the Dext T3 bar).

NIFTY (the scan's LTP / change) and GIFT NIFTY (gift_nifty.py, + the gap vs NIFTY) always come first, then up to
config.TICKER_MAX items of your own (index / stock / future, found on Setup › Ticker with the Upstox instrument
search and saved in settings.json "ticker"). Their prices: one full-quote call for all of them every
config.TICKER_SECONDS in market hours (Engine.refresh_ticker), every TICKER_CLOSED_SECONDS outside. Pure helpers.
"""
import html

import config


def add_item(items: list, key: str, label: str):
    """(new list, error or None): appends {"key", "label"}; refuses a duplicate or the 11th."""
    if not key:
        return items, "Pick an instrument first."
    if any(t["key"] == key for t in items):
        return items, f"{label} is already in the ticker."
    if len(items) >= config.TICKER_MAX:
        return items, f"The ticker holds at most {config.TICKER_MAX} items: remove one first."
    return items + [{"key": key, "label": label.strip()[:40] or key}], None


def remove_item(items: list, key: str) -> list:
    return [t for t in items if t["key"] != key]


def entry(label, ltp, chg, extra=""):
    """One ticker entry {"label", "ltp", "chg", "pct", "extra"} (chg / pct None when unknown)."""
    pct = None
    if ltp is not None and chg is not None:
        base = float(ltp) - float(chg)
        pct = chg / base * 100 if base else None
    return {"label": label, "ltp": ltp, "chg": chg, "pct": pct, "extra": extra}


def entries(nifty_ltp, nifty_chg, gift_ltp, gift_chg, gift_gap, items, quotes) -> list:
    out = [entry("Nifty 50", nifty_ltp, nifty_chg),
           entry("GIFT NIFTY", gift_ltp, gift_chg,
                 extra=f"{gift_gap:+,.2f} vs NIFTY" if gift_gap is not None else "")]
    for t in items:
        q = quotes.get(t["key"]) or {}
        out.append(entry(t["label"], q.get("ltp"), q.get("net_change")))
    return out


def html_of(rows) -> str:
    parts = []
    for r in rows:
        cls = "" if r["chg"] is None else ("up" if r["chg"] >= 0 else "dn")
        ltp = f"{r['ltp']:,.2f}" if r["ltp"] is not None else "--"
        chg = (f'<span class="{cls}">{r["chg"]:+,.2f}' + (f" ({r['pct']:+.2f}%)" if r["pct"] is not None else "")
               + "</span>") if r["chg"] is not None else ""
        extra = f'<span class="x">{html.escape(r["extra"])}</span>' if r["extra"] else ""
        parts.append(f'<span class="it"><b>{html.escape(r["label"])}</b> {ltp} {chg}{extra}</span>')
    return "".join(parts)


CSS = """<style>
.bep-ticker { width: 100%; display: flex; align-items: center; gap: 4px; padding: 2px 8px 3px 16px;
  border-top: 1px solid var(--bep-edge, #1e293b); font-size: 13px; }
.bep-tick-view { flex: 1; overflow: hidden; white-space: nowrap; min-width: 0;
  mask-image: linear-gradient(90deg, transparent 0, #000 24px, #000 calc(100% - 24px), transparent 100%); }
.bep-tick-track { display: inline-flex; white-space: nowrap; animation: bep-tick 40s linear infinite;
  font-variant-numeric: tabular-nums; }
.bep-tick-view:hover .bep-tick-track, .bep-tick-track.paused { animation-play-state: paused; }
.bep-tick-track .seg { display: inline-flex; }
.bep-tick-track .it { padding: 0 22px 0 0; }
.bep-tick-track .it b { font-weight: 600; margin-right: 4px; }
.bep-tick-track .up { color: var(--bep-pos, #4ade80); } .bep-tick-track .dn { color: var(--bep-neg, #f87171); }
.bep-tick-track .x { opacity: .65; font-size: 11px; margin-left: 6px; }
@keyframes bep-tick { from { transform: translateX(0); } to { transform: translateX(-50%); } }
</style>
<script>
window.bepTicker = function (html) {
  const t = document.getElementById('bep-tick-track');
  if (!t) return;
  t.innerHTML = '<span class="seg">' + html + '</span><span class="seg">' + html + '</span>';
  const w = t.firstChild.scrollWidth, d = Math.max(15, w / 55), old = parseFloat(t.dataset.d || 0);
  if (!old || Math.abs(d - old) / old > 0.25) { t.style.animationDuration = d + 's'; t.dataset.d = d; }
};
window.bepTickerPause = function (on) {
  const t = document.getElementById('bep-tick-track'); if (t) t.classList.toggle('paused', on);
};
</script>"""
