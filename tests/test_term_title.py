"""term_title: the title reaches only a terminal, carries no control characters from model or tool text, and is restored."""

import importlib.util
import io
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from minimal.core.host import Host
from minimal.ui.tui.app import MinimalTui
from minimal.ui.tui.composer import Composer
from support import ROOT, ItemTest, text_reply

ITEM = "extensions/term_title.py"
OSC = "\x1b]0;{}\x07"
PUSH = "\x1b[22;0t"
POP = "\x1b[23;0t"


class Stream(io.StringIO):
    """A stand-in for the real terminal."""

    def __init__(self, tty):
        super().__init__()
        self.tty = tty

    def isatty(self):
        return self.tty


def load_module(path):
    spec = importlib.util.spec_from_file_location(path.stem, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class TermTitleTest(ItemTest, unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        super().setUp()
        self.module = load_module(ROOT / ITEM)
        self.defaults = {
            "template": "{prefix}: {project} [{state}]",
            "prefix": "minimal",
            "idle": "idle",
            "working": "working",
            "max_length": 100,
            "restore": "",
            "push_pop": True,
        }

    def terminal(self, tty=True):
        stream = Stream(tty)
        for name in ("__stdout__", "stdout"):
            patcher = mock.patch.object(sys, name, stream)
            patcher.start()
            self.addCleanup(patcher.stop)
        return stream

    def title_ctx(self, cwd="/work/shop", model="m1", mode=None):
        return self.ctx(
            cwd=cwd,
            model=model,
            provider_name="fake",
            mode=mode,
            git=lambda: mock.Mock(branch="main"),
        )

    def loaded(self, **settings):
        registry, errors = self.load(ITEM, **settings)
        self.assertEqual(errors, [])
        return registry

    def test_session_turn_and_end_set_the_title_between_a_push_and_a_pop(self):
        stream = self.terminal()
        registry = self.loaded()
        ctx = self.title_ctx()
        registry.emit("session_start", {"ctx": ctx})
        registry.emit("turn_start", {"ctx": ctx, "text": "hi"})
        registry.emit("turn_end", {"ctx": ctx, "nested": True, "messages": []})  # a nested agent's end: no change
        registry.emit("turn_end", {"ctx": ctx, "nested": False, "messages": []})
        registry.dispose()
        self.assertEqual(
            stream.getvalue(),
            PUSH + OSC.format("minimal: shop [idle]") + OSC.format("minimal: shop [working]")
            + OSC.format("minimal: shop [idle]") + POP,
        )

    def test_nothing_is_written_when_there_is_no_terminal(self):
        stream = self.terminal(tty=False)
        registry = self.loaded()
        ctx = self.title_ctx()
        registry.emit("session_start", {"ctx": ctx})
        registry.emit("turn_start", {"ctx": ctx, "text": "hi"})
        registry.dispose()
        self.assertEqual(stream.getvalue(), "")

    def test_control_characters_in_the_folder_model_and_mode_cannot_inject_a_sequence(self):
        stream = self.terminal()
        registry = self.loaded(template="{project} {model} {mode} {branch}")
        ctx = self.title_ctx(cwd="/work/a\x1b]0;evil\x07b\nc", model="m\x1b[31m", mode="p\x9bq")
        registry.emit("session_start", {"ctx": ctx})
        written = stream.getvalue()
        self.assertEqual(written, PUSH + OSC.format("a ]0;evil b c m [31m p q main"))
        self.assertEqual(written.count("\x1b"), 2)  # the push's and the one that opens our own sequence
        self.assertEqual(written.count("\x07"), 1)
        self.assertNotIn("\x9b", written)

    def test_a_bad_template_is_a_warning_and_the_default_template_is_used(self):
        stream = self.terminal()
        registry, errors = self.load(ITEM, template="{nope} [{state}]")
        self.assertEqual(errors, [])
        registry.emit("session_start", {"ctx": self.title_ctx()})
        self.assertEqual(stream.getvalue(), PUSH + OSC.format("minimal: shop [idle]"))
        app = self.make_app(ITEM, [], settings={"template": "{project"})
        (problem,) = app.extension_problems
        self.assertIn("term_title: extensions.settings.term_title.template: template is not valid", problem)
        self.assertIn("the default template '{prefix}: {project} [{state}]' is used until you fix it", problem)

    def test_settings_choose_the_words_the_limit_and_the_restore_title(self):
        stream = self.terminal()
        registry = self.loaded(prefix="dev", idle="ok", max_length=12, restore="shell", push_pop=False)
        registry.emit("session_start", {"ctx": self.title_ctx(cwd="/work/averylongprojectname")})
        registry.dispose()
        self.assertEqual(stream.getvalue(), OSC.format("dev: a… [ok]") + OSC.format("shell"))

    def test_disabled_registers_nothing(self):
        stream = self.terminal()
        registry = self.loaded(enabled=False)
        self.assertEqual(registry.widgets, {})
        registry.emit("session_start", {"ctx": self.title_ctx()})
        self.assertEqual(stream.getvalue(), "")

    def plain_ctx(self, cwd="/w/p", branch="main", model="m1", mode=None):
        git = SimpleNamespace(branch=branch) if branch is not None else None
        return SimpleNamespace(cwd=cwd, model=model, provider_name="fake", mode=mode, git=lambda: git)

    def build(self, cwd="/work/shop", state="idle", **values):
        values = {"prefix": "minimal", "project": Path(cwd).name or cwd, "state": state, **values}
        return self.module.build_title(self.defaults["template"], values, self.defaults["max_length"])

    def test_title_names_the_project_folder_and_state(self):
        self.assertEqual(self.build(), "minimal: shop [idle]")
        self.assertEqual(self.build("/", "working"), "minimal: / [working]")

    def test_control_characters_cannot_end_or_inject_a_sequence_into_the_osc(self):
        title = self.build("/work/a\x1b]0;evil\x07b\nc\x9b", prefix="m\x07")
        self.assertEqual(title, "m: a ]0;evil b c [idle]")
        sequence = self.module.osc_title(title + "\x07\x1b\\x")
        self.assertEqual(sequence.count("\x1b"), 1)
        self.assertEqual(sequence.count("\x07"), 1)
        self.assertTrue(sequence.startswith("\x1b]0;") and sequence.endswith("\x07"))

    def test_long_project_names_are_cut_but_keep_the_state(self):
        title = self.build("/work/" + "p" * 300, "working")
        self.assertEqual(len(title), 100)
        self.assertTrue(title.endswith("…" + " [working]"))
        self.assertTrue(title.startswith("minimal: ppp"))

    def test_a_template_without_project_is_cut_at_the_end(self):
        title = self.module.build_title("{prefix} " + "x" * 50, {"prefix": "m"}, 20)
        self.assertEqual((len(title), title[-1]), (20, "…"))

    def test_custom_template_with_branch_model_mode_and_state_words(self):
        settings = {**self.defaults, "template": "{project}@{branch} {model}/{mode} {state}", "working": "busy"}
        writes = []
        title = self.module.Title(settings, SimpleNamespace(write=lambda data: writes.append(data) or True))
        title.show(self.plain_ctx(mode="plan"), "working")
        self.assertEqual(writes[-1], "\x1b]0;p@main m1/plan busy\x07")
        title.show(self.plain_ctx(branch=None), "idle")  # no repository yet
        self.assertEqual(writes[-1], "\x1b]0;p@ m1/ idle\x07")

    def test_git_is_only_asked_when_the_template_uses_it(self):
        ctx = self.plain_ctx()
        ctx.git = mock.Mock(side_effect=AssertionError("git() called"))
        title = self.module.Title(self.defaults, SimpleNamespace(write=lambda data: True))
        title.show(ctx, "idle")

    def test_each_invalid_template_is_a_warning_and_a_tiny_max_length_is_a_load_error(self):
        for template in ("{nope}", "{project", "{0}"):
            with self.subTest(template):
                app = self.make_app(ITEM, [], settings={"template": template}, session_id=f"t{abs(hash(template))}")
                self.assertEqual(len(app.extension_problems), 1, app.extension_problems)
                self.assertIn("template", app.extension_problems[0])
        _, errors = self.load(ITEM, max_length=2)
        self.assertIn("max_length", errors[0])

    def test_title_writes_only_changes_and_restores_once(self):
        writes = []
        title = self.module.Title(self.defaults, SimpleNamespace(write=lambda data: writes.append(data) or True))
        ctx = self.plain_ctx()
        title.show(ctx, "idle")
        title.show(ctx, "idle")
        title.show(ctx, "working")
        title.show(ctx)  # a redraw keeps the state
        title.restore()
        title.restore()
        self.assertEqual(
            writes,
            [PUSH, OSC.format("minimal: p [idle]"), OSC.format("minimal: p [working]"), POP],
        )

    def test_push_pop_off_never_pushes_or_pops(self):
        writes = []
        terminal = SimpleNamespace(write=lambda data: writes.append(data) or True)
        title = self.module.Title({**self.defaults, "push_pop": False}, terminal)
        title.show(self.plain_ctx(), "idle")
        title.restore()
        self.assertEqual(writes, [OSC.format("minimal: p [idle]")])
        writes.clear()
        title = self.module.Title({**self.defaults, "push_pop": False, "restore": "shell"}, terminal)
        title.show(self.plain_ctx(), "idle")
        title.restore()
        self.assertEqual(writes[-1], OSC.format("shell"))

    def test_restore_setting_is_cleaned_of_control_characters(self):
        writes = []
        terminal = SimpleNamespace(write=lambda data: writes.append(data) or True)
        title = self.module.Title({**self.defaults, "restore": "my\x1b shell"}, terminal)
        title.show(self.plain_ctx(), "idle")
        title.restore()
        self.assertEqual(writes[-1], OSC.format("my shell"))

    def test_unwritable_terminal_is_retried_and_nothing_is_popped(self):
        writes, available = [], [False]
        terminal = SimpleNamespace(write=lambda data: writes.append(data) if available[0] else False)
        title = self.module.Title(self.defaults, terminal)
        title.show(self.plain_ctx(), "idle")
        title.restore()
        self.assertEqual(writes, [])
        available[0] = True
        title.show(self.plain_ctx(), "idle")  # the first attempt never reached a terminal
        self.assertEqual(writes[-1], OSC.format("minimal: p [idle]"))

    def test_terminal_prefers_the_running_ui_driver_over_stdout(self):
        sent = []
        terminal = self.module.Terminal()
        terminal.app = SimpleNamespace(is_running=True, _driver=SimpleNamespace(write=sent.append))
        stdout = mock.MagicMock()
        stdout.isatty.return_value = True
        with mock.patch.object(sys, "__stdout__", stdout), mock.patch.object(sys, "stdout", stdout):
            self.assertTrue(terminal.write("a"))
        self.assertEqual(sent, ["a"])
        stdout.write.assert_not_called()

    def test_terminal_never_writes_to_a_captured_or_non_tty_stdout(self):
        real = mock.MagicMock()
        real.isatty.return_value = True
        terminal = self.module.Terminal()
        with mock.patch.object(sys, "__stdout__", real):
            with mock.patch.object(sys, "stdout", io.StringIO()):  # Textual's capture, while its UI runs
                self.assertFalse(terminal.write("x"))
            with mock.patch.object(sys, "stdout", real):
                self.assertTrue(terminal.write("y"))
            real.isatty.return_value = False  # piped output
            with mock.patch.object(sys, "stdout", real):
                self.assertFalse(terminal.write("z"))
        real.write.assert_called_once_with("y")

    async def test_ui_sends_working_while_a_turn_runs_idle_after_and_restores_on_exit(self):
        sent = []
        core = self.make_app(
            ITEM, [text_reply("done")], settings={"template": "{prefix}: {project} {model} [{state}]"}
        )
        core.provider_name = "fake"
        tui = MinimalTui(Host(core))
        real = mock.MagicMock()
        real.isatty.return_value = True
        with mock.patch("textual.drivers.headless_driver.HeadlessDriver.write", lambda driver, data: sent.append(data)):
            async with tui.run_test() as pilot:
                tui.query_one("#prompt", Composer).set_text("hi")
                await pilot.press("enter")
                for _ in range(100):
                    await pilot.pause(0.05)
                    if not tui.busy:
                        break
        sent = [data for data in sent if data.startswith("\x1b]0;") or data == PUSH]
        titles = [data[4:-1] for data in sent if data.startswith("\x1b]0;")]
        project = Path(core.cwd).name
        self.assertEqual(sent[0], PUSH)
        self.assertIn(f"minimal: {project} m [working]", titles)
        self.assertEqual(titles[-1], f"minimal: {project} m [idle]")
        self.assertLess(titles.index(f"minimal: {project} m [working]"), len(titles) - 1)
        with mock.patch.object(sys, "__stdout__", real), mock.patch.object(sys, "stdout", real):
            core.shutdown()  # the UI has exited: the saved title goes back through the real terminal
        real.write.assert_called_once_with(POP)


if __name__ == "__main__":
    unittest.main()
