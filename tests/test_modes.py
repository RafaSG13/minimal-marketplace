"""modes: plan mode blocks every tool that changes things, including those that ask per call; reloads keep the mode."""

from __future__ import annotations

import json
import threading
import unittest
from unittest import mock

from minimal.core.app import App
from minimal.core.session import Session
from minimal.extensions.registry import Registry
from support import ROOT, ItemTest, text_reply, tool_reply

ITEM = "extensions/modes.py"
TOOLS = {"ast_grep": str(ROOT / "tools/ast_grep.py"), "docker": str(ROOT / "tools/docker.py")}
PLAN = "I read the code.\n\n1. Edit foo.py.\n2. Update the tests.\n"
APPROVED = "The plan is approved. Execute it."
GATE_WAIT = 5

LOG_ARGV = '#!/bin/sh\necho "$@" >> "$FAKE_LOG"\n'


class ModesTest(ItemTest):
    def setUp(self):
        super().setUp()
        self.frontend = mock.Mock()
        self.frontend.ask.return_value = True

    def app(self, replies=(), settings=None, extra=()):
        frontend = mock.Mock()
        frontend.ask.return_value = True
        self.frontend = frontend
        app = self.make_app(ITEM, list(replies), extra=[TOOLS[name] for name in extra], settings=settings, frontend=frontend)
        self.changes = []
        app.registry.on("mode_change", lambda e: self.changes.append((e["old"], e["new"])))
        return app

    def propose_plan(self, app, text=PLAN):
        app.messages.extend([{"role": "user", "content": "plan it"}, {"role": "assistant", "content": text}])

    def raw_app(self, settings):
        """An ``App`` loaded with ``settings`` as they are, returning it with the reload errors (no assertion on them)."""
        (self.tmp / "settings.json").write_text(json.dumps({"extensions": {"settings": {"modes": settings}}}))
        app = App(
            registry=Registry(),
            session=Session("t", self.tmp / "t.jsonl"),
            cwd=str(self.tmp),
            auto_approve=True,
            frontend=self.frontend,
            trust_project=True,
            extra_extensions=[str(ROOT / ITEM)],
        )
        _, errors = app.reload_extensions()
        return app, errors

    @staticmethod
    def offered(app, request=-1):
        return set(app.provider.requests[request].tools)


class PlanModeTest(ModesTest):
    def test_the_item_names_no_tool_of_the_marketplace(self):
        app = self.app([text_reply("a")], extra=("ast_grep", "docker"))
        self.assertEqual(app.context.mode_info("plan").exclude_tools, ())

    def test_a_read_only_call_to_a_per_call_tool_runs_in_plan_mode_and_a_changing_one_is_refused(self):
        self.fake_bin("ast-grep", '#!/bin/sh\necho match\n')
        app = self.app(
            [
                tool_reply("ast_grep_rewrite", {"pattern": "a($X)", "rewrite": "b($X)"}, "p"),
                text_reply("previewed"),
            ],
            extra=("ast_grep",),
        )
        app.context.set_mode("plan")
        self.run_turn(app, "preview")
        result = app.messages[-2]["content"][0]
        self.assertFalse(result.get("is_error"), result)

    def test_a_call_to_such_a_tool_in_plan_mode_is_refused_and_nothing_runs(self):
        log = self.tmp / "ast.log"
        self.fake_bin("ast-grep", LOG_ARGV)
        with mock.patch.dict("os.environ", {"FAKE_LOG": str(log)}):
            app = self.app(
                [tool_reply("ast_grep_rewrite", {"pattern": "a($X)", "rewrite": "b($X)", "apply": True}), text_reply("ok")],
                extra=("ast_grep",),
            )
            app.context.set_mode("plan")
            self.run_turn(app, "rewrite")
        result = app.messages[-2]["content"][0]
        self.assertTrue(result["is_error"])
        self.assertIn("ast_grep_rewrite is blocked", result["content"])
        self.assertIn("only the user can change the mode", result["content"])
        self.assertFalse(log.exists())

    def test_modes_and_the_current_mode_survive_a_reload_without_problems(self):
        app = self.app([text_reply("a")], extra=("ast_grep",))
        app.context.set_mode("plan")
        _, errors = app.reload_extensions()
        self.assertEqual((errors, app.extension_problems), ([], []))
        self.assertEqual(list(app.context.modes()), ["plan", "build"])
        self.assertEqual(app.mode, "plan")


