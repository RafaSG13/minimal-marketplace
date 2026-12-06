"""sessions: /sessions replaces the built-in list with a filterable pick, a preview, the fork tree and an export."""

from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import os
import unittest
from datetime import datetime
from types import SimpleNamespace
from unittest import mock

from minimal.core import session as session_mod
from minimal.core.app import App
from minimal.extensions.registry import Registry
from minimal.ui.commands import register_builtin_commands

from support import ROOT, ItemTest

ITEM = "extensions/sessions.py"
CURRENT = "2026-03-05T10-00-00-000Z"
A = "2026-03-01T10-00-00-000Z"
B = "2026-03-02T10-00-00-000Z"
C = "2026-03-03T10-00-00-000Z"
OTHER = "2026-03-04T10-00-00-000Z"
BASE_TIME = 1_772_000_000  # any fixed instant: each session is written an hour after the previous one


def load_module():
    spec = importlib.util.spec_from_file_location("marketplace_sessions_under_test", ROOT / ITEM)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def user(text):
    return {"role": "user", "content": text}


def assistant(text):
    return {"role": "assistant", "content": [{"type": "text", "text": text}]}


def info(id, *, title="", parent="", preview="", n=2, mtime=BASE_TIME, locked=False, cwd="/p"):
    return SimpleNamespace(
        id=id, title=title, parent=parent, preview=preview, n_messages=n, mtime=mtime, created=mtime, locked=locked, cwd=cwd
    )


