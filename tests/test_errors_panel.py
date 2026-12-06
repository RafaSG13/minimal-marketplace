"""errors_panel: the ring buffer of failures, the rows the panel draws, the /errors clear command and its settings."""

from __future__ import annotations

import contextlib
import importlib.util
import io
import unittest
from types import SimpleNamespace

from support import ROOT, ItemTest

ITEM = "widgets/errors_panel.py"


def load_module():
    spec = importlib.util.spec_from_file_location("marketplace_errors_panel_under_test", ROOT / ITEM)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def text(lines):
    return [row if isinstance(row, str) else "".join(p if isinstance(p, str) else p[0] for p in row) for row in lines]


class ErrorsPanelTest(ItemTest):
    def setUp(self):
        super().setUp()
        self.module = load_module()

    def test_ring_buffer_drops_oldest_and_merges_repeats(self):
        entries = []
        for source, message in [("bash", "a"), ("bash", "a"), ("read", "b"), ("edit", "c"), ("bash", "d")]:
            self.module.record(entries, source, message, 3)
        self.assertEqual([(e["source"], e["count"]) for e in entries], [("read", 1), ("edit", 1), ("bash", 1)])
        self.module.record(entries, "bash", "d", 3)
        self.assertEqual(entries[-1]["count"], 2)

    def test_rows_newest_first_with_count_and_clipping(self):
        entries = []
        self.module.record(entries, "read", "old", 5)
        for _ in range(3):
            self.module.record(entries, "bash", "x" * 100, 5)
        lines = self.module.format_rows(entries, 5, 30)
        self.assertEqual(lines[0], [("4 errors", "dim")])
        newest = lines[1]
        self.assertEqual(newest[0][0], "bash")
        self.assertEqual(newest[1][0], " ×3")
        self.assertLessEqual(sum(len(p if isinstance(p, str) else p[0]) for p in newest), 30)
        self.assertTrue(newest[2].endswith("…"))
        self.assertEqual(lines[2][0][0], "read")

    def test_limit_shows_only_latest_rows(self):
        entries = []
        for i in range(4):
            self.module.record(entries, f"t{i}", "m", 10)
        lines = self.module.format_rows(entries, 2, 30)
        self.assertEqual([row[0][0] for row in lines[1:]], ["t3", "t2"])

    def test_hidden_when_empty(self):
        self.assertIsNone(self.module.format_rows([], 5, 30))

    def test_control_characters_become_spaces(self):
        entries = []
        self.module.record(entries, "bash", "boom\x1b[2J\nnext\x00", 5)
        self.assertEqual(entries[0]["message"], "boom [2J next")

    def test_events_and_clear_command(self):
        registry, errors = self.load(ITEM)
        self.assertEqual(errors, [])
        ctx = self.ctx()
        for handler in registry._handlers["tool_result"]:
            handler({"name": "bash", "input": {}, "output": "bad", "is_error": True, "ctx": ctx})
            handler({"name": "read", "input": {}, "output": "fine", "is_error": False, "ctx": ctx})
        for handler in registry._handlers["provider_error"]:
            handler(
                {"ctx": ctx, "error": RuntimeError("429"), "attempt": 1, "provider": "p", "model": "m", "nested": False}
            )
        panel = next(iter(registry.panels.values()))
        lines = panel.render(ctx)
        self.assertEqual([row[0][0] for row in lines[1:]], ["provider", "bash"])
        with contextlib.redirect_stdout(io.StringIO()):
            registry.commands["errors"].run("clear", ctx)
        self.assertIsNone(panel.render(ctx))

    def test_the_panel_is_named_after_the_item(self):
        registry, errors = self.load(ITEM)
        self.assertEqual((errors, list(registry.panels)), ([], ["errors_panel"]))

    def test_errors_and_clear_ask_for_a_redraw(self):
        registry, _ = self.load(ITEM)
        redraws = []
        ctx = SimpleNamespace(invalidate=lambda: redraws.append(1))
        tool_error = {"name": "bash", "input": {}, "output": "bad", "is_error": True, "ctx": ctx}
        provider_error = {
            "ctx": ctx, "error": RuntimeError("429"), "attempt": 1, "provider": "p", "model": "m", "nested": False,
        }
        for handler in registry._handlers["tool_result"]:
            handler({**tool_error, "is_error": False})
            self.assertEqual(redraws, [])
            handler(tool_error)
        for handler in registry._handlers["provider_error"]:
            handler(provider_error)
        self.assertEqual(len(redraws), 2)
        with contextlib.redirect_stdout(io.StringIO()):
            registry.commands["errors"].run("clear", ctx)
            self.assertEqual(len(redraws), 3)
            registry.commands["errors"].run("", ctx)  # only reports: nothing changed
        self.assertEqual(len(redraws), 3)

    def test_defaults_register_a_titled_collapsible_sidebar_panel(self):
        registry, errors = self.load(ITEM)
        self.assertEqual(errors, [])
        panel = next(iter(registry.panels.values()))
        self.assertEqual((panel.area, panel.title, panel.collapsible, panel.order), ("sidebar", "ERRORS", True, 0))

    def test_title_area_order_settings_apply_and_empty_title_drops_the_heading(self):
        registry, errors = self.load(ITEM, title="OOPS", area="left", order=4)
        self.assertEqual(errors, [])
        panel = next(iter(registry.panels.values()))
        self.assertEqual((panel.title, panel.area, panel.order), ("OOPS", "left", 4))
        registry, _ = self.load(ITEM, title="")
        self.assertIsNone(next(iter(registry.panels.values())).title)

    def test_enabled_false_registers_nothing(self):
        registry, errors = self.load(ITEM, enabled=False)
        self.assertEqual((errors, registry.panels, "errors" in registry.commands), ([], {}, False))

    def test_a_bad_ignore_pattern_is_reported_and_names_the_item(self):
        _, errors = self.load(ITEM, ignore=["("])
        self.assertEqual(len(errors), 1)
        self.assertIn("widgets/errors_panel", errors[0])

    def test_errors_panel_settings(self):
        ctx = self.ctx()
        registry, errors = self.load(ITEM, ignore=["denied"], include_provider=False, newest_first=False)
        self.assertEqual(errors, [])
        for handler in registry._handlers["tool_result"]:
            handler({"name": "bash", "input": {}, "output": "Permission denied", "is_error": True, "ctx": ctx})
            handler({"name": "edit", "input": {}, "output": "boom", "is_error": True, "ctx": ctx})
            handler({"name": "read", "input": {}, "output": "oops", "is_error": True, "ctx": ctx})
        for handler in registry._handlers["provider_error"]:
            handler(
                {"ctx": ctx, "error": RuntimeError("429"), "attempt": 1, "provider": "p", "model": "m", "nested": False}
            )
        lines = text(next(iter(registry.panels.values())).render(ctx))
        self.assertEqual([row.split()[0] for row in lines[1:]], ["edit", "read"])


if __name__ == "__main__":
    unittest.main()
