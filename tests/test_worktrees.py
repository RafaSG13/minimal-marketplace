"""tools/worktrees: the worktree_task tool and /worktrees inside a real App and a real git repository."""

from __future__ import annotations

import subprocess
import unittest
from types import SimpleNamespace

from support import FakeUI, ItemTest, have, text_reply, tool_reply

ITEM = "tools/worktrees.py"


def git(repo, *args):
    return subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True, check=True).stdout


@unittest.skipUnless(have("git"), "git is not installed")
class WorktreesTest(ItemTest):
    def setUp(self):
        super().setUp()
        self.repo = self.git_repo({"a.txt": "one\n"})

    def command_ctx(self, app, ui=None):
        """What /worktrees needs: the real ``run_process`` and a ui that answers."""
        return SimpleNamespace(cwd=str(self.repo), run_process=app.context.run_process, ui=ui or FakeUI())

    def run_task(self, name="try-it", **input):
        """Run worktree_task from the main agent; the sub-agent writes new.txt. Returns ``(app, tool result text)``."""
        app = self.make_app(
            ITEM,
            [
                tool_reply("worktree_task", {"task": "add new.txt\nmore detail", "name": name, **input}),
                tool_reply("write", {"path": "new.txt", "content": "hello\n"}, id="w1"),
                text_reply("wrote it"),
                text_reply("done"),
            ],
            cwd=self.repo,
        )
        self.run_turn(app, "go")
        results = [
            block
            for message in app.messages
            if isinstance(message.get("content"), list)
            for block in message["content"]
            if block.get("type") == "tool_result" and block["tool_use_id"] == "t1"
        ]
        return app, results[0]

    def test_the_task_runs_in_its_own_worktree_and_is_committed_on_its_branch(self):
        app, result = self.run_task()
        self.assertFalse(result.get("is_error"), result)
        text = result["content"] if isinstance(result["content"], str) else result["content"][0]["text"]
        self.assertIn("status: done", text)
        self.assertIn("branch: minimal/try-it", text)
        self.assertIn("new.txt", text)
        self.assertIn("wrote it", text)
        self.assertIn("Merge: git merge minimal/try-it · Remove: /worktrees remove try-it", text)
        self.assertEqual(git(self.repo, "show", "--name-only", "--format=%s", "minimal/try-it").splitlines(), ["add new.txt", "", "new.txt"])
        self.assertEqual((self.repo / ".minimal" / "worktrees" / "try-it" / "new.txt").read_text(), "hello\n")
        self.assertFalse((self.repo / "new.txt").exists())  # the main checkout is untouched
        self.assertIn("/.minimal/worktrees/", (self.repo / ".git" / "info" / "exclude").read_text().splitlines())
        self.assertEqual(git(self.repo, "status", "--short"), "")

    def test_remove_deletes_the_folder_and_the_branch_after_asking(self):
        app, _ = self.run_task()
        command = app.registry.commands["worktrees"]
        listing = command.run("", self.command_ctx(app))
        self.assertIn("try-it  minimal/try-it", listing)
        ui = FakeUI()
        ui.answers = [False]
        self.assertEqual(command.run("remove try-it", self.command_ctx(app, ui)), "kept")
        self.assertTrue((self.repo / ".minimal" / "worktrees" / "try-it").exists())
        ui.answers = [True]
        self.assertIn("removed worktree try-it", command.run("remove try-it", self.command_ctx(app, ui)))
        self.assertFalse((self.repo / ".minimal" / "worktrees" / "try-it").exists())
        self.assertEqual(git(self.repo, "branch", "--list", "minimal/try-it"), "")
        self.assertIn("no worktree 'try-it'", command.run("remove try-it", self.command_ctx(app, ui)))

    def test_a_name_that_is_taken_is_an_error_and_nothing_runs(self):
        app, _ = self.run_task()
        app.provider.replies = [tool_reply("worktree_task", {"task": "again", "name": "try-it"}), text_reply("ok")]
        self.run_turn(app, "again")
        last = [
            block
            for message in app.messages
            if isinstance(message.get("content"), list)
            for block in message["content"]
            if block.get("type") == "tool_result" and block["tool_use_id"] == "t1"
        ][-1]
        self.assertTrue(last["is_error"])
        self.assertIn("worktree try-it exists; pick another name or remove it with /worktrees remove try-it", str(last["content"]))

    def test_outside_a_git_repository_it_says_so(self):
        app = self.make_app(
            ITEM, [tool_reply("worktree_task", {"task": "t", "name": "x"}), text_reply("ok")], cwd=self.tmp
        )
        self.run_turn(app, "go")
        results = [b for m in app.messages if isinstance(m.get("content"), list) for b in m["content"] if b.get("type") == "tool_result"]
        self.assertTrue(results[0]["is_error"])
        self.assertIn("worktree_task needs a git repository", str(results[0]["content"]))

    def test_a_bad_name_is_refused(self):
        registry, errors = self.load(ITEM)
        self.assertEqual(errors, [])
        tool = registry.tools["worktree_task"]
        self.assertTrue(tool.confirm)
        with self.assertRaisesRegex(ValueError, "name must be lowercase"):
            tool.run({"task": "t", "name": "../x"}, self.ctx(cwd=self.repo))


if __name__ == "__main__":
    unittest.main()