class ModeRestrictionTest(ModesTest):
    def test_plan_is_read_only_for_every_tool_and_build_is_unrestricted(self):
        app = self.app()
        self.assertEqual(list(app.context.modes()), ["plan", "build"])
        plan, build = app.context.mode_info("plan"), app.context.mode_info("build")
        self.assertTrue(plan.read_only)
        self.assertIsNone(plan.tools)
        self.assertIn("numbered plan", plan.system_note)
        self.assertEqual((build.tools, build.exclude_tools, build.read_only), (None, (), False))
        self.assertIn("approved", build.system_note)

    def test_plan_offers_reads_and_a_later_tool_that_does_not_ask_but_not_writes(self):
        app = self.app([text_reply("ok")])
        app.registry.register_tool("ask_user", lambda input, ctx: "answer")
        app.registry.register_tool("deploy", lambda input, ctx: "deployed", confirm=True)
        app.context.set_mode("plan")
        self.run_turn(app, "go")
        offered = self.offered(app, 0)
        self.assertLessEqual({"read", "grep", "glob", "ask_user"}, offered)
        self.assertTrue({"write", "edit", "bash", "deploy"}.isdisjoint(offered))
        self.assertIn("plan mode", app.system_prompt())

    def test_plan_refuses_write_edit_and_bash_calls_and_build_runs_them(self):
        target = self.tmp / "out.txt"
        calls = [
            ("write", {"path": str(target), "content": "x"}),
            ("edit", {"path": str(target), "old_text": "a", "new_text": "b"}),
            ("bash", {"command": "touch " + str(self.tmp / "ran")}),
        ]
        app = self.app()
        app.context.set_mode("plan")
        for index, (name, args) in enumerate(calls):
            app.provider.replies[:] = [tool_reply(name, args, f"c{index}"), text_reply("done")]
            self.run_turn(app, f"try {name}")
            result = app.messages[-2]["content"][0]
            self.assertTrue(result["is_error"], name)
            self.assertIn("plan mode", result["content"])
            self.assertIn("only the user can change the mode", result["content"])
        self.assertFalse(target.exists())
        self.assertFalse((self.tmp / "ran").exists())
        app.context.set_mode("build")
        app.provider.replies[:] = [tool_reply("write", calls[0][1], "w"), text_reply("done")]
        self.run_turn(app, "now write")
        self.assertFalse(app.messages[-2]["content"][0].get("is_error"))
        self.assertEqual(target.read_text(), "x")

    def test_plan_allows_reading(self):
        (self.tmp / "a.txt").write_text("hello")
        app = self.app([tool_reply("read", {"path": str(self.tmp / "a.txt")}), text_reply("done")])
        app.context.set_mode("plan")
        self.run_turn(app, "read it")
        result = app.messages[-2]["content"][0]
        self.assertFalse(result.get("is_error"))
        self.assertIn("hello", result["content"])


