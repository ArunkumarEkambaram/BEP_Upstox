"""Colour themes (user, 2 Dec 2026): Dark (the original look) and two soft light themes taken from the
user's mockups: Soft Cobalt ("Soft / System") and Ember (clay). (Amber was removed the same day: too close
to Ember; a browser that chose it gets Ember.)

Display only. Each theme is a set of CSS variables on <body> (class "theme-<name>"); the light themes also get
the class "bep-soft", which turns on the soft look (ivory background, raised rounded cards, pill buttons, inset
inputs, fat switches, uppercase section titles, the Inter font in static/fonts). The Quasar colour classes used
across the pages (text-green-5, bg-red-10, ...) were picked for the dark background; in the light themes they
are mapped to darker shades of the same meaning (profit green, loss red, warning amber, info blue), so green /
red / amber keep their meaning in every theme. The choice is remembered per browser (app.storage.user).
"""
DEFAULT = "dark"
DEFAULT_LIGHT = "cobalt"

# name -> label, description, dark (Quasar dark mode), CSS variables
THEMES = {
    "dark": {
        "label": "Dark",
        "desc": "The original dark look.",
        "dark": True,
        "vars": {
            "--q-primary": "#3b82f6",
            "--bep-bg": "#0b1220", "--bep-surface": "#111a2e", "--bep-header": "#0f172a",
            "--bep-chip": "#1e293b", "--bep-chip-open": "#14532d", "--bep-edge": "#1e293b",
            "--bep-text": "#ffffff", "--bep-muted": "#94a3b8", "--bep-nav-fg": "#60a5fa",
            "--bep-nav-bg": "rgba(59,130,246,.18)",
            "--bep-pos": "#4ade80", "--bep-neg": "#f87171", "--bep-warn": "#fbbf24",
        },
    },
    "cobalt": {
        "label": "Soft Cobalt",
        "desc": "Ivory with a cobalt-blue accent. Green, red and amber keep their trading meaning.",
        "dark": False,
        "vars": {
            "--q-primary": "#1453e0",
            "--bep-bg": "#f3f0eb", "--bep-surface": "#f7f5f1", "--bep-inset": "#ebe7e0",
            "--bep-header": "#f3f0eb", "--bep-chip": "#e9e5de", "--bep-chip-open": "#d9efdd",
            "--bep-edge": "rgba(40,35,25,.07)", "--bep-shade": "rgba(120,105,85,.20)",
            "--bep-text": "#1d2230", "--bep-muted": "#6b6f7a",
            "--bep-nav-fg": "#1453e0", "--bep-nav-bg": "rgba(20,83,224,.10)", "--bep-accent-soft": "#5b9bf5",
            "--bep-pos": "#15803d", "--bep-neg": "#c62828", "--bep-warn": "#b45309",
            "--bep-orange": "#c2410c", "--bep-info": "#1d4ed8",
        },
    },
    "ember": {
        "label": "Ember (clay)",
        "desc": "Warm ivory with a clay accent. Note: the accent is close to loss red / warning orange.",
        "dark": False,
        "vars": {
            "--q-primary": "#c0563b",
            "--bep-bg": "#f5f0eb", "--bep-surface": "#f9f6f2", "--bep-inset": "#eee8e1",
            "--bep-header": "#f5f0eb", "--bep-chip": "#ece5dd", "--bep-chip-open": "#dcefdf",
            "--bep-edge": "rgba(50,30,20,.07)", "--bep-shade": "rgba(130,95,75,.20)",
            "--bep-text": "#26221f", "--bep-muted": "#75695f",
            "--bep-nav-fg": "#b04a30", "--bep-nav-bg": "rgba(192,86,59,.11)", "--bep-accent-soft": "#f2bfa4",
            "--bep-pos": "#15803d", "--bep-neg": "#c62828", "--bep-warn": "#b45309",
            "--bep-orange": "#c2410c", "--bep-info": "#1d4ed8",
        },
    },
}
OPTIONS = {k: v["label"] for k, v in THEMES.items()}


RENAMED = {"amber": "ember"}                              # Amber removed (user, 2 Dec: same as Ember)


