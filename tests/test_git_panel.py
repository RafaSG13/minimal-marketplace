"""git_panel: the sidebar git panel's rows and settings, numstat reading, the stats thread and its disposal,
and the real panel in a repository."""

from __future__ import annotations

import importlib.util
import os
import shutil
import subprocess
import threading
import time
import unittest
from unittest import mock
from types import SimpleNamespace

from minimal.api import GitInfo
from minimal.core.host import Host
from minimal.ui.tui.app import MinimalTui
from minimal.ui.tui.widgets import PanelView

from support import ROOT, ItemTest


def load_module():
    spec = importlib.util.spec_from_file_location(
        "marketplace_git_panel_under_test", ROOT / "widgets" / "git_panel.py"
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


def rows(lines):
    """Each line of styled pieces as its text."""
    return ["".join(p if isinstance(p, str) else p[0] for p in line) for line in lines]


class GitPanelTest(ItemTest, unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        super().setUp()
        self.module = load_module()
        self.settings = dict(self.module.DEFAULTS)
        self.glyphs, self.styles = dict(self.module.GLYPHS), dict(self.module.STYLES)

    def init_repo(self, files=()):
        subprocess.run(["git", "init", "-q", "-b", "main", str(self.tmp)], check=True)
        for name, text in files:
            (self.tmp / name).write_text(text)

    def lines(self, info, stats=None, cwd="/work/shop", **overrides):
        settings = {**self.settings, **overrides}
        problems, glyphs, styles = self.module.check_settings(settings)
        self.assertEqual(problems, [])
        return self.module.build_lines(info, cwd, stats or {}, settings, glyphs, styles)

    def info(self, **kw):
        base = {
            "branch": "main",
            "dirty": True,
            "ahead": 2,
            "behind": 0,
            "staged": 1,
            "unstaged": 2,
            "untracked": 1,
        }
        base["files"] = (
            ("M ", "a.py"),
            (" M", "src/very/long/path/to/some/module_name.py"),
            ("??", "new.txt"),
        )
        return GitInfo(**{**base, **kw})

    def test_default_panel_is_the_old_git_panel_with_the_branch_row_first(self):
        text = rows(
            self.lines(
                self.info(),
                {"a.py": (3, 1), "src/very/long/path/to/some/module_name.py": None},
            )
        )
        self.assertEqual(text[0], f"{self.glyphs['branch']} main * ↑2 ↓0")
        self.assertEqual(text[1], "staged 1 · unstaged 2 · untracked 1")
        self.assertEqual(
            text[2], "a.py".ljust(18) + " +3 −1 " + "████" + "█"
        )  # 3:1 of 5 cells rounds to 4+1
        self.assertEqual(text[3], "…" + "some/module_name.py"[-17:] + " bin")
        self.assertEqual(len(text), 4)  # untracked files are not listed by default

    def test_title_collapsible_area_order_and_no_interval_are_registered(self):
        calls = fake_extension(self.module, area="left", order=5, title="Changes")
        (panel,) = calls.panels
        self.assertEqual(
            (
                panel.name,
                panel.area,
                panel.order,
                panel.title,
                panel.collapsible,
                panel.interval,
            ),
            ("git_panel", "left", 5, "Changes", True, 0),
        )
        self.assertIsNone(fake_extension(self.module, title="").panels[0].title)
        self.assertEqual(fake_extension(self.module, enabled=False).panels, [])

    def test_each_part_can_be_hidden_or_changed(self):
        info = self.info()
        self.assertEqual(rows(self.lines(info, show_project=True))[0], "shop")
        no_branch = rows(self.lines(info, show_branch=False, show_files=False))
        self.assertEqual(no_branch, ["staged 1 · unstaged 2 · untracked 1"])
        self.assertTrue(
            rows(self.lines(info, show_dirty=False))[0].endswith("main ↑2 ↓0")
        )
        self.assertTrue(rows(self.lines(info, arrows="never"))[0].endswith("main *"))
        quiet = self.info(ahead=0, behind=3)
        self.assertTrue(rows(self.lines(quiet, arrows="changes"))[0].endswith("↓3"))
        self.assertNotIn("↑", rows(self.lines(quiet, arrows="changes"))[0])
        self.assertEqual(len(self.lines(info, rows=1)), 3)
        self.assertEqual(len(self.lines(info, show_counts=False)), 3)

    def test_status_letters_untracked_files_and_widths(self):
        text = rows(
            self.lines(
                self.info(),
                show_status=True,
                list_untracked=True,
                name_width=10,
                bar_width=0,
                show_branch=False,
                show_counts=False,
            )
        )
        self.assertEqual([t[:2] for t in text], ["M ", "M ", "? "])
        self.assertTrue(text[1].startswith("M …"))
        self.assertEqual(len(text[1].rstrip()), 2 + 10)
        deleted = self.info(files=(("D ", "gone"), ("UU", "clash"), ("A ", "new")))
        styles = [
            line[0][1]
            for line in self.lines(
                deleted, show_status=True, show_branch=False, show_counts=False
            )
        ]
        self.assertEqual(styles, ["error", "bold error", "success"])

    def test_glyphs_and_styles_override_and_unknown_ones_are_refused(self):
        lines = self.lines(
            self.info(),
            {"a.py": (1, 0)},
            glyphs={"branch": "@", "ahead": "+", "dirty": "!", "added": "A"},
            styles={"branch": "bold $accent", "dirty": "#ff0000"},
            show_counts=False,
        )
        self.assertEqual(rows(lines)[0], "@ main ! +2 ↓0")
        self.assertEqual((lines[0][0][1], lines[0][1][1]), ("bold $accent", "#ff0000"))
        self.assertIn("A1", rows(lines)[1])
        for bad, expected in (
            ({"glyphs": {"nope": "x"}}, "no entry 'nope'"),
            ({"glyphs": {"ahead": 1}}, "must be text"),
            ({"styles": {"branch": "sparkly"}}, "styles.branch"),
            (
                {
                    "show_project": False,
                    "show_branch": False,
                    "show_counts": False,
                    "show_files": False,
                },
                "empty",
            ),
        ):
            with self.subTest(bad=bad):
                with self.assertRaisesRegex(
                    ValueError, f"git_panel settings:.*{expected}"
                ):
                    fake_extension(self.module, **bad)

    def test_text_from_git_is_cleaned_and_clipped(self):
        info = self.info(
            branch="fe\x1b[31mat/" + "b" * 80, files=(("M ", "we\x07ird\nname.py"),)
        )
        text = rows(
            self.lines(
                info,
                {"we ird name.py": (1, 1)},
                cwd="/w/pro\x1bj",
                show_project=True,
                width=20,
            )
        )
        self.assertTrue(all("\x1b" not in t and "\x07" not in t for t in text), text)
        self.assertEqual(text[0], "pro j")
        self.assertLessEqual(len(text[1]), 20 + 4)
        self.assertIn("we ird name.py", text[3])

    def test_detached_head_and_hidden_outside_a_repository(self):
        self.assertIn("detached", rows(self.lines(self.info(branch=None)))[0])
        calls = fake_extension(self.module)
        ctx = SimpleNamespace(git=lambda: None, cwd="/x")
        self.assertIsNone(calls.panels[0].render(ctx))

    @unittest.skipUnless(shutil.which("git"), "needs git")
    def test_read_numstat_reads_a_real_repository_and_tolerates_absence(self):
        self.assertEqual(self.module.read_numstat(str(self.tmp / "missing")), {})
        self.assertEqual(
            self.module.read_numstat(str(self.tmp)), {}
        )  # not a repository
        self.init_repo([("a.txt", "1\n2\n")])
        self.assertEqual(self.module.read_numstat(str(self.tmp)), {})  # no commit yet
        env = ["git", "-C", str(self.tmp), "-c", "user.name=t", "-c", "user.email=t@t"]
        subprocess.run([*env, "add", "."], check=True)
        subprocess.run([*env, "commit", "-qm", "x"], check=True)
        (self.tmp / "a.txt").write_text("1\n2\n3\n")
        (self.tmp / "b.bin").write_bytes(b"\0\1\2")
        subprocess.run([*env, "add", "b.bin"], check=True)
        self.assertEqual(
            self.module.read_numstat(str(self.tmp)), {"a.txt": (1, 0), "b.bin": None}
        )

    def test_the_numstat_child_gets_no_keys_prompts_or_fsmonitor_and_a_missing_git_is_no_stats(self):
        log = self.tmp / "git.log"
        self.fake_bin("git", f'#!/bin/sh\n{{ echo "$@"; env; }} > "{log}"\nexit 0\n')
        with mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": "k1"}):
            self.assertEqual(self.module.read_numstat(str(self.tmp)), {})
        lines = log.read_text().splitlines()
        self.assertEqual(lines[0], "-c core.fsmonitor=false --no-optional-locks diff --numstat --no-renames -z HEAD")
        self.assertFalse(any(line.startswith("ANTHROPIC_API_KEY=") for line in lines))
        self.assertIn("GIT_TERMINAL_PROMPT=0", lines)
        with mock.patch.dict(os.environ, {"PATH": ""}):
            self.assertEqual(self.module.read_numstat(str(self.tmp)), {})

    def test_stats_thread_invalidates_only_on_change_and_stops(self):
        reads = []
        values = [{}, {"a": (1, 1)}, {"a": (1, 1)}, {"a": (2, 1)}]

        def read(cwd):
            reads.append(cwd)
            return values[min(len(reads) - 1, 3)]

        invalidated = []
        ctx = SimpleNamespace(
            git=lambda: GitInfo("main", dirty=True),
            cwd="/x",
            invalidate=lambda: invalidated.append(1),
        )
        stats = self.module.Stats(0.01, read)
        stats.start(ctx)
        stats.start(ctx)  # one thread only
        deadline = time.monotonic() + 3
        while len(reads) < 5 and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertEqual(stats.value, {"a": (2, 1)})
        self.assertEqual(len(invalidated), 2)  # {} -> {} is no change; two real changes
        stats.stop()
        self.assertFalse(stats.thread.is_alive())
        seen = len(reads)
        time.sleep(0.05)
        self.assertEqual(len(reads), seen)

    def test_stop_joins_the_thread_even_in_the_middle_of_a_read(self):
        started, release = threading.Event(), threading.Event()

        def read(cwd):
            started.set()
            release.wait(2)
            return {}

        ctx = SimpleNamespace(git=lambda: GitInfo("main", dirty=True), cwd="/x", invalidate=lambda: None)
        stats = self.module.Stats(0.01, read)
        stats.start(ctx)
        self.assertTrue(started.wait(2))
        threading.Timer(0.1, release.set).start()
        stats.stop()
        self.assertFalse(stats.thread.is_alive())

    def test_stop_before_start_and_twice_is_harmless(self):
        stats = self.module.Stats(0.01)
        stats.stop()
        stats.stop()
        stats.start(SimpleNamespace(git=lambda: None, cwd="/x", invalidate=lambda: None))
        self.assertIsNone(stats.thread)

    def test_clean_repository_is_not_asked_for_stats_and_dispose_stops_the_thread(self):
        calls = fake_extension(self.module)
        reads = []
        self.module.read_numstat = lambda cwd: reads.append(cwd) or {}
        clean_ctx = SimpleNamespace(
            git=lambda: GitInfo("main"), cwd="/x", invalidate=lambda: None
        )
        calls.panels[0].render(clean_ctx)
        time.sleep(0.1)
        self.assertEqual(reads, [])
        before = threading.active_count()
        calls.disposers[0]()
        time.sleep(0.1)
        self.assertLessEqual(threading.active_count(), before)

    def test_stats_are_not_read_when_files_or_stats_are_hidden(self):
        for hidden in ({"show_files": False}, {"show_stats": False}):
            with self.subTest(hidden):
                calls = fake_extension(self.module, **hidden)
                ctx = SimpleNamespace(
                    git=lambda: GitInfo("main", dirty=True),
                    cwd="/x",
                    invalidate=lambda: None,
                )
                self.assertIsNotNone(calls.panels[0].render(ctx))
                self.assertEqual(
                    [
                        t.name
                        for t in threading.enumerate()
                        if t.name == "git-panel-stats"
                    ],
                    [],
                )
                calls.disposers[0]()

    @unittest.skipUnless(shutil.which("git"), "needs git")
    async def test_ui_panel_shows_the_repository_and_its_stats(self):
        self.init_repo([("a.txt", "one\n")])
        env = ["git", "-C", str(self.tmp), "-c", "user.name=t", "-c", "user.email=t@t"]
        subprocess.run([*env, "add", "."], check=True)
        subprocess.run([*env, "commit", "-qm", "x"], check=True)
        (self.tmp / "a.txt").write_text("one\ntwo\nthree\n")
        core = self.make_app(
            "widgets/git_panel.py",
            [],
            settings={"show_project": True, "show_status": True, "refresh": 0.5},
        )
        tui = MinimalTui(Host(core))
        async with tui.run_test() as pilot:
            panel = None
            for _ in range(100):
                await pilot.pause(0.05)
                panel = next(
                    (p for p in tui.query(PanelView) if p.spec.name == "git_panel"),
                    None,
                )
                if panel is not None and "+2" in str(panel.render()):
                    break
            text = str(panel.render())
            self.assertIn("GIT", text.splitlines()[0])
            self.assertIn(self.tmp.name, text)
            self.assertIn("main *", text)
            self.assertIn("M a.txt", text)
            self.assertIn("+2 −0", text)
            core.registry.dispose()


if __name__ == "__main__":
    unittest.main()
