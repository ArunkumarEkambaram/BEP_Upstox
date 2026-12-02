"""
page_memory.py - what you typed on a page, remembered until the app restarts (user, 1 Dec 2026).

Kept in the app's memory (no file, a few KB), shared by every browser (PC and phone): leave a page and come back,
and the strike / prices / levels are still there. A restart (or deploy/update.sh) clears it. Each page / form has
its own store (`store("bs_strike")`); "Clear inputs" empties it.

`keep(element, store, key)` restores an input from the store and remembers every change. Overrides of a live price
(spot, LTP, NIFTY / GIFT now) use `mark_override` so a remembered one shows in orange.
"""
_MEM = {}


def store(name: str) -> dict:
    return _MEM.setdefault(name, {})


def clear(name: str):
    _MEM.pop(name, None)


def _options(el):
    opts = getattr(el, "options", None)
    if opts is None:
        return None
    return list(opts.keys()) if isinstance(opts, dict) else list(opts)


def keep(el, name: str, key: str, after=None):
    """Restore el's value from store `name` (if remembered and still a valid option), then remember each change.
    `after(value)` runs after a restore (e.g. to refresh an LTP)."""
    mem = store(name)
    if key in mem:
        v = mem[key]
        opts = _options(el)
        if opts is None or v in opts:
            el.set_value(v)
            if after:
                after(v)
    el.on_value_change(lambda e: store(name).__setitem__(key, e.value))   # store(): survives a clear()
    return el


def clear_and_reload(*names):
    """'Clear inputs' / 'Clear form': forget these stores and rebuild the page fresh."""
    from nicegui import ui
    for n in names:
        clear(n)
    ui.navigate.reload()


def mark_override(box, on=None):
    """Orange label + 'override' suffix while an override box holds a value. Call once when the box is made: it
    updates itself when you leave the box (blur), not on every key, because changing the props re-renders the
    box and a format like %.2f then rewrote '2' to '2.00' while typing (user, 2 Dec: Spot showed 2.005)."""
    on = box.value not in (None, "") if on is None else on
    state = bool(on)
    if getattr(box, "_ovr_state", None) != state:
        box._ovr_state = state
        if state:
            box.props('label-color=orange-6 color=orange-6 suffix="override"')
        else:
            box.props(remove="label-color color suffix")
    if not getattr(box, "_ovr_hooked", False):
        box._ovr_hooked = True
        box.on("blur", lambda _e, b=box: mark_override(b))
    return box
