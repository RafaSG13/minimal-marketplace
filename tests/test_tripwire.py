"""tripwire: invariants re-run after changes; nothing runs or is written at register; children are scrubbed and killed."""

import contextlib
import importlib.util
import io
import os
import time
import unittest
from unittest import mock

from minimal import config

from support import ROOT, ItemTest, have, text_reply, tool_reply

ITEM = "extensions/tripwire.py"

LOG_GIT = '#!/bin/sh\necho "$@" >> "$FAKE_LOG"\nexit 1\n'


def module():
    spec = importlib.util.spec_from_file_location("tripwire_under_test", ROOT / ITEM)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@unittest.skipUnless(have("git"), "git is not installed")
def wire(test, cmd, cwd, settings):
    """``_run_wire`` with the real ``ctx.run_process`` of an app that has the item loaded."""
    app = test.make_app(ITEM, [], cwd=test.repo)
    return module()._run_wire(cmd, cwd, settings, app.context)


class TripwireTest(ItemTest):
    def setUp(self):
        super().setUp()
        self.repo = self.git_repo({"a.txt": "good\n"})

    def state_file(self):
        return config.project_data_dir(str(self.repo)) / "tripwire" / "state.json"

    def app(self, replies=(), **settings):
        return self.make_app(ITEM, list(replies), cwd=self.repo, settings=settings or None)

    def command(self, app, line):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            app.run_command(line)
        return out.getvalue()

    def edit_turn(self, app, text="bad\n", name="write"):
        """One turn in which the model writes ``a.txt``; returns the tool result text it got."""
        args = {"path": "a.txt", "content": text}
        app.provider.replies[:] = [tool_reply(name, args), text_reply("ok")]
        self.run_turn(app, "go")
        return str(app.messages[-2]["content"][0]["content"])

    def test_register_starts_no_process_runs_no_invariant_and_writes_no_file(self):
        marker = self.tmp / "ran"
        log = self.tmp / "git.log"
        self.fake_bin("git", LOG_GIT)
        with mock.patch.dict(os.environ, {"FAKE_LOG": str(log)}):
            registry, errors = self.load(ITEM, commands=[f"touch {marker}"])
        self.assertEqual(errors, [])
        self.assertFalse(log.exists(), "register must not run git")
        self.assertFalse(marker.exists())
        self.assertFalse(self.state_file().exists())
        self.assertFalse(self.state_file().parent.exists(), "register must not create the data folder")
        # the panel still shows the configured invariant, without writing it
        self.assertIn("0/1 wires", registry.panels["tripwire"].render(self.ctx(cwd=self.repo)))
        self.assertFalse(self.state_file().exists())

    def test_a_change_that_breaks_an_invariant_is_named_in_the_tool_result(self):
        app = self.app()
        self.assertIn("passing now", self.command(app, "/tripwire add grep -q good a.txt"))
        seen = self.edit_turn(app)
        self.assertIn(
            '[tripwire] "grep -q good a.txt" was passing before this call and fails now:\n(no output)', seen
        )
        self.assertIn("1. failing  grep -q good a.txt", self.command(app, "/tripwire"))
        self.assertIn('[tripwire] "grep -q good a.txt" passes again', self.edit_turn(app, "good\n"))

    def test_configured_commands_run_after_the_first_change_and_are_saved_then(self):
        marker = self.tmp / "ran"
        app = self.app(commands=[f"touch {marker}"])
        self.assertFalse(self.state_file().exists())
        self.edit_turn(app, "changed\n")
        self.assertTrue(marker.exists())
        self.assertTrue(self.state_file().is_file())

    def test_the_state_is_replaced_atomically(self):
        app = self.app()
        self.command(app, "/tripwire add true")
        with mock.patch("os.replace", wraps=os.replace) as replace:
            self.command(app, "/tripwire add false")
        self.assertEqual(replace.call_count, 1)
        self.assertEqual(replace.call_args.args[1], self.state_file())
        self.assertEqual(sorted(p.name for p in self.state_file().parent.iterdir()), ["state.json"])
        self.assertEqual(oct(self.state_file().stat().st_mode & 0o777), "0o600")

    def test_git_is_measured_after_calls_that_may_change_files_and_not_after_read_only_ones(self):
        app = self.app()
        self.command(app, "/tripwire add true")
        app.registry.register_tool("peek", lambda input, ctx: "seen", read_only=True)
        app.registry.register_tool("poke", lambda input, ctx: "done")
        log = self.tmp / "git.log"
        self.fake_bin("git", LOG_GIT)
        with mock.patch.dict(os.environ, {"FAKE_LOG": str(log)}):
            app.provider.replies[:] = [tool_reply("peek", {}), text_reply("ok")]
            self.run_turn(app, "look")
            self.assertFalse(log.exists(), "a read-only call must not run git")
            app.provider.replies[:] = [tool_reply("poke", {}), text_reply("ok")]
            self.run_turn(app, "change")
            self.assertTrue(log.exists(), "any other call is measured")

    def test_an_unreadable_state_file_is_reported_not_treated_as_no_invariants(self):
        app = self.app()
        self.command(app, "/tripwire add true")
        self.state_file().write_text("{broken")
        seen = self.edit_turn(app)
        self.assertIn(f"[tripwire] the invariants did not run: the tripwire state file {self.state_file()} is unreadable", seen)
        self.assertIn("delete it to start over", seen)
        with self.assertRaisesRegex(ValueError, "is unreadable; delete it to start over"):
            app.registry.commands["tripwire"].run("", self.ctx(cwd=self.repo))
        panel = app.registry.panels["tripwire"].render(self.ctx(cwd=self.repo))
        self.assertIn("tripwire state unreadable", panel)

    def test_an_invariant_that_cannot_start_fails_instead_of_crashing_the_call(self):
        ok, tail = wire(self, "true", self.tmp / "missing-folder", dict(module().DEFAULTS))
        self.assertFalse(ok)
        self.assertTrue(tail.startswith("could not run it: "), tail)

    def test_an_invariant_runs_without_the_model_keys_and_without_stdin(self):
        settings = dict(module().DEFAULTS)
        script = 'test -z "$ANTHROPIC_API_KEY$OPENAI_API_KEY$GEMINI_API_KEY$GOOGLE_API_KEY$BRAVE_API_KEY" && ! read -r x'
        with mock.patch.dict(
            os.environ,
            {k: "secret" for k in ("ANTHROPIC_API_KEY", "OPENAI_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY", "BRAVE_API_KEY")},
        ):
            self.assertEqual(wire(self, script, self.repo, settings), (True, "(no output)"))

    def test_a_timeout_kills_the_whole_process_group_and_returns_promptly(self):
        pidfile = self.tmp / "pid"
        settings = {**module().DEFAULTS, "timeout": 1}
        start = time.monotonic()
        ok, tail = wire(self, f"sleep 30 & echo $! > {pidfile}; wait", self.repo, settings)
        self.assertEqual((ok, tail), (False, "timed out after 1s"))
        self.assertLess(time.monotonic() - start, 10)
        pid = int(pidfile.read_text())
        for _ in range(50):
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                break
            time.sleep(0.1)
        else:
            os.kill(pid, 9)
            self.fail("the sleep started by the invariant survived its timeout")

    def test_timeout_setting_and_tail_limits_apply(self):
        settings = dict(module().DEFAULTS)
        self.assertEqual(wire(self, "seq 1 5; false", self.repo, {**settings, "tail_lines": 2}), (False, "4\n5"))

    def test_git_children_get_no_keys_prompts_or_fsmonitor(self):
        log = self.tmp / "git.log"
        env_log = self.tmp / "env.log"
        self.fake_bin("git", f'#!/bin/sh\necho "$@" > "{log}"\nenv > "{env_log}"\nexit 0\n')
        with mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": "k"}):
            module()._git(self.repo, "status", "--porcelain")
        self.assertEqual(log.read_text().strip(), "-c core.fsmonitor=false status --porcelain")
        env = env_log.read_text()
        self.assertNotIn("ANTHROPIC_API_KEY", env)
        self.assertIn("GIT_TERMINAL_PROMPT=0", env)


