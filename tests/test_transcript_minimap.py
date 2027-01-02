"""transcript_minimap: one coloured cell per message, its settings, and a click that scrolls to a message."""

from __future__ import annotations

import importlib.util
import unittest
from unittest import mock

from minimal.core.context import Transcript

from support import ROOT, ItemTest, text_reply, tool_reply

ITEM = "widgets/transcript_minimap.py"


def load_module():
    spec = importlib.util.spec_from_file_location("marketplace_transcript_minimap_under_test", ROOT / ITEM)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class TranscriptMinimapTest(ItemTest):
    def setUp(self):
        super().setUp()
        self.module = load_module()

    # --- the kind of a block ----------------------------------------------------

    def test_kind_follows_the_message_shape(self):
        kind = self.module.kind
        result = lambda **kw: {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "a", **kw}]}
        call = {"role": "assistant", "content": [{"type": "tool_use", "id": "a", "name": "x", "input": {}}]}
        cases = [
            (({"role": "user", "content": "hi"},), "user"),
            (({"role": "assistant", "content": [{"type": "text", "text": "ok"}]},), "assistant"),
            (({"role": "assistant", "content": "ok"},), "assistant"),
            ((result(content="x"),), "tool_ok"),
            ((result(content="x", is_error=True),), "tool_error"),
            ((call,), "tool"),
            ((call, True), "tool_pending"),
            (({"role": "system", "content": "s"},), "other"),
        ]
        for args, expected in cases:
            with self.subTest(args):
                self.assertEqual(kind(*args), expected)

    def test_calls_with_text_are_an_assistant_message(self):
        message = {"role": "assistant", "content": [{"type": "text", "text": "let me"}, {"type": "tool_use", "id": "a", "name": "x", "input": {}}]}
        self.assertEqual(self.module.kind(message, True), "assistant")

    # --- colours and the glyph --------------------------------------------------

    def test_user_colours_override_only_the_kinds_they_name(self):
        merged = self.module.merge_colors({"user": "#112233", "error": "$warning"})
        self.assertEqual((merged["user"], merged["error"]), ("#112233", "$warning"))
        self.assertEqual(merged["assistant"], self.module.DEFAULT_COLORS["assistant"])
        self.assertEqual(self.module.DEFAULT_COLORS["user"], "$accent")  # the defaults are not modified

    def test_bad_colours_are_rejected_naming_the_kind(self):
        for colors, needle in (
            ({"nope": "$accent"}, "unknown kind 'nope'"),
            ({"user": "red"}, "colors.user"),
            ({"user": "#12345"}, "colors.user"),
            ({"user": 3}, "colors.user"),
        ):
            with self.subTest(colors), self.assertRaises(ValueError) as caught:
                self.module.merge_colors(colors)
            self.assertIn(needle, str(caught.exception))

    def test_glyph_must_be_one_printable_character(self):
        base = {"colors": {}, "glyph": "■"}
        self.module.check(base)
        for glyph in ("", "ab", " ", "\x1b"):
            with self.subTest(glyph), self.assertRaises(ValueError):
                self.module.check({**base, "glyph": glyph})

    # --- registration -----------------------------------------------------------

    def test_defaults_register_a_titled_collapsible_sidebar_panel(self):
        registry, errors = self.load(ITEM)
        self.assertEqual(errors, [])
        spec = registry.panels["transcript_minimap"]
        self.assertEqual((spec.area, spec.order, spec.title, spec.collapsible), ("sidebar", 0, "MAP", True))

    def test_title_area_and_order_settings_apply_and_an_empty_title_drops_the_heading(self):
        registry, errors = self.load(ITEM, title="OVERVIEW", area="left", order=7)
        self.assertEqual(errors, [])
        spec = registry.panels["transcript_minimap"]
        self.assertEqual((spec.title, spec.area, spec.order), ("OVERVIEW", "left", 7))
        registry, _ = self.load(ITEM, title="")
        self.assertIsNone(registry.panels["transcript_minimap"].title)

    def test_enabled_false_registers_nothing(self):
        registry, errors = self.load(ITEM, enabled=False)
        self.assertEqual((errors, registry.panels), ([], {}))

    def test_bad_settings_are_reported_and_name_the_item(self):
        for values in (
            {"colors": {"user": "red"}},
            {"colors": {"bogus": "$accent"}},
            {"glyph": "ab"},
            {"cols": 0},
            {"cols": 41},
            {"max_rows": -1},
            {"area": "nowhere"},
        ):
            with self.subTest(values):
                _, errors = self.load(ITEM, **values)
                self.assertEqual(len(errors), 1, errors)
                self.assertIn("widgets/transcript_minimap", errors[0])


class DrawingTest(ItemTest):
    def after(self, settings, *replies):
        """An app that had one turn per text reply, and ``(heading, grid)`` of its map."""
        app = self.make_app(ITEM, list(replies), settings=settings)
        app.registry.register_tool("echo", lambda input, ctx: "ok")
        app.registry.register_tool("fail", lambda input, ctx: 1 / 0)
        self.assertIsNone(app.registry.panels["transcript_minimap"].render(app.context))  # nothing to map yet
        for _ in range(sum(reply.stop_reason == "end_turn" for reply in replies)):
            self.run_turn(app, "hi")
        return app, *app.registry.panels["transcript_minimap"].render(app.context).children

    def test_one_cell_per_message_in_the_colour_of_its_kind(self):
        calls = [tool_reply("echo", {}, id="a"), tool_reply("fail", {}, id="b"), text_reply("done")]
        _, heading, grid = self.after({"colors": {"user": "#ff0000"}, "glyph": "#", "cols": 4}, *calls)
        self.assertEqual([[("6 messages", "dim")]], heading.props["lines"])
        self.assertEqual(4, grid.props["columns"])
        styles = ["#ff0000", "$dim", "$success", "$dim", "$error", "$foreground"]
        self.assertEqual([[("#", style)] for style in styles], grid.props["cells"])

    def test_max_rows_keeps_the_newest_and_a_click_still_finds_its_message(self):
        app, heading, grid = self.after({"cols": 4, "max_rows": 1}, text_reply("1"), text_reply("2"), text_reply("3"))
        self.assertEqual([[("6 messages", "dim")]], heading.props["lines"])
        self.assertEqual(2, len(grid.props["cells"]))  # the row of messages 4 and 5
        with mock.patch.object(Transcript, "scroll_to") as scroll:
            grid.on_event(app.context, 1)
        scroll.assert_called_once_with(5)


if __name__ == "__main__":
    unittest.main()
