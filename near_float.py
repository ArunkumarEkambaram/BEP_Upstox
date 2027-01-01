"""
near_float.py - the floating Near BEP mini panel (user, 2 Dec 2026).

A small panel inside the app page (not a separate window, not a modal): it floats above every page, the page
behind it stays clickable, it can be dragged by its title bar and stays open while you move between pages.
macOS-style buttons: red = close, yellow = minimise (title bar only), green = larger text. Open / closed,
minimised, larger and the position are remembered per browser (app.storage.user). The header icon opens /
closes it. Content: the 4 rows of BEP Support > Near BEP (CE / PE closest above and below their BEP), with only
Strike, its BEP and LTP - BEP (green / red = above / below the BEP); clicking a row adds a Market Manual Entry card for it (not placed) and opens
Manual Entry. Data from Engine.near (the same 2 s refresh as the page): no Upstox calls of its own.
"""
from datetime import datetime

from nicegui import app, ui

import market_utils
import near_bep

MANUAL_PATH = "/order-management/manual-entry"
KEY = "near_float"                      # app.storage.user: {"open", "min", "big", "x", "y"}

CSS = """<style>
.bep-float { position: fixed; z-index: 6000; width: 230px; border-radius: 12px; overflow: hidden;
  background: var(--bep-surface, #111a2e); color: var(--bep-text, #fff);
  border: 1px solid var(--bep-edge, #1e293b); box-shadow: 0 10px 28px rgba(0,0,0,.35);
  font-size: 13px; user-select: none; }
.bep-float.stale table { opacity: .55; }
.bep-float.big { width: 290px; font-size: 16px; }
.bep-float-bar { display: flex; align-items: center; gap: 7px; padding: 6px 9px; cursor: move; touch-action: none;
  background: var(--bep-chip, #1e293b); }
.bep-float-title { font-size: 11px; font-weight: 600; opacity: .8; margin-left: 4px; white-space: nowrap;
  overflow: hidden; text-overflow: ellipsis; }
.bep-mac { width: 12px; height: 12px; border-radius: 50%; border: none; padding: 0; cursor: pointer;
  display: inline-flex; align-items: center; justify-content: center; font-size: 9px; line-height: 1;
  color: transparent; flex: none; }
.bep-float-bar:hover .bep-mac { color: rgba(0,0,0,.6); }
.bep-mac.close { background: #ff5f57; } .bep-mac.min { background: #febc2e; } .bep-mac.zoom { background: #28c840; }
.bep-float table { width: 100%; border-collapse: collapse; font-variant-numeric: tabular-nums; }
.bep-float td { padding: 4px 9px; }
.bep-float table.bep-sr td { padding: 4px 3px; white-space: nowrap; } .bep-float table.bep-sr td:first-child { padding-left: 9px; }
.bep-float table.bep-sr td:last-child { padding-right: 9px; }
.bep-float:has(table.bep-sr) { min-width: 250px; }
.bep-float td.d { text-align: right; font-weight: 700; }
.bep-float td.a { text-align: right; font-weight: 600; }
.bep-float tr.near td { background: rgba(245,158,11,.18); }
.bep-float tr.near td:first-child { box-shadow: inset 3px 0 0 #f59e0b; }
.bep-float .up { color: var(--bep-pos, #4ade80); } .bep-float .dn { color: var(--bep-neg, #f87171); }
.bep-float .empty { opacity: .45; }
.bep-float tr.pick { cursor: pointer; } .bep-float tr.pick:hover td { background: rgba(127,127,127,.18); }
.bep-float.bep-inline { position: relative; z-index: auto; flex: none; }
.bep-float.bep-inline, .bep-float.bep-inline.big { width: 250px; margin: 2px; box-shadow: var(--bep-shadow, 0 6px 18px rgba(0,0,0,.35)); }
.bep-float.bep-inline .bep-float-bar { cursor: default; background: transparent; border-bottom: 1px solid var(--bep-edge, #1e293b); padding: 8px 10px; }
.bep-float.bep-inline .bep-float-title { margin-left: 0; font-size: 12px; opacity: 1; }
/* Manual Entry cards showing (not Compact view, not a phone): no duplicate popup; otherwise the header popups work as on other pages */
@media (min-width: 601px) { body:has(.bep-level-row:not(.hidden)) .bep-float.bep-twin { display: none !important; } }
@media (max-width: 600px) { .bep-level-row { display: none !important; } }
.bep-float-foot { font-size: 10px; opacity: .55; padding: 2px 9px 5px; }
@media (max-width: 600px) { .bep-float { width: 200px; font-size: 12px; } .bep-float.big { width: 240px; font-size: 14px; } }
</style>
<script>
(function () {
  let d = null;
  function clamp(el) {
    const r = el.getBoundingClientRect();
    const x = Math.min(Math.max(0, r.left), Math.max(0, window.innerWidth - r.width));
    const y = Math.min(Math.max(0, r.top), Math.max(0, window.innerHeight - 34));
    el.style.left = x + 'px'; el.style.top = y + 'px';
    return [Math.round(x), Math.round(y)];
  }
  window.bepFloatClamp = function () { document.querySelectorAll('.bep-float:not(.bep-inline)').forEach(clamp); };
  document.addEventListener('pointerdown', function (e) {
    const bar = e.target.closest && e.target.closest('.bep-float-bar');
    if (!bar || e.target.closest('.bep-mac') || bar.closest('.bep-inline')) return;
    const el = bar.closest('.bep-float'), r = el.getBoundingClientRect();
    d = {el: el, dx: e.clientX - r.left, dy: e.clientY - r.top};
    try { bar.setPointerCapture(e.pointerId); } catch (_) {}
    e.preventDefault();
  });
  document.addEventListener('pointermove', function (e) {
    if (!d) return;
    d.el.style.left = (e.clientX - d.dx) + 'px'; d.el.style.top = (e.clientY - d.dy) + 'px';
  });
  document.addEventListener('pointerup', function () {
    if (!d) return;
    const el = d.el, p = clamp(el); d = null;
    emitEvent('bep_float_pos', {x: p[0], y: p[1], id: el.dataset.fid || 'near'});
  });
  window.addEventListener('resize', window.bepFloatClamp);
  // Pop out (decision 102): moves a panel into an always-on-top Document Picture-in-Picture window (Chrome / Edge,
  // localhost or https only, one window at a time); closing that window puts the panel back. Called from a click
  // (needs the user gesture), so it runs in the browser without a server round trip.
  function say(m) {
    try { Quasar.Notify.create({message: m, type: 'warning', position: 'top'}); } catch (_) { console.warn(m); }
  }
  window.bepPopOut = async function (fid) {
    const api = window.documentPictureInPicture;
    if (!api) {
      say(window.isSecureContext ? 'Pop out needs Chrome or Edge 116 or newer.'
        : 'Pop out needs the app opened on localhost or an https:// address.');
      return;
    }
    if (api.window) { api.window.close(); return; }
    const el = document.querySelector('.bep-float[data-fid="' + fid + '"]');
    if (!el) return;
    const w = Math.ceil(el.getBoundingClientRect().width) + 4, h = Math.ceil(el.getBoundingClientRect().height) + 4;
    let pip;
    try { pip = await api.requestWindow({width: Math.max(w, 300), height: Math.max(h, 160)}); }
    catch (e) { say('Could not open the pop-out window: ' + e.message); return; }
    const parent = el.parentNode, next = el.nextSibling;
    document.head.querySelectorAll('style, link[rel="stylesheet"]').forEach(function (n) {
      pip.document.head.appendChild(n.cloneNode(true));
    });
    pip.document.documentElement.className = document.documentElement.className;
    pip.document.documentElement.style.cssText = document.documentElement.style.cssText;
    pip.document.body.className = document.body.className;
    pip.document.body.style.cssText = document.body.style.cssText;
    const o = pip.document.createElement('style');
    o.textContent = 'html,body{margin:0;background:var(--bep-surface,#111a2e)} .bep-float{position:static!important;' +
      'width:auto!important;border-radius:0!important;border:0!important;box-shadow:none!important}' +
      ' .bep-float-bar{cursor:default} .bep-mac.close,.bep-mac.min,.bep-mac.pop{display:none}';
    pip.document.head.appendChild(o);
    pip.document.body.appendChild(el);
    pip.addEventListener('pagehide', function () {
      if (parent && parent.isConnected) parent.insertBefore(el, next && next.parentNode === parent ? next : null);
      window.bepFloatClamp();
    });
  };
})();
</script>"""