class SessionsTest(ItemTest):
    def setUp(self):
        super().setUp()
        self.module = load_module()
        self.writes = 0

    # --- fixtures ------------------------------------------------------------------

    def write_session(self, id, *, title="", parent="", cwd=None, messages=None, hours=None):
        """A saved session file for ``cwd`` (default the test project); ``hours`` after BASE_TIME orders the list."""
        header = {"type": "session", "cwd": session_mod.project_dir(str(cwd or self.tmp))}
        header.update({k: v for k, v in (("title", title), ("parent", parent)) if v})
        messages = [user(f"first of {id}"), assistant(f"last of {id}")] if messages is None else messages
        path = session_mod.SESSIONS_DIR / f"{id}.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("\n".join(json.dumps(m) for m in [header, *messages]) + "\n")
        self.writes += 1
        stamp = BASE_TIME + 3600 * (self.writes if hours is None else hours)
        os.utime(path, (stamp, stamp))
        return stamp

    def app(self, settings=None, *, session=CURRENT):
        if settings is not None:
            self.write_settings(**{"sessions": settings})
        core = App(
            registry=Registry(),
            session=session_mod.open_session(session, str(self.tmp)),
            cwd=str(self.tmp),
            auto_approve=True,
            trust_project=True,
            register_commands=register_builtin_commands,
            extra_extensions=[str(ROOT / ITEM)],
        )
        _, errors = core.reload_extensions()
        self.assertEqual(errors, [])
        return core

    def run_sessions(self, core, args="", picks=(None,), ask=True):
        """Run ``/sessions <args>`` with the dialog answering ``picks`` in turn; returns ``(pick mock, overlay mock,
        ask mock, output)`` (stdout and stderr together)."""
        out = io.StringIO()
        with (
            mock.patch.object(core.frontend, "pick", side_effect=list(picks)) as pick,
            mock.patch.object(core.frontend, "overlay") as overlay,
            mock.patch.object(core.frontend, "ask", return_value=ask) as asked,
            contextlib.redirect_stdout(out),
            contextlib.redirect_stderr(out),
        ):
            core.run_command(f"/sessions {args}".rstrip())
        return pick, overlay, asked, out.getvalue()

    def rows(self, pick, call=0):
        return pick.call_args_list[call].args[1]

    def when(self, stamp):
        return self.module.when(stamp, "%Y-%m-%d %H:%M")

    # --- registration and settings -----------------------------------------------

    def test_it_replaces_the_built_in_command_and_registers_nothing_else(self):
        registry, errors = self.load(ITEM)
        self.assertEqual((errors, sorted(registry.commands)), ([], ["sessions"]))
        self.assertEqual((registry.panels, registry.widgets), ({}, {}))
        core = self.app()
        self.assertIn("pick a saved session", core.commands()["sessions"].description)
        self.assertIn("sessions", core.registry.builtin_commands)  # the original is still there to hand over to

    def test_disabled_leaves_the_built_in_list(self):
        core = self.app({"enabled": False})
        self.assertNotIn("sessions", core.registry.commands)
        self.assertIn("list this project's", core.commands()["sessions"].description)

    def test_settings_are_validated_at_load(self):
        for settings, needle in (({"limit": 0}, "limit"), ({"preview_chars": 5}, "preview_chars"), ({"bogus": 1}, "bogus")):
            with self.subTest(settings):
                _, errors = self.load(ITEM, **settings)
                self.assertEqual(len(errors), 1, errors)
                self.assertIn(needle, errors[0])

    def test_registering_writes_nothing(self):
        self.load(ITEM)
        self.assertFalse(session_mod.SESSIONS_DIR.exists() and any(session_mod.SESSIONS_DIR.iterdir()))

    # --- the list --------------------------------------------------------------------

    def test_rows_show_title_date_messages_and_fork_parent_newest_first(self):
        stamp_a = self.write_session(A, title="Auth rework")
        stamp_b = self.write_session(B, parent=A, messages=[user("fix the flaky login test please"), assistant("done")])
        self.write_session(OTHER, cwd=self.tmp / "elsewhere")  # another project: not listed
        pick, _, _, out = self.run_sessions(self.app())
        (title, rows), kwargs = pick.call_args.args, pick.call_args.kwargs
        self.assertEqual(title, "Sessions · this project")
        self.assertEqual(
            rows,
            [
                (B, "fix the flaky login test please", f"{self.when(stamp_b)} · 2 msgs · fork of Auth rework"),
                (A, "Auth rework", f"{self.when(stamp_a)} · 2 msgs · first of {A}"),
                (":tree", "» fork tree", ""),
                (":export", "» export the highlighted session", ""),
            ],
        )
        self.assertIn("Cancelled.", out)
        self.assertTrue(callable(kwargs["preview"]) and callable(kwargs["on_highlight"]))

    def test_the_current_session_is_marked_and_a_locked_one_says_so(self):
        self.write_session(CURRENT, title="Now")
        self.write_session(A, title="Busy")
        with mock.patch("minimal.core.session._held", side_effect=lambda f: f.stem == A):
            pick, *_ = self.run_sessions(self.app())
        by_id = {row[0]: row for row in self.rows(pick)}
        self.assertEqual(by_id[CURRENT][1], "● Now")
        self.assertIn("open elsewhere", by_id[A][2])
        self.assertNotIn("open elsewhere", by_id[CURRENT][2])

    def test_a_long_first_message_is_cut_in_the_label_but_kept_whole_for_the_filter(self):
        text = "refactor the " + "very " * 20 + "long module"
        self.write_session(A, messages=[user(text), assistant("ok")])
        pick, *_ = self.run_sessions(self.app(), picks=[None])
        _, label, detail = self.rows(pick)[0]
        self.assertTrue(label.endswith("…") and len(label) == 50)
        self.assertTrue(detail.endswith(text))

    def test_all_lists_every_project_and_names_its_folder(self):
        self.write_session(A)
        self.write_session(OTHER, cwd=self.tmp / "elsewhere")
        pick, *_ = self.run_sessions(self.app(), "--all")
        self.assertEqual(pick.call_args.args[0], "Sessions · every project")
        by_id = {row[0]: row for row in self.rows(pick)}
        self.assertIn(session_mod.project_dir(str(self.tmp / "elsewhere")), by_id[OTHER][2])
        self.assertIn(session_mod.project_dir(str(self.tmp)), by_id[A][2])

    def test_no_sessions_says_so_without_opening_a_dialog(self):
        pick, _, _, out = self.run_sessions(self.app())
        pick.assert_not_called()
        self.assertIn("No saved sessions for this project; /sessions --all lists every project's.", out)

    def test_limit_and_actions_are_settings(self):
        for id in (A, B, C):
            self.write_session(id)
        pick, *_ = self.run_sessions(self.app({"limit": 2, "actions": False, "title": "Past"}))
        self.assertEqual(pick.call_args.args[0], "Past · this project")
        self.assertEqual([row[0] for row in self.rows(pick)], [C, B])

    def test_control_characters_in_titles_and_messages_never_reach_the_rows(self):
        self.write_session(A, title="evil \x1b[31mtitle\x07", messages=[user("a\x1b]0;x\x07b"), assistant("c")])
        pick, *_ = self.run_sessions(self.app())
        _, label, detail = self.rows(pick)[0]
        for text in (label, detail):
            self.assertTrue(text.isprintable(), repr(text))
        self.assertIn("evil", label)

    # --- choosing --------------------------------------------------------------------

    def test_enter_resumes_the_session_through_resume(self):
        self.write_session(A, messages=[user("hello"), assistant("hi")])
        core = self.app()
        _, _, _, out = self.run_sessions(core, picks=[A])
        self.assertEqual(core.session.id, A)
        self.assertEqual(len(core.messages), 2)
        self.assertIn(f"Resumed session {A} (2 messages", out)

    def test_escape_changes_nothing(self):
        self.write_session(A)
        core = self.app()
        _, _, _, out = self.run_sessions(core, picks=[None])
        self.assertEqual(core.session.id, CURRENT)
        self.assertIn("Cancelled.", out)

    def test_picking_the_current_session_is_left_to_resume(self):
        self.write_session(CURRENT)
        core = self.app()
        _, _, _, out = self.run_sessions(core, picks=[CURRENT])
        self.assertIn(f"Already in session {CURRENT}.", out)

    # --- the preview -----------------------------------------------------------------

    def preview_of(self, core, id, **kwargs):
        pick, *_ = self.run_sessions(core, **kwargs)
        return pick.call_args.kwargs["preview"](id)

    def test_preview_shows_the_first_and_the_last_message(self):
        self.write_session(
            A,
            title="T",
            parent=B,
            messages=[user("start here"), assistant("middle"), user("keep going"), assistant("the final word")],
        )
        text = self.preview_of(self.app(), A)
        lines = text.splitlines()
        self.assertEqual(lines[:2], ["T", A])
        self.assertIn(f"4 messages · fork of {B}", lines[2])
        self.assertEqual(lines[4:], ["First · user", "start here", "", "Last · assistant", "the final word"])

    def test_preview_of_a_single_message_session_has_no_last_section(self):
        self.write_session(A, messages=[user("only one")])
        text = self.preview_of(self.app(), A)
        self.assertIn("First · user\nonly one", text)
        self.assertNotIn("Last", text)

    def test_preview_describes_tool_calls_and_results_and_cuts_long_text(self):
        self.write_session(
            A,
            messages=[
                user("run it " + "x" * 600),
                {"role": "assistant", "content": [{"type": "tool_use", "id": "t", "name": "bash", "input": {"command": "ls"}}]},
                {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t", "content": "file.txt\nmore"}]},
            ],
        )
        text = self.preview_of(self.app({"preview_chars": 60}), A)
        first, last = text.split("\n\n")[1:]
        self.assertTrue(first.splitlines()[1].endswith("…") and len(first.splitlines()[1]) == 60)
        self.assertEqual(last, "Last · user\n[tool result] file.txt more")

    def test_a_session_too_long_to_preview_says_so_and_is_not_read(self):
        self.write_session(A, messages=[user("a"), assistant("b"), user("c")])
        core = self.app({"preview_limit": 2})
        with mock.patch.object(core.context, "read_session") as read:
            text = self.preview_of(core, A)
        read.assert_not_called()
        self.assertIn("(more than 2 messages: no message preview)", text)

    def test_a_session_that_cannot_be_read_shows_why_in_the_pane(self):
        self.write_session(A)
        core = self.app()
        with mock.patch.object(core.context, "read_session", side_effect=ValueError("no session 'x'")):
            text = self.preview_of(core, A)
        self.assertIn("(cannot read the session: no session 'x')", text)

    def test_the_preview_reads_a_session_once_per_dialog(self):
        self.write_session(A)
        core = self.app()
        with mock.patch.object(core.context, "read_session", wraps=core.context.read_session) as read:
            pick, *_ = self.run_sessions(core)
            preview = pick.call_args.kwargs["preview"]
            preview(A), preview(A), preview(A)
        self.assertEqual(read.call_count, 1)

    def test_the_action_rows_explain_themselves_in_the_pane(self):
        self.write_session(A)
        pick, *_ = self.run_sessions(self.app())
        preview = pick.call_args.kwargs["preview"]
        self.assertIn("forked", preview(":tree"))
        self.assertIn("Markdown", preview(":export"))

    # --- the fork tree ---------------------------------------------------------------

    def test_fork_tree_nests_forks_under_their_parent_oldest_first(self):
        infos = [
            info("c", parent="a", mtime=3),
            info("a", title="Root", mtime=1),
            info("b", parent="a", mtime=2),
            info("d", parent="b", mtime=4),
            info("e", mtime=5),
        ]
        lines = self.module.fork_tree(infos, "d", "%Y")
        for line, start in zip(
            lines, ["Root  a", "├─ (no text)  b", "│  └─ ● (no text)  d", "└─ (no text)  c", "(no text)  e"], strict=True
        ):
            self.assertTrue(line.startswith(start), (line, start))

    def test_fork_tree_marks_a_root_whose_parent_is_not_listed(self):
        (line,) = self.module.fork_tree([info("x", parent="gone", title="T")], "", "%Y")
        self.assertTrue(line.endswith("(fork of gone, not listed)"))

    def test_fork_tree_survives_a_parent_loop_and_a_self_parent(self):
        lines = self.module.fork_tree([info("a", parent="b", mtime=1), info("b", parent="a", mtime=2), info("s", parent="s")], "", "%Y")
        self.assertEqual(sorted(line.split("  ")[1] for line in lines), ["a", "b", "s"])

    def test_fork_tree_handles_a_very_long_chain(self):
        chain = [info(f"s{n}", parent=f"s{n - 1}" if n else "", mtime=n) for n in range(3000)]
        self.assertEqual(len(self.module.fork_tree(chain, "", "%Y")), 3000)

    def test_fork_tree_escapes_control_characters(self):
        (line,) = self.module.fork_tree([info("x", title="a\x1b[2Jb")], "", "%Y")
        self.assertTrue(line.isprintable())

    def test_the_tree_row_shows_an_overlay_and_comes_back_to_the_list(self):
        self.write_session(A, title="Root")
        self.write_session(B, parent=A, title="Child")
        pick, overlay, _, out = self.run_sessions(self.app(), picks=[":tree", None])
        self.assertEqual(pick.call_count, 2)
        text, title = overlay.call_args.args[:2]
        self.assertEqual(text.splitlines()[0].split("  ")[:2], ["Root", A])
        self.assertTrue(text.splitlines()[1].startswith("└─ Child"))
        self.assertIn("fork tree", title)

    def test_the_tree_subcommand_shows_it_without_a_list(self):
        self.write_session(A, title="Root")
        pick, overlay, _, _ = self.run_sessions(self.app(), "tree")
        pick.assert_not_called()
        self.assertIn("Root", overlay.call_args.args[0])

    def test_the_tree_subcommand_says_when_there_is_nothing(self):
        _, overlay, _, out = self.run_sessions(self.app(), "tree")
        overlay.assert_not_called()
        self.assertIn("No saved sessions to draw a tree of.", out)

    # --- export ----------------------------------------------------------------------

    def tool_session(self):
        self.write_session(
            A,
            title="Tooling",
            messages=[
                user("list files"),
                {
                    "role": "assistant",
                    "content": [
                        {"type": "text", "text": "Running ls."},
                        {"type": "tool_use", "id": "t", "name": "bash", "input": {"command": "ls"}},
                    ],
                },
                {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t", "content": "a.txt\n```\nb.txt"}]},
            ],
        )

    def test_export_writes_another_session_as_markdown_into_the_project(self):
        self.tool_session()
        _, _, _, out = self.run_sessions(self.app(), f"export {A}")
        text = (self.tmp / f"minimal-session-{A}.md").read_text()
        self.assertIn(f"Exported 3 messages of {A} to {self.tmp / f'minimal-session-{A}.md'}", out)
        self.assertTrue(text.startswith(f"# Tooling\n\n- Session: `{A}`\n"))
        for needle in ("## User\n\nlist files", "## Assistant\n\nRunning ls.", "**Tool call** `bash`", '"command": "ls"', "**Tool result**"):
            self.assertIn(needle, text)
        self.assertIn("````\na.txt\n```\nb.txt\n````", text)  # the fence outgrows the backticks in the output

    def test_export_takes_a_path_with_spaces_and_refuses_to_overwrite_without_force(self):
        self.tool_session()
        core = self.app()
        self.run_sessions(core, f'export {A} "my notes.md"')
        target = self.tmp / "my notes.md"
        self.assertTrue(target.exists())
        target.write_text("precious")
        _, _, _, out = self.run_sessions(core, f'export {A} "my notes.md"')
        self.assertEqual(target.read_text(), "precious")
        self.assertIn(f"{target} already exists; /sessions export {A} 'my notes.md' --force overwrites it", out)
        self.run_sessions(core, f'export {A} "my notes.md" --force')
        self.assertIn("# Tooling", target.read_text())

    def test_export_of_an_unknown_session_names_the_fix(self):
        _, _, _, out = self.run_sessions(self.app(), "export nope")
        self.assertIn("Error in /sessions: no session 'nope'; /sessions --all lists every project's", out)

    def test_export_of_an_empty_session_says_there_is_nothing(self):
        self.write_session(A, messages=[])
        _, _, _, out = self.run_sessions(self.app(), f"export {A}")
        self.assertIn(f"session {A} has no messages; there is nothing to export", out)
        self.assertFalse((self.tmp / f"minimal-session-{A}.md").exists())

    def test_export_to_an_unwritable_path_says_where_and_how_to_fix_it(self):
        self.tool_session()
        _, _, _, out = self.run_sessions(self.app(), f"export {A} missing-folder/x.md")
        self.assertIn("cannot write", out)
        self.assertIn("choose another path", out)

    def test_export_without_an_id_hands_the_live_session_to_the_built_in_export(self):
        core = self.app()
        core.session.messages.extend([user("live question"), assistant("live answer")])
        _, _, _, out = self.run_sessions(core, f"export {CURRENT} mine.md")
        self.assertIn("Exported 2 messages", out)
        self.assertIn("live question", (self.tmp / "mine.md").read_text())

    def test_export_row_asks_then_exports_the_session_highlighted_last(self):
        self.tool_session()
        self.write_session(B)
        core = self.app()
        # the dialog reports B highlighted, then A, then the export row itself; the export must act on A
        out = io.StringIO()
        captured = {}

        def pick(title, rows, *, preview, on_highlight, **kw):
            if "calls" in captured:
                return None
            captured["calls"] = 1
            for value in (B, A, ":export"):
                on_highlight(value)
            return ":export"

        with (
            mock.patch.object(core.frontend, "pick", side_effect=pick),
            mock.patch.object(core.frontend, "ask", return_value=True) as asked,
            contextlib.redirect_stdout(out),
        ):
            core.run_command("/sessions")
            self.assertEqual(captured["calls"], 1)
        self.assertIn(A, asked.call_args.args[0])
        self.assertTrue((self.tmp / f"minimal-session-{A}.md").exists())
        self.assertFalse((self.tmp / f"minimal-session-{B}.md").exists())

    def test_declining_the_confirm_writes_nothing(self):
        self.tool_session()
        core = self.app()

        calls = []

        def pick(title, rows, *, preview, on_highlight, **kw):
            on_highlight(A)
            calls.append(1)
            return ":export" if len(calls) == 1 else None

        out = io.StringIO()
        with (
            mock.patch.object(core.frontend, "pick", side_effect=pick),
            mock.patch.object(core.frontend, "ask", return_value=False),
            contextlib.redirect_stdout(out),
        ):
            core.run_command("/sessions")
        self.assertIn("Export cancelled.", out.getvalue())
        self.assertFalse((self.tmp / f"minimal-session-{A}.md").exists())

    def test_export_row_without_a_highlight_points_at_the_subcommand(self):
        self.write_session(A)
        pick, _, asked, out = self.run_sessions(self.app(), picks=[":export", None])  # the plain terminal never highlights
        asked.assert_not_called()
        self.assertIn("/sessions export <id> [path] writes one.", out)
        self.assertEqual(pick.call_count, 2)

    def test_an_export_that_fails_in_the_dialog_reports_and_returns_to_the_list(self):
        self.tool_session()
        (self.tmp / f"minimal-session-{A}.md").write_text("old")
        core = self.app()
        calls = []

        def pick(title, rows, *, preview, on_highlight, **kw):
            on_highlight(A)
            calls.append(1)
            return ":export" if len(calls) == 1 else None

        out = io.StringIO()
        with (
            mock.patch.object(core.frontend, "pick", side_effect=pick),
            mock.patch.object(core.frontend, "ask", return_value=True),
            contextlib.redirect_stdout(out),
        ):
            core.run_command("/sessions")
        self.assertIn("already exists", out.getvalue())
        self.assertEqual((self.tmp / f"minimal-session-{A}.md").read_text(), "old")
        self.assertEqual(len(calls), 2)

    # --- list, usage, completion -------------------------------------------------------

    def test_list_prints_minimals_own_plain_list(self):
        self.write_session(A)
        pick, _, _, out = self.run_sessions(self.app(), "list")
        pick.assert_not_called()
        self.assertIn(A, out)
        self.assertIn(f"first of {A}", out)

    def test_list_all_keeps_the_all_flag_for_the_built_in(self):
        self.write_session(OTHER, cwd=self.tmp / "elsewhere")
        _, _, _, out = self.run_sessions(self.app(), "list --all")
        self.assertIn(OTHER, out)
        _, _, _, out = self.run_sessions(self.app(), "list")
        self.assertNotIn(OTHER, out)

    def test_bad_arguments_print_the_usage(self):
        core = self.app()
        for args in ("bogus", "--force", "list tree", "export --all", "export a b c", "tree --force", "x --all", '"unterminated'):
            with self.subTest(args):
                pick, _, _, out = self.run_sessions(core, args)
                pick.assert_not_called()
                self.assertIn("Error in /sessions:", out)
                self.assertIn("usage: /sessions [--all] | list [--all] | tree [--all] | export [id] [path] [--force]", out)

    def test_completion_offers_the_subcommands_and_all(self):
        complete = self.app().registry.commands["sessions"].complete
        ctx = SimpleNamespace()
        self.assertEqual(complete("", ctx), ["--all", "list", "tree", "export"])
        self.assertEqual(complete("t", ctx), ["tree"])
        self.assertEqual(complete("tree ", ctx), ["tree --all"])
        self.assertEqual(complete("list --a", ctx), ["list --all"])
        self.assertEqual(complete("export ", ctx), [])

    # --- pure helpers ------------------------------------------------------------------

    def test_when_falls_back_to_iso_minutes_for_a_format_that_cannot_run(self):
        with mock.patch.object(self.module, "datetime") as dt:
            moment = mock.Mock()
            moment.strftime.side_effect = [ValueError("bad"), "2026-03-01 10:00"]
            dt.fromtimestamp.return_value = moment
            self.assertEqual(self.module.when(0, "%"), "2026-03-01 10:00")

    def test_when_uses_the_given_format_in_local_time(self):
        self.assertEqual(self.module.when(BASE_TIME, "%Y"), str(datetime.fromtimestamp(BASE_TIME).year))

    def test_fenced_outgrows_any_run_of_backticks(self):
        self.assertEqual(self.module.fenced("a"), "```\na\n```")
        self.assertEqual(self.module.fenced("``` x ````", "json").splitlines()[0], "`````json")


if __name__ == "__main__":
    unittest.main()
