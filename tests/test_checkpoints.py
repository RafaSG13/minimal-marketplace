"""checkpoints: a snapshot of the working tree at every turn start, /undo and /rewind, in real temporary git repos."""

import contextlib
import hashlib
import io
import os
import shutil
import stat
import subprocess
import time
import traceback
import unittest
from unittest import mock

from support import ROOT, ItemTest, have, text_reply

ITEM = "extensions/checkpoints.py"
FILES = {".gitignore": "build/\n", "a.txt": "one\n", "src/b.py": "print(1)\n", "docs/read me.md": "doc\n"}


@unittest.skipUnless(have("git"), "git is not installed")
class CheckpointsTest(ItemTest):
    def setUp(self):
        super().setUp()
        self.repo = self.git_repo(FILES)
        self.frontend = mock.Mock()
        self.frontend.ask.return_value = True
        self.frontend.pick.return_value = None

    # --- helpers ----------------------------------------------------------------

    def git(self, *args, cwd=None):
        done = subprocess.run(["git", *args], cwd=cwd or self.repo, capture_output=True, text=True, check=True)
        return done.stdout

    def app(self, cwd=None, replies=20, **settings):
        return self.make_app(
            ITEM,
            [text_reply(f"done {i}") for i in range(replies)],
            cwd=cwd or self.repo,
            frontend=self.frontend,
            settings=settings or None,
        )

    def say(self, app, text="go"):
        return self.run_turn(app, text)

    def command(self, app, line):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            app.run_command(line)
        return out.getvalue()

    def write(self, rel, text, base=None):
        path = (base or self.repo) / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        return path

    def read(self, rel):
        return (self.repo / rel).read_text()

    def refs(self, root="refs/minimal/checkpoints"):
        return self.git("for-each-ref", "--format=%(refname)", root).split()

    def index_digest(self):
        return hashlib.sha256((self.repo / ".git" / "index").read_bytes()).hexdigest()

    # --- taking checkpoints -------------------------------------------------------

    def test_a_turn_records_the_working_tree_and_leaves_the_users_index_head_and_branches_alone(self):
        self.write("a.txt", "edited\n")
        self.write("staged.txt", "staged\n")
        self.git("add", "staged.txt")
        self.write("new/untracked.txt", "fresh\n")
        self.write("build/out.o", "ignored\n")
        head, branches = self.git("rev-parse", "HEAD"), self.git("for-each-ref", "refs/heads")
        index = self.index_digest()
        app = self.app()
        self.say(app)
        self.assertEqual(self.refs(), ["refs/minimal/checkpoints/s/1"])
        files = self.git("ls-tree", "-r", "--name-only", "refs/minimal/checkpoints/s/1").splitlines()
        expected = [".gitignore", "a.txt", "docs/read me.md", "new/untracked.txt", "src/b.py", "staged.txt"]
        self.assertEqual(sorted(files), expected)
        self.assertEqual(self.git("show", "refs/minimal/checkpoints/s/1:a.txt"), "edited\n")
        self.assertEqual(self.git("rev-parse", "HEAD"), head)
        self.assertEqual(self.git("for-each-ref", "refs/heads"), branches)
        self.assertEqual(self.index_digest(), index)
        self.assertEqual(self.git("diff", "--cached", "--name-only"), "staged.txt\n")

    def test_a_same_size_edit_in_the_index_second_is_recorded(self):
        self.git("config", "core.trustctime", "false")  # ctime would give the edit away; only mtime and size decide
        then = int(time.time()) - 100
        path = self.repo / "src" / "b.py"
        os.utime(path, (then, then))
        self.git("update-index", "--refresh")  # the entry now records mtime `then`
        os.utime(self.repo / ".git" / "index", (then, then))  # index as old as the entry: git must re-read the file
        path.write_text("print(2)\n")  # same size as print(1)
        os.utime(path, (then, then))
        # git itself sees the edit; --no-optional-locks keeps status from refreshing (rewriting) the index
        self.assertEqual(self.git("--no-optional-locks", "status", "--porcelain"), " M src/b.py\n")
        app = self.app()
        self.say(app)
        self.assertEqual(self.git("show", "refs/minimal/checkpoints/s/1:src/b.py"), "print(2)\n")

    def test_every_turn_adds_a_checkpoint_and_keep_prunes_the_oldest(self):
        app = self.app(keep=2)
        for text in ("a", "b", "c", "d"):
            self.say(app, text)
        self.assertEqual(self.refs(), ["refs/minimal/checkpoints/s/3", "refs/minimal/checkpoints/s/4"])

    def test_a_repository_without_commits_gets_checkpoints_too(self):
        repo = self.tmp / "fresh"
        repo.mkdir()
        self.git("init", "-b", "main", cwd=repo)
        self.write("x.txt", "before\n", repo)
        app = self.app(cwd=repo)
        self.say(app)
        self.write("x.txt", "after\n", repo)
        self.write("y.txt", "made\n", repo)
        self.command(app, "/undo")
        self.assertEqual((repo / "x.txt").read_text(), "before\n")
        self.assertFalse((repo / "y.txt").exists())
        self.assertEqual(app.messages, [])

    def test_a_failing_git_warns_once_and_the_turn_still_runs(self):
        real = shutil.which("git")
        refuse_add = 'for a in "$@"; do [ "$a" = add ] && { echo boom >&2; exit 1; }; done'
        self.fake_bin("git", f'#!/bin/sh\n{refuse_add}\nexec {real} "$@"\n')
        app = self.app()
        self.say(app, "one")
        self.say(app, "two")
        self.assertEqual([m["role"] for m in app.messages], ["user", "assistant"] * 2)
        (toast,) = self.frontend.notify.call_args_list
        self.assertIn("git add failed: boom", toast.args[0])
        self.assertEqual(self.refs(), [])

    def test_register_spawns_nothing_and_disabled_registers_nothing(self):
        real_run, spawned = subprocess.run, []

        def spy(*args, **kwargs):
            # Only the item's own calls count: a git poller thread leaked by an earlier test also runs subprocess.run.
            if any(frame.filename == str(ROOT / ITEM) for frame in traceback.extract_stack()):
                spawned.append(args)
            return real_run(*args, **kwargs)

        with mock.patch("subprocess.run", spy):
            registry, errors = self.load(ITEM)
        self.assertEqual(errors, [])
        self.assertEqual(spawned, [])
        self.assertEqual({"undo", "rewind"} - set(registry.commands), set())
        registry, errors = self.load(ITEM, enabled=False)
        self.assertEqual(errors, [])
        self.assertEqual({"undo", "rewind"} & set(registry.commands), set())

    # --- /undo ----------------------------------------------------------------------

    def test_undo_restores_modified_and_deleted_files_the_mode_and_the_conversation(self):
        script = self.write("run.sh", "#!/bin/sh\n")
        script.chmod(0o755)
        self.git("add", "run.sh")
        self.git("commit", "-m", "script")
        app = self.app()
        self.say(app, "first")
        before = len(app.messages)
        self.say(app, "second")
        self.write("a.txt", "wrong\n")
        (self.repo / "docs" / "read me.md").unlink()
        script.chmod(0o644)
        self.write("src/b.py", "print(2)\n")
        out = self.command(app, "/undo")
        self.assertEqual(self.read("a.txt"), "one\n")
        self.assertEqual(self.read("docs/read me.md"), "doc\n")
        self.assertEqual(self.read("src/b.py"), "print(1)\n")
        self.assertTrue(script.stat().st_mode & stat.S_IXUSR)
        self.assertEqual(len(app.messages), before)
        self.assertEqual(app.messages[0]["content"], "first")
        self.assertIn("second", out)
        self.assertIn("Restored 4 file(s)", out)

    def test_undo_goes_back_one_turn_at_a_time_and_then_reports_no_checkpoint(self):
        app = self.app()
        self.say(app, "one")
        self.write("a.txt", "after one\n")
        self.say(app, "two")
        self.write("a.txt", "after two\n")
        self.command(app, "/undo")
        self.assertEqual((self.read("a.txt"), len(app.messages)), ("after one\n", 2))
        self.command(app, "/undo")
        self.assertEqual((self.read("a.txt"), len(app.messages)), ("one\n", 0))
        self.assertIn("No checkpoint", self.command(app, "/undo"))
        self.assertEqual(self.refs(), [])

    def test_undo_keeps_the_state_it_replaces_in_a_ref(self):
        app = self.app()
        self.say(app)
        self.write("a.txt", "precious\n")
        self.write("made.txt", "mine\n")
        out = self.command(app, "/undo")
        self.assertIn("refs/minimal/undo/s", out)
        self.assertEqual(self.git("show", "refs/minimal/undo/s:a.txt"), "precious\n")
        self.assertEqual(self.git("show", "refs/minimal/undo/s:made.txt"), "mine\n")

    def test_undo_leaves_the_index_and_head_alone(self):
        app = self.app()
        self.say(app)
        self.write("staged.txt", "s\n")
        self.git("add", "staged.txt")
        self.write("a.txt", "changed\n")
        head, index = self.git("rev-parse", "HEAD"), self.index_digest()
        self.command(app, "/undo")
        self.assertEqual((self.git("rev-parse", "HEAD"), self.index_digest()), (head, index))

    def test_files_created_after_the_checkpoint_are_listed_and_deleted_only_after_the_confirm(self):
        app = self.app()
        self.say(app)
        self.write("new/deep/made.txt", "x\n")
        self.write("top.txt", "y\n")
        self.write("build/out.o", "ignored\n")
        self.write("a.txt", "changed\n")
        self.frontend.ask.return_value = False
        out = self.command(app, "/undo")
        (question,) = self.frontend.ask.call_args_list
        self.assertIn("2 files", question.args[0])
        self.assertIn("new/deep/made.txt", out)
        self.assertIn("top.txt", out)
        self.assertNotIn("build/out.o", out)
        self.assertTrue((self.repo / "new/deep/made.txt").exists() and (self.repo / "top.txt").exists())
        self.assertEqual(self.read("a.txt"), "one\n")  # what the checkpoint has is restored without asking
        self.assertEqual(app.messages, [])

    def test_a_confirmed_delete_removes_the_files_and_the_folders_it_empties_but_not_ignored_ones(self):
        app = self.app()
        self.say(app)
        self.write("new/deep/made.txt", "x\n")
        self.write("build/out.o", "ignored\n")
        self.write("src/extra.py", "z\n")
        out = self.command(app, "/undo")
        self.assertFalse((self.repo / "new").exists())
        self.assertFalse((self.repo / "src/extra.py").exists())
        self.assertTrue((self.repo / "src/b.py").exists())
        self.assertEqual(self.read("build/out.o"), "ignored\n")
        self.assertIn("deleted 2", out)

    def test_no_question_is_asked_when_nothing_was_created(self):
        app = self.app()
        self.say(app)
        self.write("a.txt", "changed\n")
        self.command(app, "/undo")
        self.frontend.ask.assert_not_called()

    def test_a_created_symlink_is_removed_not_what_it_points_to(self):
        outside = self.tmp / "outside.txt"
        outside.write_text("keep\n")
        app = self.app()
        self.say(app)
        os.symlink(outside, self.repo / "link")
        self.command(app, "/undo")
        self.assertFalse(os.path.lexists(self.repo / "link"))
        self.assertEqual(outside.read_text(), "keep\n")

    def test_undo_works_from_a_subfolder_and_covers_the_whole_repository(self):
        app = self.app(cwd=self.repo / "src")
        self.say(app)
        self.write("a.txt", "changed\n")
        self.write("docs/new.md", "n\n")
        self.command(app, "/undo")
        self.assertEqual(self.read("a.txt"), "one\n")
        self.assertFalse((self.repo / "docs/new.md").exists())

    def test_undo_works_in_a_linked_worktree(self):
        work = self.tmp / "wt"
        self.git("worktree", "add", str(work), "-b", "other")
        app = self.app(cwd=work)
        self.say(app)
        self.write("a.txt", "changed\n", work)
        self.command(app, "/undo")
        self.assertEqual((work / "a.txt").read_text(), "one\n")

    def test_a_directory_becoming_a_file_and_back_is_restored(self):
        app = self.app()
        self.say(app)
        shutil.rmtree(self.repo / "src")
        self.write("src", "now a file\n")
        self.command(app, "/undo")
        self.assertEqual(self.read("src/b.py"), "print(1)\n")

    def test_a_turn_the_model_never_answered_leaves_nothing_to_undo(self):
        app = self.app(replies=0)
        self.say(app)
        self.assertEqual(app.messages, [])
        self.assertIn("Nothing to undo", self.command(app, "/undo"))

    def test_checkpoints_newer_than_the_conversation_are_ignored(self):
        app = self.app()
        self.say(app, "one")
        self.write("a.txt", "after one\n")
        self.say(app, "two")
        app.context.truncate(0)  # the conversation was cut some other way: checkpoint 2 points past its end
        self.write("a.txt", "later\n")
        self.command(app, "/undo")
        self.assertEqual(self.read("a.txt"), "one\n")
        self.assertEqual(app.messages, [])

    def test_text_printed_to_the_terminal_has_no_control_characters(self):
        app = self.app()
        self.say(app, "fix \x1b[31mred\x1b[0m")
        self.write("odd\x1b[2Jname.txt", "x\n")
        out = self.command(app, "/undo")
        self.assertNotIn("\x1b", out)
        self.assertIn("red", out)
        self.assertIn("odd", out)

    # --- /rewind --------------------------------------------------------------------

    def three_turns(self):
        app = self.app()
        for text in ("alpha", "beta", "gamma"):
            self.write("a.txt", f"before {text}\n")
            self.say(app, text)
        self.write("a.txt", "end\n")
        return app

    def test_rewind_lists_the_checkpoints_newest_first_and_goes_back_to_the_pick(self):
        app = self.three_turns()
        self.frontend.pick.return_value = "2"
        out = self.command(app, "/rewind")
        (call,) = self.frontend.pick.call_args_list
        rows = call.args[1]
        self.assertEqual([row[0] for row in rows], ["3", "2", "1"])
        self.assertIn("gamma", rows[0][1])
        self.assertIn("drops 2 messages", rows[0][2])
        self.assertIn("beta", call.kwargs["preview"]("2"))
        self.assertEqual(self.read("a.txt"), "before beta\n")
        self.assertEqual([m["content"] for m in app.messages if m["role"] == "user"], ["alpha"])
        self.assertEqual(self.refs(), ["refs/minimal/checkpoints/s/1"])
        self.assertIn("beta", out)

    def test_cancelling_the_pick_changes_nothing(self):
        app = self.three_turns()
        out = self.command(app, "/rewind")
        self.assertIn("Cancelled", out)
        self.assertEqual((self.read("a.txt"), len(app.messages), len(self.refs())), ("end\n", 6, 3))

    def test_rewind_with_a_number_goes_straight_to_it_and_rejects_an_unknown_one(self):
        app = self.three_turns()
        self.command(app, "/rewind 1")
        self.frontend.pick.assert_not_called()
        self.assertEqual((self.read("a.txt"), len(app.messages)), ("before alpha\n", 0))
        app = self.three_turns()
        self.assertIn("no checkpoint 9", self.command(app, "/rewind 9"))
        self.assertIn("usage: /rewind", self.command(app, "/rewind two"))
        self.assertIn("usage: /undo", self.command(app, "/undo now"))

    # --- outside a repository ---------------------------------------------------------

    def test_outside_a_repository_both_commands_say_so_and_a_turn_is_silent(self):
        plain = self.tmp / "plain"
        plain.mkdir()
        self.write("f.txt", "x\n", plain)
        app = self.app(cwd=plain)
        self.assertEqual(self.say(app).strip().count("Error"), 0)
        self.frontend.notify.assert_not_called()
        for line in ("/undo", "/rewind"):
            self.assertIn("not inside a git repository", self.command(app, line))
        self.frontend.pick.assert_not_called()
        self.assertEqual(len(app.messages), 2)
        self.assertEqual(sorted(p.name for p in plain.iterdir()), ["f.txt"])

    def test_a_missing_git_is_named_by_the_commands(self):
        app = self.app()
        with mock.patch.dict(os.environ, {"PATH": str(self.tmp / "empty")}):
            out = self.command(app, "/undo")
        self.assertIn("git is not installed", out)