def last_view_stale(st: dict) -> str:
    """Footer text "last at 15:29 (30 Dec)" while the market is closed and the values are the last ones (they stay
    until the next market-hours refresh replaces them, last_view.py); "" while the market is open or no values."""
    at = (st or {}).get("at")
    if not at or market_utils.is_market_open():
        return ""
    return f"last at {at:%H:%M}" + ("" if at.date() == datetime.now(market_utils.IST).date() else f" ({at:%d %b})")


def mini_rows(st: dict) -> list:
    """Engine.near[name] -> [{"opt", "arrow", "up", "diff", "near", "empty"}] for the 4 slots."""
    out = []
    for r in (st or {}).get("rows", []):
        if r.get("diff") is None:
            above = r.get("side") == "above"
            out.append({"opt": f"-- {r['opt']}", "arrow": "▲" if above else "▼", "up": above, "diff": "--",
                        "bep": "--", "near": False, "empty": True, "strike": None, "o": r["opt"]})
            continue
        d = float(r["diff"])
        out.append({"opt": f"{r['strike']}{r['opt']}", "arrow": "▲" if d >= 0 else "▼", "up": d >= 0,
                    "bep": f"{float(r['bep']):.2f}" if r.get("bep") is not None else "--",
                    "diff": f"{d:+.2f}", "near": abs(d) <= near_bep.NEAR_PTS, "empty": False,
                    "strike": int(r["strike"]), "o": r["opt"]})
    return out


