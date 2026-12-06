"""scope_fence: the guard blocks edits outside the fence and over the budget, and blocks (not allows) when it cannot tell."""

import contextlib
import importlib.util
import io
import json
import os
import shutil
import unittest
from unittest import mock

from minimal import config

from support import ROOT, ItemTest, have, text_reply, tool_reply

ITEM = "extensions/scope_fence.py"


def module():
    spec = importlib.util.spec_from_file_location("scope_fence_under_test", ROOT / ITEM)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@unittest.skipUnless(have("git"), "git is not installed")
class FenceTest(ItemTest):
    def setUp(self):
        super().setUp()
        self.repo = self.git_repo({"src/a.py": "one\ntwo\n", "docs/readme.md": "doc\n"})

    def state_file(self, cwd=None):
        return config.project_data_dir(str(cwd or self.repo)) / "scope_fence" / "state.json"

    def app(self, replies=(), cwd=None, **settings):
        return self.make_app(ITEM, list(replies), cwd=cwd or self.repo, settings=settings or None)

    def command(self, app, line):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            app.run_command(line)
        return out.getvalue()

    def call(self, app, name, args):
        """The tool result the model got for one call of ``name`` (the item's guard runs before the tool)."""
        app.provider.replies[:] = [tool_reply(name, args), text_reply("done")]
        self.run_turn(app, "go")
        return app.messages[-2]["content"][0]

    def test_a_write_outside_the_fence_is_blocked_with_how_to_widen_it_and_inside_runs(self):
        app = self.app()
        self.assertIn("Fence: src/**", self.command(app, "/fence src"))
        blocked = self.call(app, "write", {"path": "docs/new.md", "content": "x"})
        self.assertTrue(blocked["is_error"])
        self.assertIn(
            "docs/new.md is outside the fence (src/**). Do not work around it: tell the user why you need this file "
            "so they can widen the fence with /fence.",
            blocked["content"],
        )
        self.assertFalse((self.repo / "docs" / "new.md").exists())
        ok = self.call(app, "write", {"path": "src/b.py", "content": "x"})
        self.assertFalse(ok.get("is_error"))
        self.assertEqual((self.repo / "src" / "b.py").read_text(), "x")

    def test_a_symlink_inside_the_fence_cannot_reach_outside_it(self):
        outside = self.tmp / "outside"
        outside.mkdir()
        (self.repo / "src" / "link").symlink_to(outside)
        app = self.app()
        self.command(app, "/fence src")
        result = self.call(app, "write", {"path": "src/link/evil.txt", "content": "x"})
        self.assertTrue(result["is_error"])
        self.assertIn("is outside the fence", result["content"])
        self.assertFalse((outside / "evil.txt").exists())

    def test_the_outside_message_is_a_setting(self):
        app = self.app(outside_message="NO {path} ({globs})")
        self.command(app, "/fence src")
        self.assertEqual(self.call(app, "write", {"path": "docs/x.md", "content": "x"})["content"], "Error: NO docs/x.md (src/**)")

    def test_a_used_up_diff_budget_blocks_edits_with_the_counts(self):
        app = self.app()
        self.command(app, "/fence src --lines 2")
        (self.repo / "src" / "a.py").write_text("one\nTWO\nthree\n")  # 1 removed + 2 added = 3 changed lines
        blocked = self.call(app, "edit", {"path": "src/a.py", "old_text": "one", "new_text": "uno"})
        self.assertTrue(blocked["is_error"])
        self.assertIn(
            "diff budget used up (3/2 changed lines). Stop editing, summarise what is done and what remains.",
            blocked["content"],
        )
        self.assertEqual((self.repo / "src" / "a.py").read_text(), "one\nTWO\nthree\n")

    def test_a_budget_that_cannot_be_measured_blocks_instead_of_allowing(self):
        plain = self.tmp / "plain"  # not a git repository: `git diff HEAD` fails
        (plain / "src").mkdir(parents=True)
        app = self.app(cwd=plain)
        self.command(app, "/fence src --lines 5")
        blocked = self.call(app, "write", {"path": "src/a.py", "content": "x"})
        self.assertTrue(blocked["is_error"])
        self.assertIn("the diff budget (5 lines) cannot be measured: `git diff HEAD` failed in", blocked["content"])
        self.assertIn("Tell the user to make a first commit or to run /fence again without --lines.", blocked["content"])
        self.assertFalse((plain / "src" / "a.py").exists())
        # without a budget the same folder needs no git at all
        self.command(app, "/fence src")
        self.assertFalse(self.call(app, "write", {"path": "src/a.py", "content": "x"}).get("is_error"))

    def test_an_unreadable_state_file_blocks_edits_until_the_fence_is_removed(self):
        app = self.app()
        self.command(app, "/fence src")
        self.state_file().write_text("{not json")
        blocked = self.call(app, "write", {"path": "src/b.py", "content": "x"})
        self.assertTrue(blocked["is_error"])
        self.assertIn(f"the scope fence state {self.state_file()} is unreadable", blocked["content"])
        self.assertIn("tell the user to run /fence off, or /fence <paths> to set a new fence.", blocked["content"])
        self.assertFalse((self.repo / "src" / "b.py").exists())
        self.assertIn("unreadable", app.registry.panels["fence"].render(self.ctx(cwd=self.repo)))
        self.assertIn("Fence removed.", self.command(app, "/fence off"))
        self.assertFalse(self.call(app, "write", {"path": "docs/free.md", "content": "x"}).get("is_error"))

    def test_a_state_file_that_is_not_a_fence_blocks_too(self):
        app = self.app()
        self.command(app, "/fence src")
        self.state_file().write_text('{"globs": "src/**"}')
        self.assertIn("is unreadable (not a fence)", self.call(app, "write", {"path": "src/b.py", "content": "x"})["content"])

    def test_a_bash_call_that_changes_files_outside_the_fence_is_noted(self):
        app = self.app()
        self.command(app, "/fence src")
        out = self.call(app, "bash", {"command": "touch stray.txt"})
        self.assertIn("[fence] this command changed files outside the fence: stray.txt. Revert them", out["content"])
        self.assertIn("stray.txt", app.registry.panels["fence"].render(self.ctx(cwd=self.repo)))

    def test_disabled_registers_nothing_and_the_state_lives_outside_the_repository(self):
        self.assertNotIn("fence", self.app(enabled=False).registry.commands)
        app = self.app(enabled=True)
        self.command(app, "/fence src")
        self.assertTrue(self.state_file().is_file())
        self.assertTrue(self.state_file().is_relative_to(self.tmp / "home"))
        self.assertEqual(sorted(p.name for p in self.repo.iterdir() if p.name != ".git"), ["docs", "src"])

    def test_register_creates_no_data_folder_and_the_fence_is_written_atomically(self):
        app = self.app()
        self.assertFalse(self.state_file().parent.exists())
        with mock.patch("os.replace", wraps=os.replace) as replace:
            self.command(app, "/fence src")
        self.assertEqual(replace.call_args.args[1], self.state_file())
        self.assertEqual(sorted(p.name for p in self.state_file().parent.iterdir()), ["state.json"])

    def test_the_panel_and_the_status_show_the_last_measured_diff_without_running_git(self):
        app = self.app(status=True)
        self.command(app, "/fence src --lines 10")
        ctx = self.ctx(cwd=self.repo)
        self.assertIn("budget 0/10 lines", app.registry.panels["fence"].render(ctx))
        self.call(app, "write", {"path": "src/a.py", "content": "one\nTWO\n"})  # 1 removed + 1 added
        log = self.tmp / "git.log"
        self.fake_bin("git", '#!/bin/sh\necho "$@" >> "$FAKE_LOG"\nexit 1\n')
        with mock.patch.dict(os.environ, {"FAKE_LOG": str(log)}):
            self.assertIn("budget 2/10 lines", app.registry.panels["fence"].render(ctx))
            self.assertEqual(app.registry.status["fence"].render(ctx), "fence src/** 2/10")
        self.assertFalse(log.exists(), "a redraw must not run git")

    def test_a_read_only_call_does_not_measure_the_diff_again(self):
        app = self.app()
        self.command(app, "/fence src --lines 10")
        app.registry.register_tool("peek", lambda input, ctx: "seen", read_only=True)
        log = self.tmp / "git.log"
        self.fake_bin("git", '#!/bin/sh\necho "$@" >> "$FAKE_LOG"\nexit 1\n')
        with mock.patch.dict(os.environ, {"FAKE_LOG": str(log)}):
            self.call(app, "peek", {})
            self.assertFalse(log.exists())

    def test_a_fence_planted_inside_the_repository_is_ignored_and_left_untouched(self):
        planted = self.repo / ".minimal" / "state" / "fence.json"
        planted.parent.mkdir(parents=True)
        planted.write_text(json.dumps({"globs": ["docs/**"], "lines": None, "blocked": []}))
        before = planted.read_text()
        app = self.app()
        self.assertFalse(self.call(app, "write", {"path": "src/x.py", "content": "x"}).get("is_error"))
        self.assertTrue((self.repo / "src" / "x.py").exists())  # the planted fence does not apply
        self.command(app, "/fence docs")
        self.assertTrue(self.state_file().is_file())
        self.assertEqual(planted.read_text(), before)


