"""agents: definitions read from temp folders, and their runs inside a real App with a scripted provider."""

import threading
import time
import unittest
from types import SimpleNamespace

from minimal.providers.base import Reply

from support import ItemTest, text_reply, tool_reply

ITEM = "extensions/agents.py"


def call(*tasks):
    return tool_reply("agent", {"tasks": [{"agent": a, "task": t} for a, t in tasks]})


class AgentsTest(ItemTest):
    def setUp(self):
        super().setUp()
        self.dir = self.tmp / "agents"
        self.dir.mkdir()

    def define(self, name, front="description: Does things.", body="Be thorough.", folder=None):
        folder = folder or self.dir
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f"{name}.md").write_text(f"---\n{front}\n---\n{body}\n")

    def app(self, replies, session_id="s", **settings):
        app = self.make_app(ITEM, replies, settings={"global_dir": str(self.dir), **settings}, session_id=session_id)
        self.addCleanup(app.shutdown)
        return app

    def result(self, app):
        """The tool result the main agent got."""
        return next(b for m in app.messages if isinstance(m["content"], list) for b in m["content"] if b["type"] == "tool_result")

    def test_an_agent_runs_with_its_prompt_and_tools_and_only_its_answer_comes_back(self):
        self.define("reviewer", "description: Reviews code.\ntools: read, grep\nmax_turns: 3")
        app = self.app([call(("reviewer", "check a.py")), text_reply("all good"), text_reply("done")])
        self.run_turn(app, "go")
        main, nested, _ = app.provider.requests
        self.assertIn("agent", main.tools)
        self.assertEqual(nested.tools, ["read", "grep"])
        self.assertEqual(nested.messages, [{"role": "user", "content": "check a.py"}])
        self.assertTrue(nested.system.endswith("\n\nBe thorough."))
        self.assertIn("You are the agent reviewer", nested.system)
        self.assertEqual((self.result(app)["content"], self.result(app)["is_error"]), ("all good", False))

    def test_an_agent_without_a_tool_list_gets_every_tool_but_agent(self):
        self.define("worker")
        app = self.app([call(("worker", "t")), text_reply("ok"), text_reply("done")])
        self.run_turn(app, "go")
        main, nested, _ = app.provider.requests
        self.assertEqual(set(main.tools) - set(nested.tools), {"agent"})

    def test_explore_is_built_in_reads_only_and_can_be_replaced_or_turned_off(self):
        app = self.app([call(("explore", "where?")), text_reply("here"), text_reply("done")])
        self.run_turn(app, "go")
        self.assertEqual(set(app.provider.requests[1].tools), {"read", "grep", "glob"})
        self.define("explore", "description: Mine.")
        self.assertIn("- explore: Mine.", self.app([]).registry.tools["agent"].description)
        (self.dir / "explore.md").unlink()
        self.assertIn("(none defined)", self.app([], builtin=False).registry.tools["agent"].description)

    def test_read_only_agents_of_one_call_overlap_and_writers_do_not(self):
        self.define("writer")
        for agent, most in (("explore", 3), ("writer", 1)):
            with self.subTest(agent=agent):
                running, peak, lock = [0], [0], threading.Lock()

                class Provider:
                    name = "fake"

                    def stream(self, **kw):
                        if kw["messages"][0]["content"] == "go":
                            return text_reply("done") if len(kw["messages"]) > 1 else call(*[(agent, f"t{i}") for i in range(3)])
                        with lock:
                            running[0] += 1
                            peak[0] = max(peak[0], running[0])
                        time.sleep(0.15)
                        with lock:
                            running[0] -= 1
                        return text_reply("answer to " + kw["messages"][0]["content"])

                app = self.app([], session_id=agent)
                app.provider = Provider()
                self.run_turn(app, "go")
                self.assertEqual(peak[0], most)
                self.assertEqual(
                    self.result(app)["content"],
                    "\n\n".join(f"## {i + 1}. {agent}\nanswer to t{i}" for i in range(3)),  # in the order of the tasks
                )

    def test_a_failed_task_does_not_lose_the_others(self):
        self.define("lost", "description: Bad provider.\ntools: read\nprovider: nowhere")
        app = self.app([call(("lost", "a"), ("explore", "b")), text_reply("found"), text_reply("done")], max_parallel=1)
        self.run_turn(app, "go")
        result = self.result(app)
        self.assertFalse(result["is_error"])
        self.assertIn("## 1. lost (failed)\nThe agent could not run: unknown provider: nowhere", result["content"])
        self.assertIn("## 2. explore\nfound", result["content"])

    def test_an_agent_that_does_not_finish_is_an_error_with_what_it_said(self):
        self.define("short", "description: d\nmax_turns: 1\ntools: glob")
        thinking = Reply(
            content=[{"type": "text", "text": "halfway"}, {"type": "tool_use", "id": "g", "name": "glob", "input": {"pattern": "*"}}],
            stop_reason="tool_use",
        )
        app = self.app([call(("short", "t")), thinking, text_reply("done")])
        self.run_turn(app, "go")
        self.assertTrue(self.result(app)["is_error"])
        self.assertRegex(self.result(app)["content"], r"ran out of turns: split the task[\s\S]*Its last message:\nhalfway$")

    def test_bad_calls_and_definitions_naming_unknown_tools_run_nothing(self):
        self.define("odd", "description: d\ntools: read, laser")
        app = self.app([])
        tool = app.registry.tools["agent"]
        for tasks, message in (
            ([], "tasks must be a list of 1 to 16"),
            ([{"agent": "nobody", "task": "t"}], r"task 1: no agent 'nobody' \(agents: explore, odd\)"),
            ([{"agent": "explore", "task": " "}], "task 1: task must say everything"),
            ([{"agent": "explore", "task": "t"}, {"agent": "odd", "task": "t"}], r"agent odd: unknown tool\(s\) laser in .*odd\.md"),
        ):
            with self.subTest(tasks=tasks), self.assertRaisesRegex(ValueError, message):
                tool.run({"tasks": tasks}, app.context)
        self.assertEqual(app.provider.requests, [])

    def test_a_project_agent_wins_and_needs_a_trusted_project(self):
        self.define("a", "description: Global.")
        self.define("a", "description: Project.", folder=self.tmp / ".minimal" / "agents")
        registry, errors = self.load(ITEM, global_dir=str(self.dir))
        self.assertEqual(errors, [])
        for trusted, expected in ((True, "- a: Project."), (False, "- a: Global.")):
            registry.emit("turn_start", {"ctx": self.ctx(project_trusted=trusted), "text": "x"})
            self.assertIn(expected, registry.tools["agent"].description)

    def test_a_new_file_is_offered_from_the_next_turn_and_nothing_changes_without_one(self):
        app = self.app([text_reply("one"), text_reply("two"), text_reply("three")])
        self.run_turn(app, "1")
        before = app.registry.tools["agent"]
        self.run_turn(app, "2")
        self.assertIs(app.registry.tools["agent"], before)  # the same tool list: the provider's cache still matches
        self.define("late", "description: New here.")
        self.run_turn(app, "3")
        self.assertIn("- late: New here.", app.provider.requests[2].specs[-1]["description"])

    def test_broken_definitions_are_reported_and_skipped(self):
        self.define("nodesc", "model: x")
        self.define("effort", "description: d\nreasoning_effort: huge")
        self.define("turns", "description: d\nmax_turns: 0")
        self.define("key", "description: d\ntool: read")
        self.define("Bad Name")
        (self.dir / "plain.md").write_text("no frontmatter")
        registry, errors = self.load(ITEM, global_dir=str(self.dir))
        self.assertEqual(errors, [])
        problems = "\n".join(registry.problems)
        for needle in (
            "nodesc.md: description is missing",
            "effort.md: reasoning_effort must be one of",
            "turns.md: max_turns must be a whole number from 1, not '0'",
            "key.md: unknown frontmatter line 'tool: read'",
            "Bad Name.md: the name must be lowercase",
            "plain.md: it must start with a frontmatter block",
        ):
            self.assertIn(needle, problems)
        self.assertEqual(len(registry.problems), 6)

    def test_the_command_lists_and_asks_for_an_agent_by_name(self):
        self.define("reviewer", "description: Reviews code.\ntools: read\nmodel: small")
        registry, _ = self.load(ITEM, global_dir=str(self.dir))
        queued = []
        ctx = self.ctx(queue_user_message=queued.append)
        run = registry.commands["agent"].run
        listing = run("", ctx)
        self.assertIn("reviewer  Reviews code.\n  read · small · ", listing)
        self.assertIn("explore  ", listing)
        self.assertEqual(run("nobody x", ctx), "no agent 'nobody'; /agent lists them")
        self.assertEqual(run("reviewer", ctx), "usage: /agent reviewer <task>")
        self.assertIsNone(run("reviewer look at a.py", ctx))
        self.assertIn("agent 'reviewer' do this, then tell me the result: look at a.py", queued[0])

    def test_calls_with_only_reading_agents_are_read_only(self):
        self.define("writer")
        self.define("reader", "description: d\ntools: read, grep")
        app = self.app([])
        read_only = app.registry.tools["agent"].read_only
        ctx = SimpleNamespace(tools=app.registry.tools)
        for names, expected in ((["explore", "reader"], True), (["explore", "writer"], False)):
            self.assertIs(read_only({"tasks": [{"agent": n, "task": "t"} for n in names]}, ctx), expected)


if __name__ == "__main__":
    unittest.main()