def table_html(rows: list) -> str:
    if not rows:
        return '<div class="bep-float-foot" style="padding:8px 9px">Waiting for NIFTY, the LTPs and the BEPs…</div>'

    def tr(r):
        cls = ("near " if r["near"] else "") + ("empty" if r["empty"] else "pick")
        click = "" if r["empty"] or r.get("strike") is None else (
            f' title="Add {r["opt"]} to Manual Entry (Market, not placed)"'
            f' onclick="emitEvent(\'bep_float_pick\', {{strike: {r["strike"]}, opt: \'{r["o"]}\'}})"')
        return (f'<tr class="{cls.strip()}"{click}>'
                f'<td>{r["opt"]}</td><td class="a {"up" if r["up"] else "dn"}">{r["bep"]}</td>'
                f'<td class="d {"" if r["empty"] else ("up" if r["up"] else "dn")}">{r["diff"]}</td></tr>')
    return "<table>" + "".join(tr(r) for r in rows) + "</table>"


def _state(inline=False) -> dict:
    key = KEY + "_box" if inline else KEY
    try:
        return app.storage.user.setdefault(key, {"open": False, "min": False, "big": False, "x": None, "y": None})
    except Exception:                                   # no browser storage (tests)
        return {"open": False, "min": False, "big": False, "x": None, "y": None}


def _save(s: dict, inline=False):
    try:
        app.storage.user[KEY + "_box" if inline else KEY] = dict(s)
    except Exception:
        pass