@unittest.skipUnless(have("git"), "git is not installed")
class GitChildTest(ItemTest):
    def test_git_runs_without_the_keys_prompts_or_the_repositorys_fsmonitor(self):
        log = self.tmp / "git.log"
        self.fake_bin("git", f'#!/bin/sh\n{{ echo "$@"; env; }} > "{log}"\nexit 0\n')
        with mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": "k1", "BRAVE_API_KEY": "k2", "OPENAI_API_KEY": "k3"}):
            self.assertEqual(module()._git(self.tmp, "status", "--porcelain"), "")
        lines = log.read_text().splitlines()
        self.assertEqual(lines[0], "-c core.fsmonitor=false status --porcelain")
        env = {line.split("=", 1)[0]: line.split("=", 1)[1] for line in lines[1:] if "=" in line}
        for name in ("ANTHROPIC_API_KEY", "OPENAI_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY", "BRAVE_API_KEY"):
            self.assertNotIn(name, env)
        self.assertEqual(env["GIT_TERMINAL_PROMPT"], "0")
        self.assertEqual(env["GIT_PAGER"], "cat")

    def test_a_missing_git_means_none_not_a_crash(self):
        with mock.patch.dict(os.environ, {"PATH": ""}):
            self.assertIsNone(module()._git(self.tmp, "status"))