class GateAndDefaultTest(ModesTest):
    def wait_for_gate(self):
        for thread in threading.enumerate():
            if thread.name == "modes-gate":
                thread.join(GATE_WAIT)
                self.assertFalse(thread.is_alive(), "the plan gate is still waiting")

    def test_default_starts_in_that_mode_and_off_leaves_none(self):
        app = self.app(settings={"default": "plan"})
        app.begin()
        self.assertEqual(app.mode, "plan")
        app = self.app(settings={"default": "off"})
        app.begin()
        self.assertIsNone(app.mode)

    def test_approving_sends_the_configured_message_and_min_steps_decides_what_a_plan_is(self):
        app = self.app(settings={"approve_message": "Go ahead.", "min_steps": 3})
        app.messages.append({"role": "assistant", "content": PLAN})  # two steps: not a plan with min_steps 3
        app.context.set_mode("plan")
        app.context.set_mode("build")
        self.wait_for_gate()
        self.frontend.ask.assert_not_called()
        app.context.set_mode("plan")
        app.messages.append({"role": "assistant", "content": PLAN + "3. Ship it.\n"})
        app.context.set_mode("build")
        self.wait_for_gate()
        self.frontend.ask.assert_called_once()
        self.assertEqual(list(app.queued), ["Go ahead."])

    def test_approve_gate_false_switches_without_asking(self):
        app = self.app(settings={"approve_gate": False})
        app.messages.append({"role": "assistant", "content": PLAN})
        app.context.set_mode("plan")
        app.context.set_mode("build")
        self.wait_for_gate()
        self.frontend.ask.assert_not_called()
        self.assertEqual((app.mode, list(app.queued)), ("build", []))

    def test_declining_returns_to_plan_mode(self):
        app = self.app()
        self.frontend.ask.return_value = False
        app.messages.append({"role": "assistant", "content": PLAN})
        app.context.set_mode("plan")
        app.context.set_mode("build")
        self.wait_for_gate()
        self.assertEqual((app.mode, list(app.queued)), ("plan", []))

    def test_approving_a_plan_queues_the_execute_message_and_asks_with_the_plan(self):
        app = self.app()
        self.propose_plan(app)
        app.context.set_mode("plan")
        self.assertEqual(list(app.queued), [])
        app.context.set_mode("build")
        self.wait_for_gate()
        self.frontend.ask.assert_called_once()
        question = self.frontend.ask.call_args.args[0]
        self.assertIn("Approve", question)
        self.assertIn("Edit foo.py", question)
        self.assertEqual(list(app.queued), [APPROVED])
        self.assertEqual(app.mode, "build")

    def test_a_plan_in_content_blocks_counts_and_only_the_last_assistant_message_does(self):
        app = self.app()
        app.messages.extend(
            [
                {"role": "assistant", "content": [{"type": "text", "text": PLAN}]},
                {"role": "user", "content": "thanks"},
                {"role": "assistant", "content": [{"type": "text", "text": "Done, nothing else to plan."}]},
            ]
        )
        app.context.set_mode("plan")
        app.context.set_mode("build")
        self.wait_for_gate()
        self.frontend.ask.assert_not_called()
        self.assertEqual(list(app.queued), [])

    def test_a_plan_in_content_blocks_is_asked_about(self):
        app = self.app()
        app.messages.append({"role": "assistant", "content": [{"type": "text", "text": PLAN}]})
        app.context.set_mode("plan")
        app.context.set_mode("build")
        self.wait_for_gate()
        self.frontend.ask.assert_called_once()

    def test_denying_goes_back_to_plan_notifies_and_does_not_ask_again(self):
        app = self.app()
        self.frontend.ask.return_value = False
        self.propose_plan(app)
        app.context.set_mode("plan")
        app.context.set_mode("build")
        self.wait_for_gate()
        self.assertEqual(app.mode, "plan")
        self.assertEqual(list(app.queued), [])
        self.frontend.ask.assert_called_once()
        # The gate thread may report its switch before this recorder hears of the first one.
        self.assertCountEqual(self.changes, [(None, "plan"), ("plan", "build"), ("build", "plan")])
        message, kind = self.frontend.notify.call_args.args
        self.assertIn("not approved", message)
        self.assertEqual(kind, "info")

    def test_other_switches_never_ask(self):
        app = self.app()
        self.propose_plan(app)
        app.context.set_mode("build")  # from no mode
        app.context.set_mode("plan")
        app.context.set_mode(None)  # leaving plan for no mode
        self.wait_for_gate()
        self.frontend.ask.assert_not_called()
        self.assertEqual(list(app.queued), [])

    def test_disposing_the_extension_while_the_question_is_open_drops_the_answer(self):
        release = threading.Event()
        asked = threading.Event()

        def slow_ask(question):
            asked.set()
            release.wait(GATE_WAIT)
            return True

        app = self.app()
        self.frontend.ask.side_effect = slow_ask
        self.propose_plan(app)
        app.context.set_mode("plan")
        app.context.set_mode("build")
        self.assertTrue(asked.wait(GATE_WAIT))
        app.registry.dispose()
        release.set()
        self.wait_for_gate()
        self.assertEqual(list(app.queued), [])

    def test_a_second_switch_while_the_question_is_open_does_not_ask_again(self):
        release = threading.Event()
        asked = threading.Event()

        def slow_ask(question):
            asked.set()
            release.wait(GATE_WAIT)
            return True

        app = self.app()
        self.frontend.ask.side_effect = slow_ask
        self.propose_plan(app)
        app.context.set_mode("plan")
        app.context.set_mode("build")
        self.assertTrue(asked.wait(GATE_WAIT))
        app.context.set_mode("plan")
        app.context.set_mode("build")
        release.set()
        self.wait_for_gate()
        self.frontend.ask.assert_called_once()
        self.assertEqual(list(app.queued), [APPROVED])
        # The gate is free again once answered.
        self.frontend.ask.side_effect = None
        app.context.set_mode("plan")
        app.context.set_mode("build")
        self.wait_for_gate()
        self.assertEqual(self.frontend.ask.call_count, 2)

    def test_the_gate_asks_off_the_thread_that_switched_the_mode(self):
        asked_on = []
        app = self.app()
        self.frontend.ask.side_effect = lambda question: asked_on.append(threading.get_ident()) or True
        self.propose_plan(app)
        app.context.set_mode("plan")
        app.context.set_mode("build")
        self.wait_for_gate()
        self.assertEqual(len(asked_on), 1)
        self.assertNotEqual(asked_on[0], threading.get_ident())

    def test_nothing_is_queued_if_the_user_left_build_while_the_question_was_open(self):
        app = self.app()
        self.propose_plan(app)
        self.frontend.ask.side_effect = lambda question: app.context.set_mode(None) or True
        app.context.set_mode("plan")
        app.context.set_mode("build")
        self.wait_for_gate()
        self.assertEqual(list(app.queued), [])
        self.assertIsNone(app.mode)

    def test_a_failing_question_is_reported_and_the_switch_stands(self):
        app = self.app()
        self.frontend.ask.side_effect = RuntimeError("no terminal")
        self.propose_plan(app)
        app.context.set_mode("plan")
        app.context.set_mode("build")  # must not raise
        self.wait_for_gate()
        self.assertEqual(app.mode, "build")
        self.assertEqual(list(app.queued), [])
        message, kind = self.frontend.notify.call_args.args
        self.assertIn("plan gate failed (no terminal)", message)
        self.assertEqual(kind, "warning")
        # The lock was released: the gate works again.
        self.frontend.ask.side_effect = None
        app.context.set_mode("plan")
        app.context.set_mode("build")
        self.wait_for_gate()
        self.assertEqual(list(app.queued), [APPROVED])

    def test_a_handler_failure_is_reported_not_raised(self):
        app = self.app()
        self.propose_plan(app)
        app.context.set_mode("plan")
        with mock.patch("threading.Thread", side_effect=RuntimeError("cannot start thread")):
            app.context.set_mode("build")  # must not raise
        message, kind = self.frontend.notify.call_args.args
        self.assertIn("cannot start thread", message)
        self.assertEqual(kind, "warning")
        # The lock was released: the gate works again.
        app.context.set_mode("plan")
        app.context.set_mode("build")
        self.wait_for_gate()
        self.frontend.ask.assert_called_once()

    def test_default_plan_or_build_sets_the_mode_at_session_start(self):
        for wanted in ("plan", "build"):
            with self.subTest(wanted):
                app = self.app(settings={"default": wanted})
                app.begin()
                self.assertEqual(app.mode, wanted)

    def test_no_default_or_off_leaves_no_mode(self):
        for settings in (None, {"default": ""}, {"default": "off"}, {"default": "none"}):
            with self.subTest(settings):
                app = self.app(settings=settings)
                app.begin()
                self.assertIsNone(app.mode)
        self.frontend.notify.assert_not_called()

    def test_default_does_not_override_a_mode_already_set(self):
        app = self.app(settings={"default": "plan"})
        app.context.set_mode("build")
        self.changes.clear()
        app.begin()
        self.assertEqual(app.mode, "build")
        self.assertEqual(self.changes, [])

    def test_a_bad_default_is_a_reload_error_naming_the_choices_and_starts_with_no_mode(self):
        app, errors = self.raw_app({"default": "review"})
        self.assertEqual(len(errors), 1)
        self.assertIn("extensions.settings.modes.default", errors[0])
        app.begin()
        self.assertIsNone(app.mode)

    def test_a_default_of_the_wrong_type_is_a_reload_error_and_keeps_no_mode(self):
        app, errors = self.raw_app({"default": 3})
        self.assertEqual(len(errors), 1)
        self.assertIn("modes.default must be str", errors[0])
        app.begin()
        self.assertIsNone(app.mode)

    def test_notes_are_settings(self):
        app = self.app(settings={"plan_note": "PLAN!", "build_note": ""})
        self.assertEqual(app.context.mode_info("plan").system_note, "PLAN!")
        self.assertEqual(app.context.mode_info("build").system_note, "")

    def test_an_empty_approve_message_sends_nothing_on_yes(self):
        app = self.app(settings={"approve_message": ""})
        app.context.set_mode("plan")
        self.propose_plan(app)
        app.context.set_mode("build")
        self.wait_for_gate()
        self.frontend.ask.assert_called_once()
        self.assertEqual(list(app.queued), [])

    def test_min_steps_decides_what_counts_as_a_plan(self):
        one_step = "Do it:\n\n1. Edit foo.py.\n"
        app = self.app()
        app.context.set_mode("plan")
        self.propose_plan(app, one_step)
        app.context.set_mode("build")
        self.wait_for_gate()
        self.frontend.ask.assert_not_called()
        loose = self.app(settings={"min_steps": 1})
        loose.context.set_mode("plan")
        self.propose_plan(loose, one_step)
        loose.context.set_mode("build")
        self.wait_for_gate()
        self.frontend.ask.assert_called_once()
        strict = self.app(settings={"min_steps": 3})
        strict.context.set_mode("plan")
        self.propose_plan(strict)
        strict.context.set_mode("build")
        self.wait_for_gate()
        self.frontend.ask.assert_not_called()

    def test_preview_chars_cuts_the_plan_in_the_question(self):
        app = self.app(settings={"preview_chars": 100})
        app.context.set_mode("plan")
        self.propose_plan(app, PLAN + "3. " + "x" * 500)
        app.context.set_mode("build")
        self.wait_for_gate()
        question = self.frontend.ask.call_args.args[0]
        self.assertLess(len(question), 200)
        self.assertNotIn("x" * 60, question)

    def test_bad_values_are_load_errors(self):
        for settings, needle in (({"min_steps": 0}, "min_steps"), ({"preview_chars": 5}, "preview_chars"), ({"approve_gate": 1}, "approve_gate")):
            with self.subTest(settings):
                _, errors = self.raw_app(settings)
                self.assertEqual(len(errors), 1, errors)
                self.assertIn(needle, errors[0])


if __name__ == "__main__":
    unittest.main()