@unittest.skipUnless(have("git"), "git is not installed")
class TripwireSettingsTest(ItemTest):
    """The tripwire's settings: notes, glyphs, progress, debounce, managed commands, limits, panel and prompt."""

    def setUp(self):
        super().setUp()
        self.repo = self.git_repo({"a.txt": "good\n"})
        self.frontend = mock.Mock()
        self.frontend.ask.return_value = True
        self._sessions = 0

    def app(self, replies=(), **settings):
        self._sessions += 1
        return self.make_app(
            ITEM, list(replies), cwd=self.repo, settings=settings or None, frontend=self.frontend, session_id=f"s{self._sessions}"
        )

    def command(self, app, line):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            app.run_command(line)
        return out.getvalue()

    def break_turn(self, app, text="bad\n"):
        """One turn in which the model overwrites ``a.txt``; returns the tool results it saw."""
        app.provider.replies[:] = [tool_reply("write", {"path": "a.txt", "content": text}), text_reply("ok")]
        self.run_turn(app, "go")
        texts = []
        for message in app.provider.requests[-1].messages:
            if isinstance(message.get("content"), list):
                texts += [str(b.get("content")) for b in message["content"] if b.get("type") == "tool_result"]
        return "\n".join(texts)

    def test_notes_are_settings(self):
        app = self.app(broke_note="BROKE {cmd}!")
        self.command(app, "/tripwire add grep -q good a.txt")
        self.assertIn("BROKE grep -q good a.txt!", self.break_turn(app))
        self.frontend.notify.assert_not_called()  # notify is off by default

    def test_bad_template_loads_with_the_default_note_and_a_warning_with_the_fix(self):
        app = self.app(still_note="{nope}", broke_note="BROKE {cmd}!")
        (warning,) = app.extension_problems
        self.assertTrue("tripwire: extensions.settings.tripwire.still_note" in warning and "{cmd}" in warning, warning)
        self.assertIn("default note is used", warning)
        self.command(app, "/tripwire add grep -q good a.txt")
        self.assertIn("BROKE grep -q good a.txt!", self.break_turn(app))  # the good template still applies; the wire guards
        self.assertIn("tripwire", app.registry.panels)

    def test_bad_glyph_falls_back_to_the_default_with_a_warning(self):
        app = self.app(ok_glyph="\n")
        (warning,) = app.extension_problems
        self.assertIn("tripwire.ok_glyph must be printable text", warning)
        self.command(app, "/tripwire add true")
        self.assertTrue(app.registry.panels["tripwire"].render(mock.Mock()).startswith("●"))

    def test_progress_and_failure_notice(self):
        app = self.app(notify=True)
        self.command(app, "/tripwire add grep -q good a.txt")
        self.frontend.progress.reset_mock()
        self.break_turn(app)
        calls = [c.args[0] for c in self.frontend.progress.call_args_list]
        self.assertIn("tripwire 1/1: grep -q good a.txt", calls)
        self.assertIsNone(calls[-1])
        self.frontend.notify.assert_called_once()
        text, kind = self.frontend.notify.call_args.args
        self.assertEqual(kind, "warning")
        self.assertIn("grep -q good a.txt", text)

    def test_progress_can_be_turned_off(self):
        app = self.app(progress=False)
        self.command(app, "/tripwire add grep -q good a.txt")
        self.frontend.progress.reset_mock()
        self.break_turn(app)
        self.frontend.progress.assert_not_called()

    def test_debounce_skips_the_next_run(self):
        app = self.app(debounce=600)
        self.command(app, "/tripwire add grep -q good a.txt")
        self.command(app, "/tripwire run")
        self.assertNotIn("tripwire", self.break_turn(app))  # skipped: it ran a moment ago
        self.assertIn("passing", self.command(app, "/tripwire"))  # state not re-run

    def test_commands_setting_adds_managed_invariants(self):
        app = self.app(commands=["grep -q good a.txt"])
        self.assertIn("1. not run  grep -q good a.txt", self.command(app, "/tripwire"))
        self.assertIn("comes from the commands setting", self.command(app, "/tripwire rm 1"))
        self.assertIn("1. not run", self.command(app, "/tripwire"))
        self.assertIn('[tripwire] "grep -q good a.txt" fails:', self.break_turn(app))  # runs with the rest after a change
        self.assertIn("1. failing  grep -q good a.txt", self.command(app, "/tripwire"))
        app = self.app(commands=[])  # removed from settings: gone
        self.assertIn("No tripwires", self.command(app, "/tripwire"))

    def test_commands_keep_hand_added_ones(self):
        app = self.app()
        self.command(app, "/tripwire add true")
        app = self.app(commands=["false"])
        listing = self.command(app, "/tripwire")
        self.assertIn("true", listing)
        self.assertIn("false", listing)

    def test_bad_commands_entry_is_dropped_with_a_warning_and_the_others_still_guard(self):
        app = self.app(commands=["grep -q good a.txt", ""])
        (warning,) = app.extension_problems
        self.assertIn("tripwire.commands must be a list of non-empty command strings", warning)
        self.assertIn("grep -q good a.txt", self.command(app, "/tripwire"))
        self.assertIn('[tripwire] "grep -q good a.txt" fails:', self.break_turn(app))  # the configured wire still guards

    def test_output_limits_default_and_settings(self):
        settings = dict(module().DEFAULTS)
        ok, tail = wire(self, "seq 1 40; false", self.repo, settings)
        self.assertEqual(tail.splitlines()[0], "26")  # the last 15 lines by default
        ok, tail = wire(self, "echo abcdefghij; false", self.repo, {**settings, "clip_chars": 4})
        self.assertEqual(tail, "…ghij")

    def test_panel_glyphs_and_title(self):
        app = self.app(fail_glyph="X", title="WIRES", area="footer")
        self.command(app, "/tripwire add false")
        spec = app.registry.panels["tripwire"]
        self.assertEqual((spec.area, spec.title), ("footer", "WIRES"))
        self.assertTrue(spec.render(mock.Mock()).startswith("X 0/1 wires"))

    def test_disabled_registers_nothing(self):
        app = self.app(enabled=False)
        self.assertNotIn("tripwire", app.registry.panels)

    def test_prompt_note_can_be_replaced_or_dropped(self):
        app = self.app(prompt_note="")
        self.assertNotIn("Tripwires:", app.system_prompt())


if __name__ == "__main__":
    unittest.main()