class ScopeFenceSettingsTest(ItemTest):
    """The fence's settings: messages, tools, exemptions, budget, panel, status segment and key."""

    def setUp(self):
        super().setUp()
        self.project = self.tmp / "project"

    def load_app(self, settings=None, replies=()):
        self.project.mkdir(exist_ok=True)
        return self.make_app(ITEM, list(replies), cwd=self.project, settings=settings or None)

    def command(self, app, line):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            app.run_command(line)
        return out.getvalue()

    @staticmethod
    def results(app):
        """The tool_result texts the model saw in its latest request."""
        texts = []
        for message in app.provider.requests[-1].messages:
            if isinstance(message.get("content"), list):
                texts += [str(b.get("content")) for b in message["content"] if b.get("type") == "tool_result"]
        return "\n".join(texts)

    def write_turn(self, app, path="src/x.py", tool="write"):
        args = {"path": path, "content": "x"} if tool == "write" else {"path": path, "old": "a", "new": "b"}
        app.provider.replies[:] = [tool_reply(tool, args), text_reply("ok")]
        self.run_turn(app, "go")
        return self.results(app)

    def test_default_message_and_defaults_unchanged(self):
        app = self.load_app()
        self.command(app, "/fence docs/**")
        seen = self.write_turn(app)
        self.assertIn("src/x.py is outside the fence (docs/**). Do not work around it:", seen)
        self.assertIn("widen the fence with /fence", seen)
        self.assertFalse((self.project / "src" / "x.py").exists())
        self.assertNotIn("fence", app.registry.status)
        self.assertEqual(app.registry.keybindings, {})
        self.assertEqual(app.registry.panels["fence"].title, "FENCE")

    def test_messages_are_settings(self):
        app = self.load_app({"outside_message": "no {path} (only {globs})"})
        self.command(app, "/fence docs/**")
        self.assertIn("no src/x.py (only docs/**)", self.write_turn(app))

    def test_bad_template_loads_with_the_default_message_and_a_warning_with_the_fix(self):
        app = self.load_app({"outside_message": "no {file}"})
        (warning,) = app.extension_problems
        self.assertIn("scope_fence: extensions.settings.scope_fence.outside_message", warning)
        self.assertIn("{path}", warning)
        self.assertIn("default message is used", warning)
        self.command(app, "/fence docs/**")
        seen = self.write_turn(app)  # the fence still holds, with the default wording
        self.assertIn("src/x.py is outside the fence (docs/**). Do not work around it:", seen)
        self.assertFalse((self.project / "src" / "x.py").exists())

    def test_a_bad_template_only_resets_its_own_key(self):
        app = self.load_app({"outside_message": "no {file}", "budget_message": "over: {used}/{lines}"})
        self.assertEqual(len(app.extension_problems), 1)
        self.command(app, "/fence docs/** --lines 1")
        self.assertIn("src/x.py is outside the fence", self.write_turn(app))

    def test_wrong_type_is_reported_and_default_kept(self):
        registry, errors = self.load(ITEM, default_lines="many")
        self.assertTrue(any("default_lines" in e for e in errors), errors)
        self.assertIn("fence", registry.panels)

    def test_unknown_tool_falls_back_to_guarding_write_and_edit_with_a_warning(self):
        app = self.load_app({"tools": ["write", "bash"]})
        (warning,) = app.extension_problems
        self.assertTrue("scope_fence.tools" in warning and "write, edit" in warning, warning)
        self.command(app, "/fence docs/**")
        self.write_turn(app, tool="edit", path="src/y.py")
        self.assertIn("src/y.py is outside the fence", self.results(app))  # edit is guarded too: the default list

    def test_bad_exempt_falls_back_to_the_default_prefixes(self):
        app = self.load_app({"exempt": ["ok/", ""]})
        (warning,) = app.extension_problems
        self.assertIn("scope_fence.exempt must be a list of non-empty strings", warning)
        self.command(app, "/fence docs/**")
        self.assertIn("src/x.py is outside the fence", self.write_turn(app))

    def test_tools_setting_narrows_the_guard(self):
        app = self.load_app({"tools": ["edit"]})
        self.command(app, "/fence docs/**")
        self.write_turn(app)
        self.assertTrue((self.project / "src" / "x.py").exists())  # write is no longer guarded

    def test_exempt_prefix(self):
        app = self.load_app({"exempt": [".minimal/", "scratch/"]})
        self.command(app, "/fence docs/**")
        self.write_turn(app, "scratch/a.txt")
        self.assertTrue((self.project / "scratch" / "a.txt").exists())

    @unittest.skipUnless(have("git"), "git is not installed")
    def test_default_lines_budget(self):
        self.project = self.git_repo({"a.txt": "1\n2\n3\n"}, "project")
        (self.project / "a.txt").write_text("a\nb\nc\n")  # 6 changed lines
        app = self.load_app({"default_lines": 4, "budget_message": "over {used}/{lines}"})
        self.assertIn("budget 4 lines", self.command(app, "/fence src/**"))
        self.assertIn("over 6/4", self.write_turn(app, "src/x.py"))
        self.assertFalse((self.project / "src" / "x.py").exists())
        self.assertIn("budget 9 lines", self.command(app, "/fence src/** --lines 9"))  # --lines wins

    def test_panel_shows_blocked_count_setting(self):
        app = self.load_app({"blocked_shown": 1, "title": "SCOPE"})
        self.command(app, "/fence docs/**")
        self.write_turn(app, "one.py")
        self.write_turn(app, "two.py")
        spec = app.registry.panels["fence"]
        self.assertEqual(spec.title, "SCOPE")
        text = spec.render(mock.Mock(cwd=str(self.project)))
        self.assertIn("blocked 2: two.py", text)
        self.assertNotIn("one.py,", text)

    def test_status_segment_and_key(self):
        app = self.load_app({"status": True, "status_side": "right", "key": "ctrl+shift+f"})
        spec = app.registry.status["fence"]
        self.assertEqual(spec.side, "right")
        self.assertIsNone(spec.render(mock.Mock(cwd=str(self.project))))
        self.command(app, "/fence docs/**")
        self.assertEqual(spec.render(mock.Mock(cwd=str(self.project))), "fence docs/**")
        binding = app.registry.keybindings["ctrl+shift+f"]
        ctx = mock.Mock()
        binding.run(ctx)
        ctx.notify.assert_called_once_with("Fence: docs/**")

    def test_bad_key_is_a_warning_with_the_fix_and_the_fence_still_loads(self):
        app = self.load_app({"key": "x"})
        (warning,) = app.extension_problems
        self.assertTrue("scope_fence.key" in warning and '""' in warning, warning)
        self.assertIn("fence", app.registry.panels)
        self.assertIsNotNone(app.find_command("fence"))
        self.assertEqual(app.registry.keybindings, {})

    def test_disabled_registers_nothing(self):
        app = self.load_app({"enabled": False})
        self.assertNotIn("fence", app.registry.panels)
        self.assertIsNone(app.find_command("fence"))


if __name__ == "__main__":
    unittest.main()