def normal(name) -> str:
    """A known theme name (an unknown / missing one = Dark; a removed one = its replacement)."""
    name = RENAMED.get(name, name)
    return name if name in THEMES else DEFAULT


def is_dark(name) -> bool:
    return THEMES[normal(name)]["dark"]


def toggled(name, last_light=None) -> str:
    """The header light / dark button: Dark -> the last light theme used (Soft Cobalt at first), light -> Dark."""
    if is_dark(name):
        return last_light if last_light in THEMES and not is_dark(last_light) else DEFAULT_LIGHT
    return DEFAULT


def body_classes(name) -> str:
    name = normal(name)
    return f"theme-{name}" + ("" if is_dark(name) else " bep-soft")


ALL_BODY_CLASSES = " ".join(sorted({c for n in THEMES for c in body_classes(n).split()}))

# Quasar / Tailwind colour classes used on the pages -> the light themes' readable colour of the same meaning.
LIGHT_TEXT = {
    "var(--bep-pos)": ["text-green-2", "text-green-4", "text-green-5", "text-green-6"],
    "var(--bep-neg)": ["text-red-2", "text-red-4", "text-red-5", "text-red-6"],
    "var(--bep-warn)": ["text-amber-5", "text-amber-6"],
    "var(--bep-orange)": ["text-orange-4", "text-orange-5", "text-orange-6", "text-deep-orange-4"],
    "var(--bep-info)": ["text-blue-4", "text-blue-5"],
    "var(--bep-muted)": ["text-grey-5"],
}
LIGHT_BG = {
    "#dcefdf": ["bg-green-10"],
    "#f9e0dd": ["bg-red-10"],
}


def _vars_css() -> str:
    out = []
    for name, t in THEMES.items():
        # --q-primary needs !important: ui.colors / Quasar set it inline on <body>
        body = "; ".join(f"{k}: {v}" + (" !important" if k == "--q-primary" else "") for k, v in t["vars"].items())
        out.append(f"  body.theme-{name} {{ {body}; }}")
    return "\n".join(out)


def _map_css() -> str:
    out = []
    for colour, classes in LIGHT_TEXT.items():
        # not on badges / chips: their text colour goes with their own filled background (e.g. "Buy")
        sel = ", ".join(f"body.bep-soft .{c}:not(.q-badge):not(.q-chip)" for c in classes)
        out.append(f"  {sel} {{ color: {colour} !important; }}")
    for colour, classes in LIGHT_BG.items():
        sel = ", ".join(f"body.bep-soft .{c}" for c in classes)
        out.append(f"  {sel} {{ background: {colour} !important; }}")
    return "\n".join(out)


