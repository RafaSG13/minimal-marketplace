"""statusline_kit: the configurable status line's segments, settings validation, the message digest and the
real status bar following a repository and a turn."""

from __future__ import annotations

import importlib.util
import shutil
import subprocess
import unittest
from types import SimpleNamespace

from textual.widgets import Static

from minimal.api import GitInfo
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

    def init_repo(self, files=()):
        subprocess.run(["git", "init", "-q", "-b", "main", str(self.tmp)], check=True)
        for name, text in files:
            (self.tmp / name).write_text(text)

    def facts(self, messages=(), **kw):
        digest = self.module.Digest().update(list(messages))
        base = {
            "model": "m1",
            "cwd": "/home/me/proj",
            "home": "/home/me",
            "git": None,
            "session": "abc",
            "context_tokens": None,
            "context_window": None,
            "digest": digest,
        }
        return {**base, **kw}

    def configure(self, **overrides):
        return self.module.configure({**self.settings, **overrides})

    def test_select_keeps_order_drops_duplicates_and_lists_unknown(self):
        known, unknown = self.module.select(
            ["tokens", "model", "tokens", "nope", "nope", "Model"]
        )
        self.assertEqual(known, ["tokens", "model"])
        self.assertEqual(unknown, ["nope", "Model"])

    def test_settings_problems_name_the_fix(self):
        with self.assertRaisesRegex(
            ValueError,
            r"unknown segment 'tittle' in 'segments_left'.*known: model.*title",
        ):
            self.configure(segments_left=["model", "tittle"])
        with self.assertRaisesRegex(ValueError, "both empty"):
            self.configure(segments_left=[], segments_right=[])
        with self.assertRaisesRegex(
            ValueError,
            "'segments_right' lists 'cost', which widgets/token_sparkline owns",
        ):
            self.configure(segments_right=["cost"])
        with self.assertRaisesRegex(ValueError, "'labels' has no entry 'x'"):
            self.configure(labels={"x": "y"})
        with self.assertRaisesRegex(ValueError, r"'styles.model'"):
            self.configure(styles={"model": "glittery"})
        self.assertEqual(
            self.configure(segments_left=[], segments_right=["model"])["right"],
            ["model"],
        )

    def test_both_sides_register_one_segment_each_with_the_order(self):
        calls = fake_extension(
            self.module,
            segments_left=["model"],
            segments_right=["turns", "usage"],
            order=7,
        )
        self.assertEqual(
            [(n, s, o) for n, _, s, o in calls.status],
            [("statusline_kit", "left", 7), ("statusline_kit_right", "right", 7)],
        )
        only = fake_extension(self.module, segments_left=[], segments_right=["model"])
        self.assertEqual(
            [(n, s) for n, _, s, _ in only.status], [("statusline_kit_right", "right")]
        )
        self.assertEqual(fake_extension(self.module, enabled=False).status, [])

    def test_the_cost_estimate_belongs_to_token_sparkline(self):
        self.assertNotIn("cost", self.module.SEGMENTS)
        self.assertNotIn("price_in", self.module.DEFAULTS)

    def test_format_tokens_rounds_across_unit_boundaries(self):
        fmt = self.module.format_tokens
        self.assertEqual(
            [fmt(n) for n in (0, 999, 1000, 12_345)], ["0", "999", "1.0k", "12.3k"]
        )
        self.assertEqual(
            [fmt(n) for n in (999_949, 999_950, 1_250_000)], ["999.9k", "1.0M", "1.2M"]
        )

    def test_short_path_uses_home_and_keeps_the_last_folders(self):
        short = self.module.short_path
        self.assertEqual(short("/home/me", "/home/me"), "~")
        self.assertEqual(short("/home/me/proj", "/home/me"), "~/proj")
        self.assertEqual(short("/home/me/a/b/c", "/home/me"), "…/b/c")
        self.assertEqual(short("/home/me/a/b/c", "/home/me", folders=3), "~/a/b/c")
        self.assertEqual(short("/home/me/a/b/c/d", "/home/me", folders=3), "…/b/c/d")
        self.assertEqual(short("/home/meow", "/home/me"), "/home/meow")
        self.assertEqual(short("/srv", "/home/me"), "/srv")

    def test_title_turns_and_usage_come_from_the_messages_once(self):
        messages = [
            {
                "role": "user",
                "content": [
                    {"type": "tool_result", "tool_use_id": "x", "content": "old"}
                ],
            },
            {"role": "user", "content": "  \n"},
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": "fix \x1b]0;pwn\x07 it\nsecond line"}
                ],
            },
            {
                "role": "assistant",
                "content": [],
                "usage": {"input_tokens": 100, "output_tokens": 10},
            },
            {"role": "assistant", "content": []},
            {
                "role": "assistant",
                "content": [],
                "usage": {"input_tokens": None, "output_tokens": 5},
            },
            {"role": "user", "content": "later"},
        ]
        digest = self.module.Digest().update(messages)
        self.assertEqual(
            (digest.title, digest.turns, digest.input, digest.output),
            ("fix ]0;pwn it", 2, 100, 15),
        )
        self.assertEqual(
            self.module.Digest().update([{"role": "assistant", "content": "hi"}]).title,
            "",
        )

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
        self.assertEqual(
            (digest.turns, digest.title), (3, "other")
        )  # same length or longer, but not the same history
        digest.update([])
        self.assertEqual((digest.turns, digest.title), (0, ""))

    def test_segments_use_labels_glyphs_and_styles(self):
        messages = [
            {"role": "user", "content": "hello"},
            {
                "role": "assistant",
                "content": [],
                "usage": {"input_tokens": 2000, "output_tokens": 300},
            },
        ]
        facts = self.facts(
            messages, context_tokens=12_345, context_window=100_000, session="s1"
        )
        cfg = self.configure(
            labels={
                "tokens": "context",
                "session": "id",
                "turn": "msg",
                "turns": "msgs",
            },
            glyphs={"up": "in ", "down": "out "},
            styles={"model": "bold $secondary", "usage": "dim"},
            tokens_percent=True,
        )
        seg = lambda name: self.module.segment(name, facts, cfg)  # noqa: E731
        self.assertEqual(seg("tokens"), [("context 12.3k 12%", "muted")])
        self.assertEqual(seg("session"), [("id s1", "dim")])
        self.assertEqual(seg("turns"), [("1 msg", "muted")])
        self.assertEqual(seg("usage"), [("in 2.0k out 300", "dim")])
        self.assertEqual(seg("model"), [("m1", "bold $secondary")])
        self.assertEqual(
            self.module.segment(
                "turns", self.facts([{"role": "user", "content": "a"}] * 2), cfg
            ),
            [("2 msgs", "muted")],
        )
        self.assertIsNone(self.module.segment("usage", self.facts(), cfg))
        self.assertIsNone(self.module.segment("tokens", self.facts(), cfg))

    def test_title_segment_is_clipped_to_the_configured_width(self):
        facts = self.facts([{"role": "user", "content": "x" * 50}])
        (piece,) = self.module.segment("title", facts, self.configure(title_width=10))
        self.assertEqual(piece[0], "x" * 9 + "…")

    def test_branch_segment_reads_the_shared_git_info(self):
        clean = self.module.segment(
            "branch", self.facts(git=GitInfo("main")), self.config
        )
        dirty = self.module.segment(
            "branch", self.facts(git=GitInfo("fe\x1bat", dirty=True)), self.config
        )
        detached = self.module.segment(
            "branch", self.facts(git=GitInfo(None)), self.config
        )
        self.assertTrue(clean[0][0].endswith("main"))
        self.assertTrue(dirty[0][0].endswith("fe at *"))
        self.assertTrue(detached[0][0].endswith("detached"))
        self.assertEqual((clean[0][1], dirty[0][1]), ("success", "warning"))
        self.assertIsNone(self.module.segment("branch", self.facts(), self.config))

    def test_git_is_only_asked_for_when_a_branch_segment_is_shown(self):
        asked = []
        ctx = SimpleNamespace(
            model="m",
            cwd="/w",
            session_id="s",
            context_tokens=None,
            context_window=None,
            messages=[],
            git=lambda: asked.append(1),
        )
        digest = self.module.Digest()
        self.module.facts_of(ctx, digest, ["model"])
        self.assertEqual(asked, [])
        self.module.facts_of(ctx, digest, ["branch"])
        self.assertEqual(asked, [1])

    def test_line_joins_present_segments_and_is_none_when_all_are_empty(self):
        cfg = self.configure(separator="|")
        facts = self.facts(
            [{"role": "user", "content": "hello"}], context_tokens=12_345
        )
        line = self.module.build_line(
            ["model", "title", "session", "branch", "tokens"], facts, cfg
        )
        self.assertEqual(
            "".join(text for text, _ in line), "m1 | hello | session abc | ctx 12.3k"
        )
        self.assertEqual(line[1][1], "dim")
        self.assertIsNone(
            self.module.build_line(["branch", "turns", "usage"], self.facts(), cfg)
        )

    @unittest.skipUnless(shutil.which("git"), "needs git")
    async def test_ui_shows_both_sides_and_follows_the_repository(self):
        self.init_repo([("f.txt", "x")])
        core = self.make_app(
            "widgets/statusline_kit.py",
            [text_reply("done", usage=Usage(1500, 250))],
            settings={
                "segments_left": ["model", "branch"],
                "segments_right": ["turns", "usage"],
                "labels": {"turn": "msg"},
            },
        )
        tui = MinimalTui(Host(core))
        async with tui.run_test() as pilot:
            tui.query_one("#prompt", Composer).set_text("hi")
            await pilot.press("enter")
            for _ in range(100):
                await pilot.pause(0.05)
                right = str(tui.query_one("#status-right", Static).render())
                if not tui.busy and "↑1.5k ↓250" in right:
                    break
            left = str(tui.query_one("#status-left", Static).render())
            self.assertIn("main *", left)
            self.assertIn("1 msg", right)
            self.assertIn("↑1.5k ↓250", right)
            core.registry.dispose()


if __name__ == "__main__":
    unittest.main()
