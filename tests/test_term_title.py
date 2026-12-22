"""term_title: the title reaches only a terminal, carries no control characters from model or tool text, and is restored."""

import importlib.util
import re
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from minimal.core.app import ConsoleFrontend
from minimal.core.host import Host
from minimal.ui.tui.app import MinimalTui
from minimal.ui.tui.composer import Composer
from support import ROOT, ItemTest, text_reply

ITEM = "extensions/term_title.py"
OSC = "\x1b]0;{}\x07"
PUSH = "\x1b[22;0t"
POP = "\x1b[23;0t"


class Recorder(ConsoleFrontend):
    """A frontend whose terminal is a list: what the core writes for the title, and whether a terminal exists."""

    def __init__(self, available=True):
        super().__init__()
        self.writes = []
        self.available = available

    def terminal_write(self, data):
        if self.available:
            self.writes.append(data)
        return self.available


class Ui:
    """The ``ctx.ui`` of a stand-in context: records what ``set_terminal_title`` got."""

    def __init__(self, available=True):
        self.titles = []
        self.available = available

    def set_terminal_title(self, text):
        if self.available:
            self.titles.append(text)
        return self.available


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

    def app(self, available=True, **settings):
        frontend = Recorder(available)
        app = self.make_app(ITEM, [], settings=settings or None, frontend=frontend)
        app.model, app.provider_name = "m1", "fake"
        self.addCleanup(app.shutdown)
        return app, frontend

    def project(self, app):
        return Path(app.cwd).name

    def plain_ctx(self, cwd="/w/p", branch="main", model="m1", mode=None, ui=None):
        git = SimpleNamespace(branch=branch) if branch is not None else None
        return SimpleNamespace(cwd=cwd, model=model, provider_name="fake", mode=mode, git=lambda: git, ui=ui or Ui())

    def test_session_turn_and_end_set_the_title_between_a_push_and_a_pop(self):
        app, frontend = self.app()
        ctx, name = app.context, self.project(app)
        app.registry.emit("session_start", {"ctx": ctx})
        app.registry.emit("turn_start", {"ctx": ctx, "text": "hi"})
        app.registry.emit("turn_end", {"ctx": ctx, "nested": True, "messages": []})  # a nested agent's end: no change
        app.registry.emit("turn_end", {"ctx": ctx, "nested": False, "messages": []})
        app.shutdown()
        self.assertEqual(
            "".join(frontend.writes),
            PUSH + OSC.format(f"minimal: {name} [idle]") + OSC.format(f"minimal: {name} [working]")
            + OSC.format(f"minimal: {name} [idle]") + POP,
        )

    def test_a_session_switch_and_a_mode_change_refresh_the_title(self):
        app, frontend = self.app(template="{project} {mode}")
        ctx, name = app.context, self.project(app)
        app.registry.emit("session_start", {"ctx": ctx})
        with mock.patch.object(type(ctx), "mode", "plan"):
            app.registry.emit("mode_change", {"ctx": ctx, "old": None, "new": "plan"})
        with mock.patch.object(type(ctx), "mode", "plan"):
            app.registry.emit("session_switch", {"ctx": ctx, "old_id": "a", "new_id": "b"})  # unchanged: no write
        self.assertEqual(frontend.writes, [PUSH + OSC.format(name), OSC.format(f"{name} plan")])

    def test_nothing_is_written_when_there_is_no_terminal_and_the_title_is_retried_when_there_is_one(self):
        app, frontend = self.app(available=False)
        ctx = app.context
        app.registry.emit("session_start", {"ctx": ctx})
        app.registry.emit("turn_start", {"ctx": ctx, "text": "hi"})
        self.assertEqual(frontend.writes, [])
        frontend.available = True
        app.registry.emit("turn_end", {"ctx": ctx, "nested": False, "messages": []})
        self.assertEqual(frontend.writes, [PUSH + OSC.format(f"minimal: {self.project(app)} [idle]")])

    def test_control_characters_in_the_folder_model_and_mode_cannot_inject_a_sequence(self):
        app, frontend = self.app(template="{project} {model} {mode} {branch}")
        git = SimpleNamespace(branch="main")
        ctx = SimpleNamespace(
            cwd="/work/a\x1b]0;evil\x07b\nc", model="m\x1b[31m", provider_name="p", mode="p\x9bq",
            git=lambda: git, ui=app.context.ui,
        )
        app.registry.emit("session_start", {"ctx": ctx})
        written = "".join(frontend.writes)
        self.assertEqual(written, PUSH + OSC.format("a ]0;evil b c m [31m p q main"))
        self.assertEqual(written.count("\x1b"), 2)  # the push's and the one that opens our own sequence
        self.assertEqual(written.count("\x07"), 1)
        self.assertNotIn("\x9b", written)

    def test_a_bad_template_is_a_warning_and_the_default_template_is_used(self):
        app, frontend = self.app(template="{nope} [{state}]")
        (problem,) = app.extension_problems
        self.assertIn("term_title: extensions.settings.term_title.template: template uses {nope}; use only", problem)
        self.assertIn("the default template '{prefix}: {project} [{state}]' is used until you fix it", problem)
        app.registry.emit("session_start", {"ctx": app.context})
        self.assertEqual("".join(frontend.writes), PUSH + OSC.format(f"minimal: {self.project(app)} [idle]"))

    def test_settings_choose_the_words_and_the_limit(self):
        ui = Ui()
        title = self.module.Title({**self.defaults, "prefix": "dev", "idle": "ok", "max_length": 12})
        title.show(self.plain_ctx(cwd="/work/averylongprojectname", ui=ui), "idle")
        self.assertEqual(ui.titles, ["dev: a… [ok]"])

    def test_disabled_registers_nothing(self):
        app, frontend = self.app(enabled=False)
        app.registry.emit("session_start", {"ctx": app.context})
        app.shutdown()
        self.assertEqual(frontend.writes, [])

    def test_the_branch_is_looked_at_every_three_seconds_and_a_change_updates_the_title(self):
        app, frontend = self.app(template="{project}@{branch}")
        ctx, name = app.context, self.project(app)
        info = SimpleNamespace(branch="main")
        timers = []

        class FakeTimer:
            def __init__(self, interval, fn):
                self.interval, self.fn, self.cancelled, self.daemon = interval, fn, False, False
                timers.append(self)

            def start(self):
                pass

            def cancel(self):
                self.cancelled = True

        with mock.patch.object(app, "git_info", lambda: info), mock.patch("threading.Timer", FakeTimer):
            app.registry.emit("session_start", {"ctx": ctx})
            app.registry.emit("session_start", {"ctx": ctx})  # only the first one starts the loop
            self.assertEqual([t.interval for t in timers], [3.0])
            timers[0].fn()  # same branch: no write, the loop re-arms
            self.assertEqual(frontend.writes, [PUSH + OSC.format(f"{name}@main")])
            self.assertEqual(len(timers), 2)
            info.branch = "feature"
            timers[1].fn()
            self.assertEqual(frontend.writes[-1], OSC.format(f"{name}@feature"))
            app.registry.dispose()
            self.assertTrue(timers[-1].cancelled)
            timers[-1].fn()  # a tick that was already running when it was disposed does nothing more
            self.assertEqual(len(timers), 3)

    def test_a_template_without_branch_starts_no_timer(self):
        app, _ = self.app()
        with mock.patch("threading.Timer") as timer:
            app.registry.emit("session_start", {"ctx": app.context})
        timer.assert_not_called()

    def build(self, cwd="/work/shop", state="idle", **values):
        values = {"prefix": "minimal", "project": Path(cwd).name or cwd, "state": state, **values}
        return self.module.build_title(self.defaults["template"], values, self.defaults["max_length"])

    def test_title_names_the_project_folder_and_state(self):
        self.assertEqual(self.build(), "minimal: shop [idle]")
        self.assertEqual(self.build("/", "working"), "minimal: / [working]")

    def test_control_characters_cannot_end_or_inject_a_sequence_into_the_osc(self):
        title = self.build("/work/a\x1b]0;evil\x07b\nc\x9b", prefix="m\x07")
        self.assertEqual(title, "m: a ]0;evil b c [idle]")
        self.assertTrue(title.isprintable())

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
        ui = Ui()
        title = self.module.Title(settings)
        title.show(self.plain_ctx(mode="plan", ui=ui), "working")
        self.assertEqual(ui.titles[-1], "p@main m1/plan busy")
        title.show(self.plain_ctx(branch=None, ui=ui), "idle")  # no repository yet
        self.assertEqual(ui.titles[-1], "p@ m1/ idle")

    def test_git_is_only_asked_when_the_template_uses_it(self):
        ctx = self.plain_ctx()
        ctx.git = mock.Mock(side_effect=AssertionError("git() called"))
        self.module.Title(self.defaults).show(ctx, "idle")

    def test_each_invalid_template_is_a_warning_and_a_tiny_max_length_is_a_load_error(self):
        for template in ("{nope}", "{project", "{0}"):
            with self.subTest(template):
                app = self.make_app(ITEM, [], settings={"template": template}, session_id=f"t{abs(hash(template))}")
                self.assertEqual(len(app.extension_problems), 1, app.extension_problems)
                self.assertIn("template", app.extension_problems[0])
        _, errors = self.load(ITEM, max_length=2)
        self.assertIn("max_length", errors[0])

    def test_title_sets_only_changes_and_restore_gives_the_terminals_title_back(self):
        ui = Ui()
        title = self.module.Title(self.defaults)
        ctx = self.plain_ctx(ui=ui)
        title.show(ctx, "idle")
        title.show(ctx, "idle")
        title.show(ctx, "working")
        title.show(ctx)  # a redraw keeps the state
        title.restore(ctx)
        self.assertEqual(ui.titles, ["minimal: p [idle]", "minimal: p [working]", None])

    def test_an_unwritable_terminal_is_retried(self):
        ui = Ui(available=False)
        title = self.module.Title(self.defaults)
        title.show(self.plain_ctx(ui=ui), "idle")
        self.assertEqual(ui.titles, [])
        ui.available = True
        title.show(self.plain_ctx(ui=ui), "idle")  # the first attempt never reached a terminal
        self.assertEqual(ui.titles, ["minimal: p [idle]"])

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
        written = "".join(sent)
        titles = re.findall("\x1b\\]0;([^\x07]*)\x07", written)
        project = Path(core.cwd).name
        self.assertEqual(written.index(PUSH) + len(PUSH), written.index("\x1b]0;minimal:"))  # saved right before our first title
        self.assertEqual(written.count(PUSH), 1)
        self.assertIn(f"minimal: {project} m [working]", titles)
        self.assertEqual(titles[-1], f"minimal: {project} m [idle]")
        self.assertLess(titles.index(f"minimal: {project} m [working]"), len(titles) - 1)
        with mock.patch.object(sys, "__stdout__", real), mock.patch.object(sys, "stdout", real):
            core.shutdown()  # the UI has exited: the saved title goes back through the real terminal
        real.write.assert_called_once_with(POP)


if __name__ == "__main__":
    unittest.main()
