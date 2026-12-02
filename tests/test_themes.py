"""Unit tests for the colour themes (themes.py, user 2 Dec 2026)."""
import os
import re
import unittest

import themes


class ThemeTests(unittest.TestCase):
    def test_four_themes_dark_first(self):
        self.assertEqual(list(themes.THEMES), ["dark", "cobalt", "ember"])
        self.assertTrue(themes.is_dark("dark"))
        for n in ("cobalt", "ember"):
            self.assertFalse(themes.is_dark(n))

    def test_unknown_is_dark(self):
        self.assertEqual(themes.normal(None), "dark")
        self.assertEqual(themes.normal("neon"), "dark")
        self.assertEqual(themes.normal("ember"), "ember")
        self.assertEqual(themes.normal("amber"), "ember")              # removed theme -> Ember

    def test_toggle(self):
        self.assertEqual(themes.toggled("dark"), "cobalt")              # first time: Soft Cobalt
        self.assertEqual(themes.toggled("dark", "ember"), "ember")      # the last light theme
        self.assertEqual(themes.toggled("dark", "dark"), "cobalt")
        self.assertEqual(themes.toggled("ember", "ember"), "dark")

    def test_body_classes(self):
        self.assertEqual(themes.body_classes("dark"), "theme-dark")
        self.assertEqual(themes.body_classes("ember"), "theme-ember bep-soft")
        self.assertEqual(set(themes.ALL_BODY_CLASSES.split()),
                         {"theme-dark", "theme-cobalt", "theme-ember", "bep-soft"})

    def test_every_theme_sets_the_shared_variables(self):
        dark_keys = set(themes.THEMES["dark"]["vars"])
        light_keys = set(themes.THEMES["cobalt"]["vars"])
        for n, t in themes.THEMES.items():
            self.assertTrue(dark_keys <= set(t["vars"]), n)
            if not t["dark"]:
                self.assertEqual(set(t["vars"]), light_keys, n)

    def test_css_uses_only_defined_variables(self):
        css = themes.css()
        defined = set()
        for t in themes.THEMES.values():
            defined |= set(t["vars"])
        defined |= set(re.findall(r"(--bep-[a-z-]+):", themes.SOFT_CSS))
        used = set(re.findall(r"var\((--[a-z-]+)", css))
        self.assertEqual(used - defined - {"--q-primary"}, set())
        for n in themes.THEMES:
            self.assertIn(f"body.theme-{n} {{", css)
        self.assertIn("body.bep-soft .text-green-5:not(.q-badge)", css)               # profit green stays readable on ivory

    def test_font_file_present(self):
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        self.assertTrue(os.path.isfile(os.path.join(root, "static", "fonts", "inter-latin-wght.woff2")))


if __name__ == "__main__":
    unittest.main()