SOFT_CSS = """
  @font-face { font-family: 'InterBEP'; font-style: normal; font-display: swap; font-weight: 100 900;
               src: url('/static/fonts/inter-latin-wght.woff2') format('woff2-variations'),
                    url('/static/fonts/inter-latin-wght.woff2') format('woff2'); }
  body.bep-soft { --bep-shadow: 6px 6px 16px var(--bep-shade), -6px -6px 14px rgba(255,255,255,.85);
                  --bep-shadow-sm: 3px 3px 8px var(--bep-shade), -3px -3px 7px rgba(255,255,255,.8);
                  --bep-shadow-in: inset 2px 2px 5px var(--bep-shade), inset -2px -2px 5px rgba(255,255,255,.85);
                  background: var(--bep-bg); color: var(--bep-text);
                  font-family: 'InterBEP', 'Inter', system-ui, -apple-system, 'Segoe UI', Roboto, sans-serif; }
  body.bep-soft .q-layout, body.bep-soft .q-page-container { background: var(--bep-bg); }
  /* drawer + nav */
  body.bep-soft .q-drawer { background: var(--bep-bg); box-shadow: 4px 0 14px var(--bep-shade); }
  body.bep-soft .nav-item { border-radius: 999px; font-size: 14px; letter-spacing: -.005em; }
  /* cards: raised, rounded, no hard border */
  body.bep-soft .q-card { background: var(--bep-surface); color: var(--bep-text); border-radius: 18px;
                          border: 1px solid var(--bep-edge); box-shadow: var(--bep-shadow); }
  body.bep-soft .q-card .q-card { box-shadow: var(--bep-shadow-sm); border-radius: 14px; }
  body.bep-soft .q-dialog .q-card { border-radius: 20px; }
  body.bep-soft .q-table__card { background: var(--bep-surface); }
  body.bep-soft .q-table th { color: var(--bep-muted); font-size: 11px; font-weight: 600;
                              text-transform: uppercase; letter-spacing: .07em; }
  body.bep-soft .q-table tbody td { border-color: var(--bep-edge); }
  body.bep-soft .q-table thead tr, body.bep-soft .q-table tbody td { border-color: rgba(40,35,25,.08); }
  body.bep-soft .q-expansion-item .q-item { border-radius: 12px; }
  body.bep-soft .q-menu, body.bep-soft .q-select__dialog { background: var(--bep-surface); border-radius: 12px;
                                                           box-shadow: var(--bep-shadow); }
  /* buttons: pills; filled ones softly raised */
  body.bep-soft .q-btn:not(.q-btn--round) { border-radius: 999px; }
  body.bep-soft .q-btn:not(.q-btn--round) .q-focus-helper { border-radius: 999px; }
  body.bep-soft .q-btn--standard:before { box-shadow: var(--bep-shadow-sm); border-radius: inherit; }
  body.bep-soft .q-btn-group { border-radius: 999px; }
  body.bep-soft .q-btn-group .q-btn { border-radius: 0; }
  body.bep-soft .q-btn-group > .q-btn:first-child { border-radius: 999px 0 0 999px; }
  body.bep-soft .q-btn-group > .q-btn:last-child { border-radius: 0 999px 999px 0; }
  body.bep-soft .q-btn-toggle { box-shadow: var(--bep-shadow-in); background: var(--bep-inset); }
  /* inputs: inset fields */
  body.bep-soft .q-field--standard .q-field__control, body.bep-soft .q-field--filled .q-field__control {
      background: var(--bep-inset); border-radius: 12px; padding: 0 10px; box-shadow: var(--bep-shadow-in); }
  body.bep-soft .q-field--standard .q-field__control:before,
  body.bep-soft .q-field--standard .q-field__control:after,
  body.bep-soft .q-field--filled .q-field__control:before,
  body.bep-soft .q-field--filled .q-field__control:after { display: none; }
  body.bep-soft .q-field--focused .q-field__control { box-shadow: var(--bep-shadow-in), 0 0 0 2px var(--q-primary); }
  body.bep-soft .q-field--outlined .q-field__control { border-radius: 12px; }
  body.bep-soft .q-field--error .q-field__control { box-shadow: var(--bep-shadow-in), 0 0 0 2px var(--bep-neg); }
  body.bep-soft .q-field__bottom { padding-left: 10px; }
  /* switches: fat pill track, thumb inside */
  body.bep-soft .q-toggle__track { top: 0; height: 100%; margin: 0; border-radius: 999px; opacity: 1;
                                   background: #d6d1c9; box-shadow: var(--bep-shadow-in); }
  body.bep-soft .q-toggle__inner--truthy .q-toggle__track { background: var(--q-primary); }
  body.bep-soft .q-toggle__thumb:after { top: 15%; left: 15%; right: 15%; bottom: 15%; background: #fff !important;
                                         box-shadow: 0 1px 3px rgba(0,0,0,.3); }
  body.bep-soft .q-toggle__thumb:before { display: none; }
  /* number boxes: no native up / down arrows (a white block on the inset field); arrow keys still step */
  body.bep-soft input[type=number]::-webkit-inner-spin-button,
  body.bep-soft input[type=number]::-webkit-outer-spin-button { -webkit-appearance: none; margin: 0; }
  body.bep-soft input[type=number] { -moz-appearance: textfield; appearance: textfield; }
  /* header: compact like Dark so it stays on one line */
  body.bep-soft .bep-header .q-badge { padding: 2px 6px; font-weight: 500; }
  body.bep-soft .bep-header .q-btn:not(.q-btn--round) { padding: 2px 10px; }
  body.bep-soft .bep-header { font-family: Roboto, -apple-system, 'Segoe UI', sans-serif; }
  body.bep-soft .q-checkbox__bg { border-radius: 6px; }
  /* tabs, badges, chips */
  body.bep-soft .q-tab { text-transform: none; }
  body.bep-soft .q-tab--active { color: var(--q-primary); }
  body.bep-soft .q-badge { border-radius: 999px; padding: 3px 9px; font-weight: 600; }
  body.bep-soft .q-chip { border-radius: 999px; }
  /* header */
  body.bep-soft .bep-header { box-shadow: 0 4px 14px var(--bep-shade); }
  body.bep-soft .bep-header .q-btn--standard:before { box-shadow: var(--bep-shadow-sm); }
  /* titles */
  body.bep-soft .page-title { font-weight: 300; letter-spacing: .14em; text-transform: uppercase; }
  body.bep-soft .sec-title { font-size: 13px; font-weight: 600; letter-spacing: .14em; text-transform: uppercase; }
  body.bep-soft .stat-label { letter-spacing: .12em; opacity: .7; }
  /* status cards keep their meaning */
  body.bep-soft .om-trig { background: rgba(34,197,94,0.12) !important; border-color: #16a34a !important; }
  body.bep-soft .om-fail { border-color: #c62828 !important; }
  body.bep-soft .bep-header .q-badge { box-shadow: 0 1px 3px rgba(0,0,0,.15); }
"""

