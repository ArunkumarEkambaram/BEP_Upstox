"""Manual Entry sections per order mode (Live / Dry run, Sandbox when used). app.py is not imported: the two
small functions are taken out of its source and run with fake engine / config."""
import ast
import pathlib
import types
import unittest

import brokers

ROOT = pathlib.Path(__file__).resolve().parent.parent


def load(current, orders):
    src = (ROOT / "app.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    fns = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name in ("card_order_mode", "mode_sections")]
    ns = {"brokers": brokers, "config": types.SimpleNamespace(BROKER_MODE=current),
          "engine": types.SimpleNamespace(row_order=lambda r: orders.get(r.get("order_id")),
                                          order_mode=lambda o: o["mode"])}
    exec(compile(ast.Module(body=fns, type_ignores=[]), "app.py", "exec"), ns)
    return ns["mode_sections"]


class ModeSections(unittest.TestCase):
    def test_cards_go_by_order_mode_and_unplaced_by_current(self):
        orders = {1: {"mode": "live"}, 2: {"mode": "dry"}}
        rows = [{"id": 1, "order_id": 1}, {"id": 2, "order_id": 2}, {"id": 3}]
        secs = load("dry", orders)(rows)
        self.assertEqual([m for m, _ in secs], ["dry", "live"])          # current first, sandbox hidden
        self.assertEqual([r["id"] for r in dict(secs)["dry"]], [2, 3])
        self.assertEqual([r["id"] for r in dict(secs)["live"]], [1])

    def test_sandbox_shown_only_when_used(self):
        orders = {1: {"mode": "sandbox"}}
        secs = load("live", orders)([{"id": 1, "order_id": 1}])
        self.assertEqual([m for m, _ in secs], ["live", "dry", "sandbox"])


if __name__ == "__main__":
    unittest.main()
