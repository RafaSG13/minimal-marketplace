"""worklog: the plan and note tools, the panel with both sections, /worklog and /ends, and the per-project state file."""

import contextlib
import io
import json
import os
import unittest
from types import SimpleNamespace
from unittest import mock

from minimal import config

from support import ItemTest, text_reply, tool_reply

ITEM = "extensions/worklog.py"
STEPS = [{"text": "a", "status": "done"}, {"text": "b", "status": "pending"}]


def text(lines):
    """The panel's lines as plain strings."""
    if lines is None:
        return None
    return [row if isinstance(row, str) else "".join(p if isinstance(p, str) else p[0] for p in row) for row in lines]


class WorklogTest(ItemTest):
    def setUp(self):
        super().setUp()
        self.work = self.tmp / "work"
        self.work.mkdir()

    def loaded(self, **settings):
        registry, errors = self.load(ITEM, **settings)
        self.assertEqual(errors, [])
        return registry

    def folder(self):
        return config.project_data_dir(str(self.tmp)) / "worklog"

    def state(self):
        return json.loads((self.folder() / "state.json").read_text())

    def note(self, registry, session="sess1", **input):
        return registry.tools["note"].run(input, self.ctx(cwd=self.work, session_id=session))

    def plan(self, registry, steps=STEPS, session="sess1"):
        return registry.tools["plan"].run({"steps": steps}, self.ctx(cwd=self.work, session_id=session))

    def panel(self, registry, session="sess1"):
        return text(registry.panels["worklog"].render(SimpleNamespace(session_id=session)))

    def command(self, registry, name, ui=None, session="sess1"):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            registry.commands[name].run("", self.ctx(cwd=self.work, session_id=session, **({"ui": ui} if ui else {})))
        return out.getvalue()

    @staticmethod
    def choose(ticked, shown=None):
        def choose_many(title, options):
            if shown is not None:
                shown.append((title, options))
            return ticked

        return SimpleNamespace(choose_many=choose_many)

    # --- registration and settings ------------------------------------------------

    def test_defaults_register_one_titled_collapsible_panel_both_tools_and_both_commands(self):
        registry = self.loaded()
        panel = registry.panels["worklog"]
        self.assertEqual((panel.area, panel.title, panel.collapsible, panel.order), ("sidebar", "WORKLOG", True, 0))
        self.assertEqual(len(registry.panels), 1)
        self.assertTrue(registry.tools["plan"].read_only)
        self.assertIs(registry.tools["plan"].confirm, False)
        self.assertFalse(registry.tools["note"].read_only)
        self.assertIs(registry.tools["note"].confirm, False)  # it only writes the extension's own folder, outside the project
        self.assertEqual(registry.commands["worklog"].run, registry.commands["ends"].run)

    def test_title_area_order_settings_apply(self):
        panel = self.loaded(title="TODO", area="left", order=3).panels["worklog"]
        self.assertEqual((panel.title, panel.area, panel.order), ("TODO", "left", 3))
        self.assertIsNone(self.loaded(title="").panels["worklog"].title)

    def test_enabled_false_registers_nothing(self):
        registry = self.loaded(enabled=False)
        self.assertEqual((registry.panels, registry.tools.get("plan"), registry.tools.get("note")), ({}, None, None))
        self.assertEqual((registry.commands.get("worklog"), registry.commands.get("ends")), (None, None))

    def test_register_creates_and_writes_nothing_and_the_folder_appears_on_first_use(self):
        registry = self.loaded()
        self.assertFalse(config.project_data_dir(str(self.tmp)).exists())
        self.assertIsNone(self.panel(registry))  # reading creates the folder (data_dir) but no state file
        self.assertFalse((self.folder() / "state.json").exists())
        self.note(registry, kind="noticed", text="x")
        self.assertTrue((self.folder() / "state.json").is_file())

    def test_bad_glyphs_and_styles_are_warnings_that_keep_the_defaults(self):
        app = self.make_app(
            ITEM,
            [],
            settings={"glyphs": {"noticed": "\n", "bogus": "x", "followup": "F"}, "styles": {"bar": "not a style!", "nope": "bold"}},
        )
        joined = "\n".join(app.extension_problems)
        self.assertEqual(len(app.extension_problems), 4, joined)
        self.assertIn("glyphs.noticed must be a short printable string; the default '!' is used", joined)
        self.assertIn("glyphs has unknown key 'bogus'", joined)
        self.assertIn("styles.bar must be space-separated style names; the default 'success' is used", joined)
        self.assertIn("styles has unknown key 'nope'", joined)
        self.note(app.registry, session="s", kind="noticed", text="x")
        self.note(app.registry, session="s", kind="followup", text="y")
        self.assertEqual(self.panel(app.registry, "s")[1:], ["F y", "! x"])

    def test_prompt_texts_are_added_to_the_system_prompt_unless_switched_off(self):
        app = self.make_app(ITEM, [text_reply("ok")])
        self.run_turn(app, "hi")
        self.assertIn("plan tool", app.provider.requests[0].system)
        self.assertIn("Whenever you tell the user", app.provider.requests[0].system)
        app = self.make_app(ITEM, [text_reply("ok")], settings={"prompt_hint": False, "prompt_note": ""})
        self.run_turn(app, "hi")
        self.assertNotIn("plan tool", app.provider.requests[0].system)
        self.assertNotIn("Whenever you tell the user", app.provider.requests[0].system)

    def test_tool_descriptions_and_dialog_title_are_settings(self):
        registry = self.loaded(plan_description="my plan", tool_description="my note", dialog_title="Backlog")
        self.assertEqual((registry.tools["plan"].description, registry.tools["note"].description), ("my plan", "my note"))
        self.note(registry, kind="noticed", text="thing")
        shown = []
        self.command(registry, "worklog", self.choose([], shown))
        self.assertEqual(shown[0][0], "Backlog")

    # --- the plan tool ------------------------------------------------------------

    def test_plan_reports_progress_and_rejects_bad_plans(self):
        registry = self.loaded(max_steps=2)
        self.assertEqual(self.plan(registry), "Plan updated: 1/2 done")
        for bad in (
            {},
            {"steps": []},
            {"steps": STEPS + [{"text": "c", "status": "done"}]},
            {"steps": ["a"]},
            {"steps": [{"text": " ", "status": "done"}]},
            {"steps": [{"text": "a", "status": "later"}]},
        ):
            with self.subTest(bad), self.assertRaises(ValueError):
                registry.tools["plan"].run(bad, self.ctx(session_id="sess1"))
        self.assertEqual(self.state()["plan"]["steps"], STEPS)  # a refused call keeps the stored plan

    def test_plan_is_stored_per_project_and_shown_in_the_session_that_made_it(self):
        registry = self.loaded()
        self.plan(registry)
        self.assertEqual(self.panel(registry)[0], "Plan 1/2")
        self.assertIsNone(self.panel(registry, session="other"))
        self.assertEqual(self.panel(self.loaded()), self.panel(registry))  # a fresh load reads the stored plan

    def test_the_last_plan_replaces_the_previous_one_and_keeps_the_loose_ends(self):
        registry = self.loaded()
        self.note(registry, kind="noticed", text="keep me")
        self.plan(registry)
        self.plan(registry, steps=[{"text": "a", "status": "done"}, {"text": "b", "status": "done"}])
        self.assertEqual(self.panel(registry)[0], "Plan 2/2")
        self.assertEqual(len(self.state()["items"]), 1)

    def test_progress_bar_and_step_marks(self):
        steps = [{"text": str(i), "status": "done" if i < 2 else "pending"} for i in range(4)]
        registry = self.loaded(bar_width=8)
        self.plan(registry, steps=steps)
        self.assertEqual(self.panel(registry)[1], "████" + "░" * 4)
        registry = self.loaded(bar_width=0, glyphs={"done": "X"})
        self.assertEqual(self.panel(registry)[:2], ["Plan 2/4", "X 0"])
        self.assertTrue(self.panel(registry)[3].endswith(" 2"))

    def test_long_steps_are_cut_to_step_width(self):
        registry = self.loaded(step_width=10, bar_width=0)
        self.plan(registry, steps=[{"text": "w" * 80, "status": "pending"}])
        row = self.panel(registry)[1]
        self.assertTrue(row.endswith("…"))
        self.assertLessEqual(len(row.split(" ", 1)[1]), 10)

    def test_a_real_turn_draws_the_plan_the_model_sent(self):
        app = self.make_app(ITEM, [tool_reply("plan", {"steps": STEPS}), text_reply("done")])
        self.run_turn(app, "go")
        self.assertEqual(text(app.registry.panels["worklog"].render(app.context))[0], "Plan 1/2")

    def test_a_damaged_plan_in_the_file_hides_the_section(self):
        registry = self.loaded()
        self.plan(registry)
        state = self.state()
        state["plan"]["steps"] = [{"text": "a", "status": "bogus"}]
        (self.folder() / "state.json").write_text(json.dumps(state))
        self.assertIsNone(self.panel(registry))

    # --- the note tool and the panel ------------------------------------------------

    def test_note_stores_the_item_and_the_panel_lists_the_newest_first_with_the_open_count(self):
        registry = self.loaded()
        self.assertIsNone(self.panel(registry))
        self.assertEqual(self.note(registry, kind="unverified", text="  did not run the e2e suite ", path="a.py"), "Noted #1")
        self.assertEqual(self.note(registry, kind="followup", text="migrate the config"), "Noted #2")
        item = self.state()["items"][0]
        self.assertEqual((item["text"], item["path"], item["session"], item["done"]), ("did not run the e2e suite", "a.py", "sess1", False))
        self.assertEqual(self.panel(registry), ["Loose ends (2)", "→ migrate the config", "? did not run the e2e suite"])
        self.assertEqual(self.panel(registry, session="other"), self.panel(registry))  # loose ends outlive the session

    def test_panel_shows_the_plan_then_the_loose_ends_separated_by_a_blank_line(self):
        registry = self.loaded(bar_width=0)
        self.plan(registry)
        self.note(registry, kind="noticed", text="x")
        lines = self.panel(registry)
        self.assertEqual([lines[0], lines[1], lines[3], lines[4], lines[5]], ["Plan 1/2", lines[1], "", "Loose ends (1)", "! x"])
        self.assertEqual(lines[1], "✔ a")
        self.assertTrue(lines[2].endswith(" b"))

    def test_invalid_note_input_names_what_to_fix(self):
        registry = self.loaded(max_text=10)
        with self.assertRaisesRegex(ValueError, "^kind must be one of: unverified, noticed, followup$"):
            self.note(registry, kind="bug", text="x")
        with self.assertRaisesRegex(ValueError, "^text must be a non-empty string$"):
            self.note(registry, kind="noticed", text="   ")
        with self.assertRaisesRegex(ValueError, "^text is 14 characters; keep it under 10 and call note again$"):
            self.note(registry, kind="noticed", text="x" * 14)
        with self.assertRaisesRegex(ValueError, "^path must be a string$"):
            self.note(registry, kind="noticed", text="x", path=3)

    def test_text_written_by_the_model_cannot_break_the_panel_the_dialog_or_the_plan_lines(self):
        registry = self.loaded()
        self.note(registry, kind="noticed", text="line one\nINJECTED\x1b]0;t\x07 end", path="a\nb.py")
        self.plan(registry, steps=[{"text": "step\nTWO\x1b[31m", "status": "pending"}])
        lines = self.panel(registry)
        self.assertTrue(all("\n" not in row and "\x1b" not in row and "\x07" not in row for row in lines), lines)
        shown = []
        self.command(registry, "worklog", self.choose([], shown))
        (option,) = shown[0][1]
        self.assertEqual(option[1], "[noticed] line one INJECTED ]0;t end (a b.py)")

    def test_loose_end_settings_rows_width_glyphs_and_heading(self):
        registry = self.loaded(rows=1, text_width=12, glyphs={"noticed": "!!"}, ends_title="ENDS")
        self.note(registry, kind="noticed", text="old one")
        self.note(registry, kind="noticed", text="a long newest note")
        self.assertEqual(self.panel(registry), ["ENDS (2)", "!! a long n…"])

    def test_defaults_clip_a_loose_end_to_32_columns(self):
        registry = self.loaded()
        self.note(registry, kind="noticed", text="x" * 100)
        self.assertEqual(self.panel(registry)[1], "! " + "x" * 29 + "…")

    def test_the_panel_sees_changes_made_to_the_file_after_it_was_read(self):
        registry = self.loaded()
        self.note(registry, kind="noticed", text="one")
        self.assertEqual(len(self.panel(registry)), 2)
        other = self.loaded()  # another process (or reload) writing the same project file
        self.note(other, kind="noticed", text="two")
        self.assertEqual(self.panel(registry), ["Loose ends (2)", "! two", "! one"])

    def test_an_unreadable_state_file_reads_as_empty_and_is_replaced_by_the_next_write(self):
        registry = self.loaded()
        self.note(registry, kind="noticed", text="one")
        (self.folder() / "state.json").write_text("{not json")
        self.assertIsNone(self.panel(registry))
        self.assertEqual(self.note(registry, kind="noticed", text="two"), "Noted #1")
        self.assertEqual(self.panel(registry), ["Loose ends (1)", "! two"])

    # --- /worklog and /ends -------------------------------------------------------------

    def test_commands_close_the_ticked_items_and_cancel_keeps_them(self):
        registry = self.loaded()
        self.note(registry, kind="noticed", text="one")
        self.note(registry, kind="followup", text="two")
        self.assertEqual(self.command(registry, "ends", self.choose(None)), "Cancelled.\n")
        self.assertEqual(self.panel(registry)[0], "Loose ends (2)")
        self.assertEqual(self.command(registry, "worklog", self.choose(["1"])), "Closed 1 loose end(s).\n")
        self.assertEqual(self.panel(registry), ["Loose ends (1)", "→ two"])

    def test_commands_say_when_there_is_nothing_and_print_the_plan_first(self):
        registry = self.loaded()
        self.assertEqual(self.command(registry, "ends"), "No loose ends.\n")
        self.plan(registry)
        self.assertEqual(self.command(registry, "worklog").splitlines()[:3], ["Plan (1/2 done)", "  ✔ a", "  ○ b"])
        self.assertEqual(self.command(registry, "worklog", session="other"), "No loose ends.\n")

    def test_closing_keeps_a_loose_end_noted_while_the_dialog_was_open(self):
        registry = self.loaded()
        self.note(registry, kind="noticed", text="one")

        def choose_many(title, options):
            self.note(registry, kind="followup", text="two")
            return ["1"]

        self.command(registry, "worklog", SimpleNamespace(choose_many=choose_many))
        self.assertEqual(self.panel(registry), ["Loose ends (1)", "→ two"])

    # --- the state file -------------------------------------------------------------------

    def test_state_is_written_through_a_temp_file_in_the_same_folder_and_replaced_atomically(self):
        registry = self.loaded()
        with mock.patch.object(os, "replace", wraps=os.replace) as replace:
            self.note(registry, kind="noticed", text="one")
            self.plan(registry)
        self.assertEqual(replace.call_count, 2)
        for source, target in (c.args for c in replace.call_args_list):
            self.assertEqual(os.path.dirname(source), str(self.folder()))
            self.assertNotEqual(source, target)
            self.assertEqual(str(target), str(self.folder() / "state.json"))
        self.assertEqual([p.name for p in self.folder().iterdir()], ["state.json"])

    def test_a_failed_write_leaves_the_old_state_intact_and_no_temp_file(self):
        registry = self.loaded()
        self.note(registry, kind="noticed", text="one")
        before = (self.folder() / "state.json").read_text()
        with mock.patch.object(os, "replace", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                self.note(registry, kind="noticed", text="two")
            with self.assertRaises(OSError):
                self.plan(registry)
        self.assertEqual((self.folder() / "state.json").read_text(), before)
        self.assertEqual([p.name for p in self.folder().iterdir()], ["state.json"])
        self.assertEqual(self.note(registry, kind="noticed", text="two"), "Noted #2")


if __name__ == "__main__":
    unittest.main()
