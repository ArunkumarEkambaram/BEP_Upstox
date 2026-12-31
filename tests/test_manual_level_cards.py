"""Manual Entry must build all four level cards (decisions 105, 108): Near BEP, Sniper Levels, Recent meetings, Support / resistance.
A source check (app.py is not imported): a build call lost inside a comment once hid the Near BEP card."""
import ast
import pathlib
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent


class ManualLevelCards(unittest.TestCase):
    def test_manual_page_builds_four_inline_cards(self):
        tree = ast.parse((ROOT / "app.py").read_text(encoding="utf-8"))
        page = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == "manual_page")
        built = set()
        for c in ast.walk(page):
            if (isinstance(c, ast.Call) and isinstance(c.func, ast.Attribute) and c.func.attr == "build"
                    and isinstance(c.func.value, ast.Name)
                    and any(k.arg == "inline" and getattr(k.value, "value", None) is True for k in c.keywords)):
                built.add(c.func.value.id)
        self.assertEqual(built, {"near_float", "sniper_float", "meeting_float", "sr_float"})


if __name__ == "__main__":
    unittest.main()
