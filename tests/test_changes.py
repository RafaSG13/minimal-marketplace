"""changes: the files of the session with +/−, the turn's diff from snapshots, files other tools changed (from
``ctx.git()``), ``/diff`` in an overlay, and the settings of the panel."""

from __future__ import annotations

import contextlib
import importlib.util
import io
import unittest
from types import SimpleNamespace

from minimal.api import GitInfo

from support import ROOT, ItemTest, text_reply, tool_reply

ITEM = "widgets/changes.py"


def load_module():
    spec = importlib.util.spec_from_file_location("marketplace_changes_under_test", ROOT / ITEM)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def text(lines):
    """The plain text of each line of a panel or overlay."""
    return [
        "".join(p if isinstance(p, str) else p[0] for p in (row if isinstance(row, list) else [row]))
        for row in (lines or [])
    ]


class ChangesTest(ItemTest):
    def setUp(self):
        super().setUp()
        self.module = load_module()
        self.git_info = None
        self.invalidated = 0
        self.refreshed = 0
        self.overlays = []
        self.messages = []
        self.calls = 0
        self.tools = {
            "bash": SimpleNamespace(read_only=False),
            "grep": SimpleNamespace(read_only=True),
            "gh": SimpleNamespace(read_only=lambda tool_input, ctx: tool_input.get("view", False)),
            "broken": SimpleNamespace(read_only=lambda tool_input, ctx: 1 / 0),
        }
        self.ctx = SimpleNamespace(
            cwd=str(self.tmp),
            messages=self.messages,
            tools=self.tools,
            git=lambda: self.git_info,
            git_refresh=self.refresh,
            invalidate=self.invalidate,
            ui=SimpleNamespace(overlay=lambda content, title="", **kw: self.overlays.append((content, title))),
        )
        self.load_item()

    def load_item(self, **settings):
        self.registry, errors = self.load(ITEM, **settings)
        self.assertEqual(errors, [])
        self.turn = self.registry._handlers["tool_result"][0].__self__  # its worker thread is flushed in call()
        self.addCleanup(self.turn.dispose)
        self.panel = self.registry.panels["changes"]

    def refresh(self):
        self.refreshed += 1

    def invalidate(self):
        self.invalidated += 1

    def fire(self, name, event):
        for handler in self.registry._handlers[name]:
            handler(event)

    def start_turn(self):
        self.fire("turn_start", {"ctx": self.ctx, "text": "go"})

    def end_turn(self, nested=False):
        self.fire("turn_end", {"ctx": self.ctx, "messages": self.messages, "nested": nested})

    def call(self, name, tool_input, change=None, error=False):
        """Fire tool_call, apply ``change()`` to the disk, fire tool_result, and keep the transcript in step."""
        self.calls += 1
        call_id = f"c{self.calls}"
        self.messages.append(
            {"role": "assistant", "content": [{"type": "tool_use", "id": call_id, "name": name, "input": tool_input}]}
        )
        event = {"name": name, "input": tool_input, "ctx": self.ctx}
        self.fire("tool_call", event)
        if change:
            change()
        self.messages.append(
            {
                "role": "user",
                "content": [{"type": "tool_result", "tool_use_id": call_id, "content": "ok", "is_error": error}],
            }
        )
        self.fire("tool_result", {**event, "output": "ok", "is_error": error})
        self.turn.flush()  # the diffing runs on a worker thread

    def file_call(self, name, path, change=None, **extra):
        self.call(name, {"path": path, **extra}, (lambda: change(self.tmp / path)) if change else None)

    def lines(self):
        return self.panel.render(self.ctx)

    def git(self, *files):
        self.git_info = GitInfo("main", bool(files), files=tuple(files))

    # --- the turn's diff -------------------------------------------------------

    def test_edit_lists_the_file_then_shows_the_styled_hunk(self):
        (self.tmp / "a.txt").write_text("one\ntwo\nthree\n")
        self.file_call("edit", "a.txt", lambda p: p.write_text("one\n2\nthree\nfour\n"), old_string="two", new_string="2")
        lines = self.lines()
        rows = text(lines)
        self.assertEqual(rows[0], "1 · +1 −1")
        self.assertTrue(rows[1].startswith("M a.txt"))
        self.assertIn("+1 −1", rows[1])
        self.assertEqual(rows[2:5], ["this turn", "a.txt", "@@ -1,3 +1,4 @@"])
        styles = {x[0]: x[1] for x in lines[5:] if isinstance(x, tuple)}
        self.assertEqual(styles["-two"], "error")
        self.assertEqual(styles["+2"], "success")
        self.assertEqual(styles[" one"], "dim")

    def test_new_file_and_deleted_file(self):
        self.file_call("write", "n.txt", lambda p: p.write_text("x\ny\n"), content="x\ny\n")
        (self.tmp / "d.txt").write_text("gone\n")
        self.file_call("write", "d.txt", lambda p: p.unlink(), content="")
        rows = text(self.lines())
        self.assertIn("n.txt (new)", rows)
        self.assertIn("d.txt (deleted)", rows)
        self.assertIn("+x", rows)
        self.assertIn("-gone", rows)

    def test_unchanged_and_failed_calls_leave_no_diff(self):
        (self.tmp / "a.txt").write_text("same\n")
        self.file_call("edit", "a.txt")
        self.file_call("write", "never.txt")  # blocked call: file still missing
        self.assertNotIn("this turn", text(self.lines()))
        self.assertEqual(self.turn.named(), [])

    def test_binary_oversize_and_unreadable_are_listed_not_diffed(self):
        (self.tmp / "b.bin").write_bytes(b"\x00\x01")
        self.file_call("write", "b.bin", lambda p: p.write_bytes(b"\x00\x02"))
        (self.tmp / "big.txt").write_text("x" * 300_000)
        self.file_call("edit", "big.txt", lambda p: p.write_text("y" * 300_000))
        (self.tmp / "dir").mkdir()
        self.file_call("write", "dir")
        diff = text(self.lines())[text(self.lines()).index("this turn") + 1 :]
        self.assertEqual(
            diff,
            ["b.bin (binary file, not diffed)", "big.txt (file too large, not diffed)", "dir (unreadable, not diffed)"],
        )

    def test_non_utf8_is_tolerated(self):
        (self.tmp / "l.txt").write_bytes(b"caf\xe9\n")
        self.file_call("edit", "l.txt", lambda p: p.write_bytes(b"caf\xe9!\n"))
        change = self.turn.named()[0][1]
        self.assertEqual((change["added"], change["removed"]), (1, 1))

    def test_two_edits_in_a_turn_diff_against_the_first_snapshot(self):
        (self.tmp / "a.txt").write_text("1\n")
        self.file_call("edit", "a.txt", lambda p: p.write_text("2\n"))
        self.file_call("edit", "a.txt", lambda p: p.write_text("3\n"))
        self.assertIn("-1", text(self.lines()))
        self.assertIn("+3", text(self.lines()))
        self.file_call("edit", "a.txt", lambda p: p.write_text("1\n"))
        self.assertNotIn("this turn", text(self.lines()))

    def test_turn_start_drops_the_diff_but_the_files_stay_and_other_tools_are_ignored(self):
        self.file_call("write", "n.txt", lambda p: p.write_text("x\n"), content="x\n")
        self.assertIn("this turn", text(self.lines()))
        self.start_turn()
        rows = text(self.lines())
        self.assertNotIn("this turn", rows)
        self.assertTrue(rows[1].startswith("A n.txt"))
        self.call("bash", {"command": "echo y > n.txt"}, lambda: (self.tmp / "n.txt").write_text("y\n"))
        self.assertEqual(self.turn.named(), [])

    def test_control_characters_are_escaped(self):
        self.file_call("write", "e.txt", lambda p: p.write_text("\x1b[31mred\x07\u2028\n"), content="x\n")
        shown = text(self.lines())
        self.assertTrue(all("\x1b" not in s and "\x07" not in s and "\u2028" not in s for s in shown))
        self.assertIn("+\\x1b[31mred\\x07\\u2028", shown)

    def test_caps_hunks_and_lines(self):
        old = "".join(f"line{i}\n" for i in range(100))
        new = old.replace("line10\n", "A\n").replace("line50\n", "B\n").replace("line90\n", "C\n")
        change = self.module.make_change(("text", old), ("text", new), 2)
        self.assertEqual(len(change["hunks"]), 3)
        last = text(self.module.diff_lines([("m.txt", change)], 1, 50))
        self.assertIn("+C", last)
        self.assertNotIn("+A", last)
        self.assertEqual(last[-1], "… 2 earlier hunks, /diff shows all")
        short = text(self.module.diff_lines([("m.txt", change)], 3, 4))
        self.assertEqual(len(short), 5)
        self.assertTrue(short[-1].startswith("… "))
        self.assertEqual(self.module.diff_lines([("m.txt", change)], 0, 50), [])

    def test_max_hunks_zero_leaves_only_the_file_rows(self):
        self.load_item(max_hunks=0)
        (self.tmp / "a.txt").write_text("one\n")
        self.file_call("edit", "a.txt", lambda p: p.write_text("two\n"), old_string="one", new_string="two")
        rows = text(self.lines())
        self.assertEqual(len(rows), 2)
        self.assertNotIn("this turn", rows)

    def test_the_worker_asks_for_a_redraw_with_the_event_ctx(self):
        (self.tmp / "a.txt").write_text("one\n")
        self.file_call("edit", "a.txt", lambda p: p.write_text("two\n"))
        self.assertEqual(self.invalidated, 1)

    # --- /diff -----------------------------------------------------------------

    def test_diff_command_opens_the_whole_diff_in_an_overlay(self):
        (self.tmp / "a.txt").write_text("one\n")
        self.file_call("edit", "a.txt", lambda p: p.write_text("two\n"))
        self.registry.commands["diff"].run("", self.ctx)
        (content, title), = self.overlays
        self.assertEqual(title, "Diff")
        self.assertEqual(text(content)[:5], ["--- a/a.txt", "+++ b/a.txt", "@@ -1 +1 @@", "-one", "+two"])
        self.assertIn(("-one", "error"), content)

    def test_diff_command_without_changes_prints_a_note(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.registry.commands["diff"].run("", self.ctx)
        self.assertIn("No files were changed", out.getvalue())
        self.assertEqual(self.overlays, [])

    def test_diff_command_waits_for_the_pending_comparisons(self):
        (self.tmp / "a.txt").write_text("one\n")
        self.turn.before.clear()
        event = {"name": "edit", "input": {"path": "a.txt"}, "ctx": self.ctx}
        self.fire("tool_call", event)
        (self.tmp / "a.txt").write_text("two\n")
        self.fire("tool_result", {**event, "output": "ok", "is_error": False})
        self.registry.commands["diff"].run("", self.ctx)  # no flush here: the command does it
        self.assertIn("+two", text(self.overlays[0][0]))

    # --- files other tools changed ---------------------------------------------

    def test_files_changed_by_bash_come_from_git_at_turn_end(self):
        self.git((" M", "old.py"))
        self.start_turn()
        self.call("bash", {"command": "make"})
        self.git((" M", "old.py"), (" M", "src/made.py"), ("??", "new.txt"), (" D", "gone.py"))
        self.end_turn()
        self.assertEqual(self.refreshed, 1)
        rows = text(self.lines())
        self.assertEqual(rows[0], "3 · +0 −0")
        self.assertEqual(sorted(r[:1] for r in rows[1:]), ["A", "D", "M"])
        self.assertTrue(all(r.rstrip().endswith("by a tool") for r in rows[1:]))
        self.assertFalse(any("old.py" in r for r in rows), "dirty before the turn: not this turn's")
        self.assertTrue(any(r.startswith("M src/made.py") for r in rows))
        self.registry.commands["diff"].run("", self.ctx)
        lines = text(self.overlays[0][0])
        self.assertEqual(lines[0], "Changed by other tools (no diff here, see git diff):")
        self.assertEqual(sorted(lines[1:]), ["A new.txt", "D gone.py", "M src/made.py"])

    def test_read_only_and_edit_tools_do_not_start_the_git_comparison(self):
        self.git()
        self.start_turn()
        self.call("grep", {"pattern": "x"})
        self.call("read", {"path": "a.txt"})
        self.call("gh", {"view": True})
        self.git(("??", "x.txt"))
        self.end_turn()
        self.assertEqual(self.refreshed, 0)
        self.assertEqual(text(self.lines()), ["1 · +0 −0", text(self.lines())[1]])  # only the read file
        self.assertNotIn("x.txt", " ".join(text(self.lines())))

    def test_a_tool_that_may_change_files_is_watched_even_when_its_read_only_check_fails(self):
        self.git()
        self.start_turn()
        self.call("broken", {})
        self.call("gh", {"view": False})
        self.git(("??", "x.txt"))
        self.end_turn()
        self.assertEqual(self.refreshed, 1)
        self.assertTrue(any("x.txt" in row for row in text(self.lines())))

    def test_files_edit_and_write_changed_are_not_listed_twice(self):
        self.git()
        self.start_turn()
        self.file_call("write", "w.txt", lambda p: p.write_text("x\n"), content="x\n")
        self.call("bash", {"command": "touch b.txt"})
        self.git(("??", "w.txt"), ("??", "b.txt"))
        self.end_turn()
        rows = text(self.lines())
        self.assertEqual(sum("w.txt" in r for r in rows), 2)  # its row and its diff header
        self.assertTrue(next(r for r in rows if "w.txt" in r).startswith("A w.txt"))
        self.assertTrue(any(r.startswith("A b.txt") for r in rows))

    def test_a_file_that_was_only_read_takes_the_marker_of_the_git_change(self):
        self.git()
        self.start_turn()
        self.file_call("read", "r.txt")
        self.assertTrue(text(self.lines())[1].startswith("R r.txt"))
        self.call("bash", {"command": "sed -i s/a/b/ r.txt"})
        self.git((" M", "r.txt"))
        row = text(self.lines())[1]
        self.assertTrue(row.startswith("M r.txt"))
        self.assertTrue(row.endswith("by a tool"))

    def test_the_baseline_is_taken_at_the_first_call_when_git_was_not_ready_at_turn_start(self):
        self.git_info = None
        self.start_turn()
        self.git((" M", "before.py"))  # the first poll ended while the model was thinking
        self.call("bash", {"command": "make"})
        self.git((" M", "before.py"), (" M", "after.py"))
        self.end_turn()
        rows = text(self.lines())
        self.assertTrue(any("after.py" in r for r in rows))
        self.assertFalse(any("before.py" in r for r in rows))

    def test_without_a_baseline_nothing_is_attributed(self):
        self.git_info = None
        self.start_turn()
        self.call("bash", {"command": "make"})
        self.git((" M", "a.py"))
        self.end_turn()
        self.assertIsNone(self.lines())

    def test_a_later_poll_still_finds_the_changes(self):
        self.git()
        self.start_turn()
        self.call("bash", {"command": "make"})
        self.end_turn()
        self.assertIsNone(self.lines())  # the poller has not seen them yet
        self.git(("??", "late.txt"))
        self.assertTrue(any("late.txt" in r for r in text(self.lines())))

    def test_changes_of_earlier_turns_stay_listed_and_diff_shows_only_this_turn(self):
        self.git()
        self.start_turn()
        self.call("bash", {"command": "make"})
        self.git(("??", "one.txt"))
        self.assertTrue(any("one.txt" in r for r in text(self.lines())))
        self.start_turn()
        self.call("bash", {"command": "make"})
        self.git(("??", "one.txt"), ("??", "two.txt"))
        rows = text(self.lines())
        self.assertTrue(any("one.txt" in r for r in rows) and any("two.txt" in r for r in rows))
        self.registry.commands["diff"].run("", self.ctx)
        self.assertEqual(text(self.overlays[0][0])[1:], ["A two.txt"])

    def test_session_switch_forgets_everything(self):
        self.git()
        self.start_turn()
        self.call("bash", {"command": "make"})
        self.git(("??", "one.txt"))
        self.assertIsNotNone(self.lines())
        self.fire("session_switch", {"ctx": self.ctx})
        self.messages.clear()
        self.assertIsNone(self.lines())

    def test_git_changes_false_never_asks_git(self):
        self.load_item(git_changes=False)
        self.git()
        self.start_turn()
        self.call("bash", {"command": "make"})
        self.git(("??", "x.txt"))
        self.end_turn()
        self.assertEqual(self.refreshed, 0)
        self.assertIsNone(self.lines())

    def test_a_nested_turn_end_does_not_refresh_git(self):
        self.git()
        self.start_turn()
        self.call("bash", {"command": "make"})
        self.end_turn(nested=True)
        self.assertEqual(self.refreshed, 0)

    def test_git_paths_are_relative_to_the_repository_root(self):
        (self.tmp / ".git").mkdir()
        (self.tmp / "sub").mkdir()
        self.ctx.cwd = str(self.tmp / "sub")
        self.assertEqual(self.module.repo_root(self.ctx.cwd), str(self.tmp))
        self.assertEqual(self.module.repo_root(str(self.tmp)), str(self.tmp))
        self.git()
        self.start_turn()
        self.call("bash", {"command": "make"})
        self.git(("??", "sub/in.txt"), ("??", "top.txt"))
        rows = text(self.lines())
        self.assertTrue(any(r.startswith("A in.txt") for r in rows))
        self.assertTrue(any(r.startswith("A …") and r.rstrip().endswith("by a tool") and "top.txt" in r for r in rows))

    def test_git_markers(self):
        for code, marker in [("??", "A"), ("A ", "A"), (" M", "M"), ("M ", "M"), ("R ", "M"), (" D", "D"), ("D ", "D")]:
            self.assertEqual(self.module.git_marker(code), marker)

    # --- the files rows --------------------------------------------------------

    def test_files_rows_count_reads_edits_and_writes(self):
        self.file_call("read", "a.py")
        self.file_call("write", "b.py", content="x\ny\n")
        self.file_call("edit", "c.py", old_string="a\nb", new_string="a\nb\nc\nd")
        rows = text(self.lines())
        self.assertTrue(rows[0].startswith("3 · +4 −0"))
        self.assertTrue(rows[1].startswith("M c.py"))
        self.assertTrue(rows[2].startswith("A b.py"))
        self.assertTrue(rows[3].startswith("R a.py") and rows[3].endswith("read ×1"))

    def test_multi_edit_calls_add_up_and_a_rewrite_after_a_read_is_a_modification(self):
        self.file_call("read", "a.py")
        self.call("edit", {"path": "a.py", "edits": [{"old_string": "1", "new_string": "2"}, {"old_string": "x\ny", "new_string": "z"}]})
        self.assertTrue(text(self.lines())[0].startswith("1 · +2 −3"))
        self.file_call("read", "b.py")
        self.file_call("write", "b.py", content="x\n")
        self.assertTrue(next(r for r in text(self.lines()) if " b.py" in r).startswith("M "))

    def test_failed_calls_are_not_listed_and_live_results_count_before_the_transcript_has_them(self):
        self.call("write", {"path": "bad.py", "content": "x\n"}, error=True)
        self.assertIsNone(self.lines())
        self.messages.append(
            {"role": "assistant", "content": [{"type": "tool_use", "id": "live", "name": "read", "input": {"path": "l.py"}}]}
        )
        self.assertIsNone(self.lines())  # no result yet
        self.panel.live(self.ctx, {"kind": "tool_result", "call": {"id": "live"}, "result": {"is_error": False}})
        self.assertTrue(text(self.lines())[1].startswith("R l.py"))
        self.panel.live(self.ctx, {"kind": "start"})
        self.assertIsNone(self.lines())

    def test_settings_show_reads_rows_sort_and_widths(self):
        self.file_call("read", "a.py")
        self.file_call("write", "big.py", content="1\n2\n3\n")
        self.file_call("write", "small.py", content="1\n")
        default = text(self.lines())
        self.assertEqual([r[:1] for r in default[1:]], ["A", "A", "R"])
        self.assertTrue(default[1].startswith("A small.py"))  # most recent first
        self.load_item(show_reads=False, sort="size", rows=1)
        rows = text(self.lines())
        self.assertEqual(len(rows), 2)
        self.assertTrue(rows[1].startswith("A big.py"))
        self.load_item(name_width=6, bar_width=0)
        self.messages.clear()
        self.file_call("write", "very_long_name.py", content="1\n")
        row = text(self.lines())[1]
        self.assertTrue(row.startswith("A …me.py "), row)
        self.assertNotIn("█", row)

    def test_glyph_overrides_and_validation(self):
        self.load_item(glyphs={"added": "+", "minus": "-"})
        self.file_call("write", "a.py", content="x\n")
        self.assertTrue(text(self.lines())[1].startswith("+ a.py"))
        self.assertIn("-0", text(self.lines())[1])
        for bad in ({"nope": "x"}, {"added": ""}, {"added": "\x1b"}):
            _, errors = self.load(ITEM, glyphs=bad)
            self.assertEqual(len(errors), 1, bad)
            self.assertIn("widgets/changes", errors[0])

    def test_names_are_one_printable_line(self):
        self.file_call("write", "a\x1b[31mb\n.py", content="x\n")
        row = text(self.lines())[1]
        self.assertNotIn("\x1b", row)
        self.assertNotIn("\n", row)

    # --- registration ----------------------------------------------------------

    def test_defaults_register_one_titled_collapsible_sidebar_panel_and_the_diff_command(self):
        self.assertEqual(
            (self.panel.name, self.panel.area, self.panel.title, self.panel.collapsible, self.panel.order),
            ("changes", "sidebar", "CHANGES", True, 0),
        )
        self.assertEqual(list(self.registry.panels), ["changes"])
        self.assertIn("diff", self.registry.commands)

    def test_title_area_order_settings_apply_and_an_empty_title_drops_the_heading(self):
        self.load_item(title="EDITS", area="left", order=3)
        self.assertEqual((self.panel.title, self.panel.area, self.panel.order), ("EDITS", "left", 3))
        self.load_item(title="")
        self.assertIsNone(self.panel.title)

    def test_enabled_false_registers_nothing(self):
        registry, errors = self.load(ITEM, enabled=False)
        self.assertEqual((errors, registry.panels, "diff" in registry.commands), ([], {}, False))

    def test_empty_tools_are_reported(self):
        for bad in ([], [""], [3]):
            _, errors = self.load(ITEM, tools=bad)
            self.assertEqual(len(errors), 1, bad)

    def test_tools_setting_chooses_the_diffed_tools(self):
        self.load_item(tools=["fs_write"])
        (self.tmp / "a.txt").write_text("one\n")
        self.file_call("fs_write", "a.txt", lambda p: p.write_text("two\n"))
        self.file_call("edit", "a.txt", lambda p: p.write_text("three\n"))
        self.assertEqual([c["added"] for _, c in self.turn.named()], [1])
        self.assertEqual(self.turn.named()[0][0], "a.txt")


class ChangesInAnAppTest(ItemTest):
    def test_a_real_edit_turn_fills_the_panel_and_diff_prints_the_overlay_text(self):
        (self.tmp / "a.txt").write_text("one\ntwo\n")
        app = self.make_app(
            ITEM,
            [tool_reply("edit", {"path": "a.txt", "old_string": "two", "new_string": "2"}), text_reply("done")],
        )
        turn = app.registry._handlers["tool_result"][0].__self__
        self.addCleanup(turn.dispose)  # the worker thread
        self.run_turn(app, "change it")
        turn.flush()  # the diff is computed on the worker thread; run_turn does not join it
        rows = text(app.registry.panels["changes"].render(app.context))
        self.assertTrue(rows[1].startswith("M a.txt"), rows)
        self.assertIn("-two", rows)
        self.assertIn("+2", rows)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            app.run_command("/diff")
        self.assertIn("+++ b/a.txt", out.getvalue())
        self.assertIn("-two", out.getvalue())


if __name__ == "__main__":
    unittest.main()
