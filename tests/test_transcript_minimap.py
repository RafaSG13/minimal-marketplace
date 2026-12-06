"""transcript_minimap: one coloured cell per message, its settings, and a click that scrolls to a block."""

from __future__ import annotations

import importlib.util
import unittest
from types import SimpleNamespace
from unittest import mock

from textual.geometry import Offset

from minimal.core import session as session_mod
from minimal.core.app import App
from minimal.core.context import Transcript
from minimal.core.host import Host
from minimal.extensions.registry import Registry
from minimal.ui.commands import register_builtin_commands
from minimal.ui.tui.app import MinimalTui
from minimal.ui.tui.composer import Composer

from support import ROOT, ItemTest, RecordingProvider, text_reply, tool_reply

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

    def test_defaults_register_a_titled_collapsible_sidebar_widget(self):
        registry, errors = self.load(ITEM)
        self.assertEqual(errors, [])
        spec = registry.widgets["transcript_minimap"]
        self.assertEqual((spec.area, spec.order, spec.title, spec.collapsible), ("sidebar", 0, "MAP", True))

    def test_title_area_and_order_settings_apply_and_an_empty_title_drops_the_heading(self):
        registry, errors = self.load(ITEM, title="OVERVIEW", area="left", order=7)
        self.assertEqual(errors, [])
        spec = registry.widgets["transcript_minimap"]
        self.assertEqual((spec.title, spec.area, spec.order), ("OVERVIEW", "left", 7))
        registry, _ = self.load(ITEM, title="")
        self.assertIsNone(registry.widgets["transcript_minimap"].title)

    def test_enabled_false_registers_nothing(self):
        registry, errors = self.load(ITEM, enabled=False)
        self.assertEqual((errors, registry.widgets), ([], {}))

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


class TranscriptMinimapTuiTest(ItemTest, unittest.IsolatedAsyncioTestCase):
    def tui(self, settings=None, replies=()):
        if settings is not None:
            self.write_settings(**{"widgets/transcript_minimap": settings})
        core = App(
            registry=Registry(),
            session=session_mod.open_session("s"),
            cwd=str(self.tmp),
            auto_approve=True,
            trust_project=True,
            register_commands=register_builtin_commands,
            extra_extensions=[str(ROOT / ITEM)],
        )
        _, errors = core.reload_extensions()
        self.assertEqual(errors, [])

        def fail(input, ctx):
            raise RuntimeError("boom")

        core.registry.register_tool("echo", lambda input, ctx: "ok")
        core.registry.register_tool("fail", fail)
        core.provider_name, core.model = "fake", "m"
        core.provider = RecordingProvider(replies)
        return core, MinimalTui(Host(core))

    async def say(self, pilot, tui, text):
        tui.query_one("#prompt", Composer).set_text(text)
        await pilot.press("enter")
        for _ in range(100):
            await pilot.pause(0.05)
            if not tui.busy:
                break
        await pilot.pause(0.2)

    @staticmethod
    def cells(minimap):
        """``(header, [style of each cell, row by row])`` of what the map draws."""
        content = minimap.render()
        header, *rows = content.plain.split("\n")
        styles = [str(span.style) for span in content.spans if content.plain[span.start : span.end].strip() == "■"]
        return header, rows, styles

    async def test_hidden_until_the_transcript_has_blocks_then_one_cell_per_block(self):
        core, tui = self.tui(replies=[tool_reply("echo", {}, id="a"), text_reply("done")])
        async with tui.run_test(size=(120, 40)) as pilot:
            minimap = tui.query_one("TranscriptMinimap")
            await pilot.pause(0.2)
            self.assertFalse(minimap.display)  # no messages: nothing to map
            await self.say(pilot, tui, "hi")
            blocks = core.messages
            header, rows, styles = self.cells(minimap)
            self.assertTrue(minimap.display)
            self.assertEqual(header, f"{len(blocks)} messages")
            self.assertEqual(len(styles), len(blocks))
            self.assertIn("$accent", styles)  # the user's message
            self.assertIn("$success", styles)  # the tool call that worked

    async def test_a_failed_tool_call_is_drawn_in_the_error_colour(self):
        core, tui = self.tui(replies=[tool_reply("fail", {}, id="a"), text_reply("done")])
        async with tui.run_test(size=(120, 40)) as pilot:
            await self.say(pilot, tui, "hi")
            self.assertIn("$error", self.cells(tui.query_one("TranscriptMinimap"))[2])

    async def test_colour_glyph_and_cols_settings_shape_the_cells(self):
        core, tui = self.tui(
            {"glyph": "#", "cols": 2, "colors": {"user": "#ff0000"}},
            replies=[tool_reply("echo", {}, id="a"), text_reply("done")],
        )
        async with tui.run_test(size=(120, 40)) as pilot:
            await self.say(pilot, tui, "hi")
            minimap = tui.query_one("TranscriptMinimap")
            blocks = core.messages
            content = minimap.render()
            _, *rows = content.plain.split("\n")
            self.assertEqual(len(rows), -(-len(blocks) // 2))  # two cells per row
            self.assertTrue(all(row.count("#") <= 2 for row in rows))
            self.assertIn("#ff0000", [str(span.style) for span in content.spans])
            self.assertNotIn("■", content.plain)

    async def test_max_rows_keeps_only_the_newest_blocks(self):
        replies = [text_reply("one"), text_reply("two"), text_reply("three")]
        core, tui = self.tui({"cols": 2, "max_rows": 1}, replies=replies)
        async with tui.run_test(size=(120, 40)) as pilot:
            for word in ("a", "b", "c"):
                await self.say(pilot, tui, word)
            minimap = tui.query_one("TranscriptMinimap")
            total = len(core.messages)
            self.assertGreater(total, 2)
            header, rows, styles = self.cells(minimap)
            self.assertEqual(header, f"{total} messages")  # the count is of every block, the cells only the newest
            self.assertEqual(len(rows), 1)
            self.assertIn(len(styles), (1, 2))

    async def test_clicking_a_cell_scrolls_the_transcript_to_that_message(self):
        core, tui = self.tui(replies=[tool_reply("echo", {}, id="a"), text_reply("done")])
        async with tui.run_test(size=(120, 40)) as pilot:
            await self.say(pilot, tui, "hi")
            minimap = tui.query_one("TranscriptMinimap")
            total = len(core.messages)

            def click(x, y):
                event = SimpleNamespace(get_content_offset=lambda widget: Offset(x, y))
                with mock.patch.object(Transcript, "scroll_to") as scroll:
                    minimap.on_click(event)
                return scroll

            self.assertGreaterEqual(total, 2)
            click(2, 1).assert_called_once_with(1)  # second cell of the first row; each cell is two columns wide
            click(0, 0).assert_not_called()  # the "N messages" heading
            click(2 * total, 1).assert_not_called()  # past the last message
            event = SimpleNamespace(get_content_offset=lambda widget: None)
            with mock.patch.object(Transcript, "scroll_to") as scroll:
                minimap.on_click(event)
            scroll.assert_not_called()


if __name__ == "__main__":
    unittest.main()