def build(engine, inline=False):
    """Creates the panel once per browser tab (call in the page root). Returns toggle() for the header icon.
    inline=True (decision 105): the same table as a fixed card on the Manual Entry page: always shown, no window buttons / drag / pop out,
    its own saved minimise / text size; the header popup is hidden there while the box shows."""
    s = _state(inline)
    pos = (f"left:{s['x']}px;top:{s['y']}px" if s.get("x") is not None
           else "left:calc(100vw - 250px);top:64px")
    panel = ui.element("div").classes("bep-float bep-inline" if inline else "bep-float bep-twin").style("" if inline else pos)
    with panel:
        with ui.element("div").classes("bep-float-bar"):
            if not inline:
                ui.html('<button class="bep-mac close" title="Close">×</button>', sanitize=False) \
                    .on("click", lambda: set_open(False))
            if not inline:
                ui.html('<button class="bep-mac min" title="Minimise">−</button>', sanitize=False) \
                    .on("click", lambda: set_min(not s.get("min")))
                ui.html('<button class="bep-mac zoom" title="Larger / smaller text">+</button>', sanitize=False) \
                    .on("click", lambda: set_big(not s.get("big")))
            title = ui.label("Near BEP").classes("bep-float-title")
        body = ui.element("div")
        with body:
            table = ui.html("", sanitize=False)
            foot = ui.label("").classes("bep-float-foot")

    def apply():
        panel.set_visibility(inline or bool(s.get("open")))
        body.set_visibility(not s.get("min"))
        if s.get("big"):
            panel.classes(add="big")
        else:
            panel.classes(remove="big")

    def set_open(v):
        s["open"] = bool(v)
        _save(s, inline)
        apply()
        if v:
            render()
            ui.run_javascript("setTimeout(() => window.bepFloatClamp && window.bepFloatClamp(), 50)")

    def set_min(v):
        s["min"] = bool(v)
        _save(s, inline)
        apply()

    def set_big(v):
        s["big"] = bool(v)
        _save(s, inline)
        apply()

    def on_pos(e):
        a = e.args if isinstance(e.args, dict) else {}
        if a.get("id", "near") != "near":            # another floating panel moved (common_float.py / sniper_float.py)
            return
        if "x" in a and "y" in a:
            s["x"], s["y"] = int(a["x"]), int(a["y"])
            _save(s, inline)
            panel.style(f"left:{s['x']}px;top:{s['y']}px")
    if not inline:
        ui.on("bep_float_pos", on_pos)

    def on_pick(e):                              # a strike clicked: a Market Manual Entry card (user, 2 Dec)
        a = e.args if isinstance(e.args, dict) else {}
        names = engine.active()
        if not names or a.get("strike") is None or a.get("opt") not in ("CE", "PE"):
            return
        r, added = engine.pick_manual(names[0], int(a["strike"]), a["opt"])
        what = f"{r['strike']}{r['opt']}"
        ui.notify(f"{what} added to Manual Entry (Market, not placed: ⚡ on the card)" if added else
                  f"{what} is already on Manual Entry (not placed yet)", type="positive" if added else "info")
        ui.navigate.to(MANUAL_PATH)
    if not inline:                                # the header panel (same client) already handles the click
        ui.on("bep_float_pick", on_pick)

    seen = {"sig": None}

    def render():
        if not (inline or s.get("open")):
            return
        names = engine.active()
        st = (engine.near.get(names[0]) if names else None) or {}
        rows = mini_rows(st)
        sig = (tuple((r["opt"], r["diff"], r["near"]) for r in rows), st.get("atm"))
        if sig != seen["sig"]:
            seen["sig"] = sig
            table.set_content(table_html(rows))
        title.set_text(f"Near BEP · ATM {st['atm']}" if st.get("atm") else "Near BEP")
        stale = last_view_stale(st)
        if stale:
            panel.classes(add="stale")
        else:
            panel.classes(remove="stale")
        foot.set_text(stale or (f"{st['at']:%H:%M:%S} · ±{near_bep.NEAR_PTS} pts amber" if st.get("at") else ""))
    apply()
    render()
    ui.timer(2.0, render)
    return lambda: set_open(not s.get("open"))
