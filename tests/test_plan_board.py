"""plan_board: the ``plan`` tool, the checklist panel built from the last plan (or the one running now), its settings."""

from __future__ import annotations

import unittest
from types import SimpleNamespace

from support import ItemTest, text_reply, tool_reply

ITEM = "widgets/plan_board.py"
STEPS = [{"text": "a", "status": "done"}, {"text": "b", "status": "pending"}]


def call(id, name, **inp):
    return {"role": "assistant", "content": [{"type": "tool_use", "id": id, "name": name, "input": inp}]}


def result(id, is_error=False):
    return {"role": "user", "content": [{"type": "tool_result", "tool_use_id": id, "content": "x", "is_error": is_error}]}


def text(lines):
    return [row if isinstance(row, str) else "".join(p if isinstance(p, str) else p[0] for p in row) for row in lines]


class PlanBoardTest(ItemTest):
    def panel(self, **settings):
        registry, errors = self.load(ITEM, **settings)
        self.assertEqual(errors, [])
        return registry, next(iter(registry.panels.values()))

    def board(self, messages, **settings):
        _, panel = self.panel(**settings)
        return text(panel.render(SimpleNamespace(messages=messages)) or [])

    # --- registration and settings -------------------------------------------

    def test_defaults_register_a_titled_collapsible_sidebar_panel(self):
        registry, panel = self.panel()
        self.assertEqual((panel.area, panel.title, panel.collapsible, panel.order), ("sidebar", "PLAN", True, 0))
        self.assertIn("plan", registry.tools)

    def test_title_area_order_settings_apply(self):
        _, panel = self.panel(title="TODO", area="left", order=3)
        self.assertEqual((panel.title, panel.area, panel.order), ("TODO", "left", 3))
        self.assertIsNone(self.panel(title="")[1].title)

    def test_enabled_false_registers_nothing(self):
        registry, errors = self.load(ITEM, enabled=False)
        self.assertEqual((errors, registry.panels, "plan" in registry.tools), ([], {}, False))

    def test_bad_settings_are_reported_and_name_the_item(self):
        for values in ({"glyphs": {"done": ""}}, {"glyphs": {"nope": "x"}}, {"styles": {"bar": "not a style!"}}):
            with self.subTest(values):
                _, errors = self.load(ITEM, **values)
                self.assertEqual(len(errors), 1)
                self.assertIn("widgets/plan_board", errors[0])

    def test_plan_board_settings(self):
        messages = [call("p", "plan", steps=STEPS), result("p")]
        default = self.board(messages)
        self.assertEqual(default[0], "1/2")
        self.assertEqual(len(default), 4)
        lines = self.board(messages, bar_width=0, glyphs={"done": "X"})
        self.assertEqual(lines, ["1/2", "X a", lines[2]])
        self.assertTrue(lines[2].endswith(" b"))

    def test_long_steps_are_cut_to_step_width(self):
        messages = [call("p", "plan", steps=[{"text": "w" * 80, "status": "pending"}]), result("p")]
        row = self.board(messages, step_width=10)[2]
        self.assertTrue(row.endswith("…"))
        self.assertLessEqual(len(row.split(" ", 1)[1]), 10)

    def test_prompt_hint_is_added_to_the_system_prompt_unless_switched_off(self):
        app = self.make_app(ITEM, [text_reply("ok")])
        self.run_turn(app, "hi")
        self.assertIn("plan tool", app.provider.requests[0].system)
        app = self.make_app(ITEM, [text_reply("ok")], settings={"prompt_hint": False})
        self.run_turn(app, "hi")
        self.assertNotIn("plan tool", app.provider.requests[0].system)

    # --- the tool -------------------------------------------------------------

    def test_tool_reports_progress_and_rejects_bad_plans(self):
        registry, _ = self.panel(max_steps=2)
        run = registry.tools["plan"].run
        self.assertEqual(run({"steps": STEPS}, self.ctx()), "Plan updated: 1/2 done")
        for bad in (
            {},
            {"steps": []},
            {"steps": STEPS + [{"text": "c", "status": "done"}]},
            {"steps": ["a"]},
            {"steps": [{"text": " ", "status": "done"}]},
            {"steps": [{"text": "a", "status": "later"}]},
        ):
            with self.subTest(bad), self.assertRaises(ValueError):
                run(bad, self.ctx())

    def test_a_real_turn_draws_the_plan_the_model_sent(self):
        app = self.make_app(ITEM, [tool_reply("plan", {"steps": STEPS}), text_reply("done")])
        self.run_turn(app, "go")
        self.assertEqual(text(app.registry.panels["plan_board"].render(app.context))[0], "1/2")

    # --- the panel ------------------------------------------------------------

    def test_hidden_without_a_plan_and_a_failed_plan_call_is_ignored(self):
        self.assertEqual(self.board([{"role": "user", "content": "go"}]), [])
        self.assertEqual(self.board([call("p", "plan", steps=STEPS), result("p", is_error=True)]), [])
        self.assertEqual(self.board([call("p", "plan", steps=STEPS)]), [])  # no result yet

    def test_the_last_successful_plan_wins(self):
        newer = [{"text": "a", "status": "done"}, {"text": "b", "status": "done"}]
        messages = [
            call("p1", "plan", steps=STEPS),
            result("p1"),
            call("p2", "plan", steps=newer),
            result("p2"),
            call("p3", "plan", steps=[{"text": "z", "status": "pending"}]),
            result("p3", is_error=True),
        ]
        self.assertEqual(self.board(messages)[0], "2/2")

    def test_live_events_show_the_running_plan_until_the_turn_ends(self):
        _, panel = self.panel()
        ctx = SimpleNamespace(messages=[])
        panel.live(ctx, {"kind": "start"})
        self.assertIsNone(panel.render(ctx))
        panel.live(ctx, {"kind": "tool_result", "call": {"name": "plan", "input": {"steps": STEPS}}, "result": {}})
        self.assertEqual(text(panel.render(ctx))[0], "1/2")
        panel.live(ctx, {"kind": "tool_result", "call": {"name": "plan", "input": {"steps": []}}, "result": {"is_error": True}})
        self.assertEqual(text(panel.render(ctx))[0], "1/2")  # a failed call keeps the previous plan
        panel.live(ctx, {"kind": "end"})
        self.assertIsNone(panel.render(ctx))

    def test_progress_bar_fills_with_the_share_of_done_steps(self):
        steps = [{"text": str(i), "status": "done" if i < 2 else "pending"} for i in range(4)]
        bar = self.board([call("p", "plan", steps=steps), result("p")], bar_width=8)[1]
        self.assertEqual(bar, "████" + "░" * 4)


if __name__ == "__main__":
    unittest.main()
