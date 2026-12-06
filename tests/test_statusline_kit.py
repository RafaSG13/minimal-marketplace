"""statusline_kit: the configurable status line's segments, settings validation, the message digest and the
real status bar following a repository and a turn."""

from __future__ import annotations

import importlib.util
import unittest
from types import SimpleNamespace

from textual.widgets import Static

from minimal.core.host import Host
from minimal.providers.base import Usage
from minimal.ui.tui.app import MinimalTui
from minimal.ui.tui.composer import Composer

from support import ROOT, ItemTest, text_reply


def load_module():
    spec = importlib.util.spec_from_file_location(
        "marketplace_statusline_kit_under_test", ROOT / "widgets" / "statusline_kit.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def fake_extension(module, **overrides):
    """A stand-in for ``minimal``: ``declare_settings`` merges ``overrides`` over the defaults; calls are recorded."""
    calls = SimpleNamespace(
        status=[],
        panels=[],
        widgets=[],
        logos=[],
        disposers=[],
        handlers={},
        schema=None,
    )

    def declare(defaults, schema=None):
        calls.schema = schema
        return {**defaults, **overrides}

    fake = SimpleNamespace(
        declare_settings=declare,
        on_dispose=calls.disposers.append,
        on=lambda event, handler=None: calls.handlers.setdefault(event, []).append(
            handler
        ),
        register_status=lambda name, render, side="right", order=0: calls.status.append(
            (name, render, side, order)
        ),
        register_panel=lambda name, render, area="sidebar", live=None, interval=0, **kw: (
            calls.panels.append(
                SimpleNamespace(
                    name=name, render=render, area=area, interval=interval, **kw
                )
            )
        ),
        register_widget=lambda name, create, area="sidebar", **kw: calls.widgets.append(
            (name, create, area, kw)
        ),
        register_logo=lambda art, colors, align="center": calls.logos.append(
            (art, colors, align)
        ),
    )
    module.register(fake)
    return calls


class StatuslineKitTest(ItemTest, unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        super().setUp()
        self.module = load_module()
        self.settings = dict(self.module.DEFAULTS)
        self.config = self.module.configure(self.settings)

    def facts(self, messages=(), **kw):
        digest = self.module.Digest().update(list(messages))
        base = {"title": "", "digest": digest}
        return {**base, **kw}

    def configure(self, **overrides):
        return self.module.configure({**self.settings, **overrides})

    def test_select_keeps_order_drops_duplicates_and_lists_unknown(self):
        known, unknown = self.module.select(["usage", "title", "usage", "nope", "nope", "Title"])
        self.assertEqual(known, ["usage", "title"])
        self.assertEqual(unknown, ["nope", "Title"])

    def test_settings_problems_name_the_fix(self):
        with self.assertRaisesRegex(ValueError, r"unknown segment 'tittle' in 'segments_left'.*known: title"):
            self.configure(segments_left=["title", "tittle"])
        with self.assertRaisesRegex(ValueError, "both empty"):
            self.configure(segments_left=[], segments_right=[])
        with self.assertRaisesRegex(ValueError, "'segments_right' lists 'cost', which the kit no longer draws"):
            self.configure(segments_right=["cost"])
        with self.assertRaisesRegex(ValueError, "'labels' has no entry 'x'"):
            self.configure(labels={"x": "y"})
        with self.assertRaisesRegex(ValueError, r"'styles.title'"):
            self.configure(styles={"title": "glittery"})
        self.assertEqual(self.configure(segments_left=[], segments_right=["turns"])["right"], ["turns"])

    def test_segments_minimal_already_shows_are_refused_with_a_reason(self):
        for name in ("model", "cwd", "branch", "session", "tokens"):
            with self.subTest(name), self.assertRaisesRegex(ValueError, f"lists '{name}', which the kit no longer draws"):
                self.configure(segments_left=[name, "title"])

    def test_both_sides_register_one_segment_each_with_the_order(self):
        calls = fake_extension(
            self.module,
            segments_left=["title"],
            segments_right=["turns", "usage"],
            order=7,
        )
        self.assertEqual(
            [(n, s, o) for n, _, s, o in calls.status],
            [("statusline_kit", "left", 7), ("statusline_kit_right", "right", 7)],
        )
        only = fake_extension(self.module, segments_left=[], segments_right=["turns"])
        self.assertEqual(
            [(n, s) for n, _, s, _ in only.status], [("statusline_kit_right", "right")]
        )
        self.assertEqual(fake_extension(self.module, enabled=False).status, [])

    def test_format_tokens_rounds_across_unit_boundaries(self):
        fmt = self.module.format_tokens
        self.assertEqual(
            [fmt(n) for n in (0, 999, 1000, 12_345)], ["0", "999", "1.0k", "12.3k"]
        )
        self.assertEqual(
            [fmt(n) for n in (999_949, 999_950, 1_250_000)], ["999.9k", "1.0M", "1.2M"]
        )

    def test_turns_and_usage_come_from_the_messages_once(self):
        messages = [
            {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "x", "content": "old"}]},
            {"role": "user", "content": "  \n"},
            {"role": "user", "content": [{"type": "text", "text": "fix it"}]},
            {"role": "assistant", "content": [], "usage": {"input_tokens": 100, "output_tokens": 10}},
            {"role": "assistant", "content": []},
            {"role": "assistant", "content": [], "usage": {"input_tokens": None, "output_tokens": 5}},
            {"role": "user", "content": "later"},
        ]
        digest = self.module.Digest().update(messages)
        self.assertEqual((digest.turns, digest.input, digest.output), (2, 100, 15))

    def test_digest_reads_only_new_messages_and_starts_over_when_the_history_changes(
        self,
    ):
        first = {"role": "user", "content": "one"}
        reply = {
            "role": "assistant",
            "content": [],
            "usage": {"input_tokens": 10, "output_tokens": 1},
        }
        messages = [first, reply]
        digest = self.module.Digest()
        digest.update(messages)
        reply["usage"]["input_tokens"] = 999  # an old message is not read again
        messages.append({"role": "user", "content": "two"})
        digest.update(messages)
        self.assertEqual((digest.turns, digest.input), (2, 10))
        digest.update(
            [
                {"role": "user", "content": "other"},
                {"role": "user", "content": "x"},
                {"role": "user", "content": "y"},
            ]
        )
        self.assertEqual(digest.turns, 3)  # same length or longer, but not the same history
        digest.update([])
        self.assertEqual(digest.turns, 0)

    def test_segments_use_labels_glyphs_and_styles(self):
        messages = [
            {"role": "user", "content": "hello"},
            {"role": "assistant", "content": [], "usage": {"input_tokens": 2000, "output_tokens": 300}},
        ]
        facts = self.facts(messages)
        cfg = self.configure(
            labels={"turn": "msg", "turns": "msgs"},
            glyphs={"up": "in ", "down": "out "},
            styles={"usage": "dim", "turns": "bold $secondary"},
        )
        seg = lambda name: self.module.segment(name, facts, cfg)  # noqa: E731
        self.assertEqual(seg("turns"), [("1 msg", "bold $secondary")])
        self.assertEqual(seg("usage"), [("in 2.0k out 300", "dim")])
        self.assertEqual(
            self.module.segment("turns", self.facts([{"role": "user", "content": "a"}] * 2), cfg),
            [("2 msgs", "bold $secondary")],
        )
        self.assertIsNone(self.module.segment("usage", self.facts(), cfg))
        self.assertIsNone(self.module.segment("title", self.facts(), cfg))

    def test_title_segment_is_clipped_and_cleaned(self):
        facts = self.facts(title="x" * 50)
        (piece,) = self.module.segment("title", facts, self.configure(title_width=10))
        self.assertEqual(piece[0], "x" * 9 + "…")
        (piece,) = self.module.segment("title", self.facts(title="a\x1b]0;b\nc"), self.config)
        self.assertEqual(piece[0], "a ]0;b c")

    def test_the_title_comes_from_the_session_info_and_only_when_shown(self):
        asked = []
        ctx = SimpleNamespace(session_info=lambda: asked.append(1) or SimpleNamespace(title="My title", preview="first\nmessage"), messages=[])
        digest = self.module.Digest()
        self.assertEqual(self.module.facts_of(ctx, digest, ["usage"])["title"], "")
        self.assertEqual(asked, [])
        self.assertEqual(self.module.facts_of(ctx, digest, ["title"])["title"], "My title")
        self.assertEqual(asked, [1])
        ctx.session_info = lambda: SimpleNamespace(title="", preview="first\nmessage")
        self.assertEqual(self.module.facts_of(ctx, digest, ["title"])["title"], "first")
        ctx.session_info = lambda: SimpleNamespace(title="", preview="")
        self.assertEqual(self.module.facts_of(ctx, digest, ["title"])["title"], "")

    def test_line_joins_present_segments_and_is_none_when_all_are_empty(self):
        cfg = self.configure(separator="|")
        messages = [
            {"role": "user", "content": "hello"},
            {"role": "assistant", "content": [], "usage": {"input_tokens": 1500, "output_tokens": 250}},
        ]
        line = self.module.build_line(["title", "turns", "usage"], self.facts(messages, title="hello"), cfg)
        self.assertEqual("".join(text for text, _ in line), "hello | 1 turn | ↑1.5k ↓250")
        self.assertEqual(line[1][1], "dim")
        self.assertIsNone(self.module.build_line(["title", "turns", "usage"], self.facts(), cfg))

    async def test_ui_shows_both_sides_with_the_title_and_the_usage(self):
        core = self.make_app(
            "widgets/statusline_kit.py",
            [text_reply("done", usage=Usage(1500, 250))],
            settings={
                "segments_left": ["title"],
                "segments_right": ["turns", "usage"],
                "labels": {"turn": "msg"},
            },
        )
        tui = MinimalTui(Host(core))
        async with tui.run_test() as pilot:
            tui.query_one("#prompt", Composer).set_text("hi there")
            await pilot.press("enter")
            for _ in range(100):
                await pilot.pause(0.05)
                right = str(tui.query_one("#status-right", Static).render())
                if not tui.busy and "↑1.5k ↓250" in right:
                    break
            left = str(tui.query_one("#status-left", Static).render())
            self.assertIn("hi there", left)
            self.assertIn("1 msg", right)
            self.assertIn("↑1.5k ↓250", right)
            core.registry.dispose()


if __name__ == "__main__":
    unittest.main()