# Shared rules (all themes) that read the variables, so the dark theme looks as before.
BASE_CSS = """
  .bep-header { background: var(--bep-header); color: var(--bep-text); border-bottom: 1px solid var(--bep-edge); }
  .bep-hchip { background: var(--bep-chip); }
  .bep-hchip-open { background: var(--bep-chip-open); }
  .nav-active { background: var(--bep-nav-bg); color: var(--bep-nav-fg); font-weight: 600; }
  .nav-group-active { color: var(--bep-nav-fg); font-weight: 600; }
  .bep-pos { color: var(--bep-pos); }
  .bep-neg { color: var(--bep-neg); }
  /* one field style everywhere (decision 109, like Manual Entry): the label always sits above the box (never a
     placeholder inside it), boxes / dropdowns are 42 px high, plain boxes 120 px wide unless the page sets a
     width (w-full, flex, ...) and every toggle pill is 42 px high */
  .q-field--labeled { margin-top: 32px; }
  .q-field--labeled .q-field__label { position: absolute; top: auto !important; bottom: calc(100% + 4px);
      left: 0 !important; transform: none !important; font-size: 12px !important; line-height: 14px !important;
      max-width: 100%; white-space: normal; opacity: .75; }
  body.bep-soft .q-field--labeled .q-field__label { left: -10px !important; }
  .q-field:not(.q-textarea) .q-field__control { height: 42px; min-height: 42px; }
  .q-field--labeled:not(.q-textarea) .q-field__control-container { padding-top: 0 !important; }
  .q-field--labeled:not(.q-textarea) .q-field__native, .q-field--labeled:not(.q-textarea) .q-field__prefix,
  .q-field--labeled:not(.q-textarea) .q-field__suffix { padding-top: 0 !important; padding-bottom: 0 !important;
      min-height: 0; align-items: center; }
  .q-field:not(.q-textarea) .q-field__append, .q-field:not(.q-textarea) .q-field__prepend { height: 42px; }
  .q-field.w-20, .q-field.w-24, .q-field.w-28, .q-field.w-32, .q-field.w-36, .q-field.w-40, .q-field.w-44,
  .q-field.w-48 { width: 120px; }
  .q-select.w-20, .q-select.w-24, .q-select.w-28, .q-select.w-32, .q-select.w-36, .q-select.w-40, .q-select.w-44,
  .q-select.w-48 { width: 210px; }
  .q-btn-toggle .q-btn { min-height: 42px; }
"""


def css() -> str:
    """The <style> block for every theme (added once per page)."""
    # The colour mapping goes in NiceGUI's "overrides" layer: Quasar's !important colour classes sit in a later
    # layer ("quasar_importants"), and for !important rules an earlier layer wins over a later / unlayered one.
    return ("<style>\n" + _vars_css() + "\n" + BASE_CSS + SOFT_CSS
            + "  @layer overrides {\n" + _map_css() + "\n  }\n</style>")
