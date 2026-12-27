"""hooks: shell commands run through ctx.run_process on tool, turn and session events."""

import json
from unittest import mock

from support import ItemTest, text_reply

ITEM = "extensions/hooks.py"


class HooksTest(ItemTest):
    def start(self, *hooks, **settings):
        self.app = self.make_app(ITEM, [text_reply("ok")], settings={"hooks": list(hooks), **settings})
        self.notices = []
        patcher = mock.patch.object(type(self.app.context), "notify", lambda ctx, text, kind="info": self.notices.append((text, kind)))
        patcher.start()
        self.addCleanup(patcher.stop)
        return self.app

    def fire(self, event, **payload):
        payload.setdefault("agent_id", "main")
        payload.setdefault("parent_id", None)
        return self.app.registry.emit(event, {"ctx": self.app.context, **payload})

    def call(self, name="bash", input=None):
        return self.fire("tool_call", name=name, input=input or {"command": "ls"})

    def test_a_tool_call_hook_that_exits_zero_allows_the_call(self):
        self.start({"event": "tool_call", "command": "exit 0"})
        self.assertEqual(self.call(), [])

    def test_a_tool_call_hook_that_fails_blocks_with_the_last_stderr_line(self):
        self.start({"event": "tool_call", "command": "echo first >&2; echo no >&2; exit 2"})
        (result,) = self.call()
        self.assertTrue(result["block"])
        self.assertTrue(result["reason"].startswith("hook "))
        self.assertTrue(result["reason"].endswith(": no"), result["reason"])

    def test_a_failing_hook_without_stderr_names_the_exit_status(self):
        self.start({"event": "tool_call", "command": "exit 7"})
        (result,) = self.call()
        self.assertTrue(result["reason"].endswith(": exit 7"), result["reason"])

    def test_a_tool_call_hook_that_times_out_blocks(self):
        self.start({"event": "tool_call", "command": "sleep 5", "timeout": 0.2})
        (result,) = self.call()
        self.assertTrue(result["block"])
        self.assertTrue(result["reason"].endswith("timed out after 0.2s"), result["reason"])

    def test_the_hook_reads_the_event_as_json_on_stdin_and_its_environment(self):
        out = self.tmp / "stdin.json"
        env = self.tmp / "env.txt"
        self.start({"event": "tool_call", "command": f'cat > {out}; echo "$MINIMAL_EVENT $MINIMAL_TOOL $MINIMAL_SESSION_ID" > {env}'})
        self.call("write", {"path": "a.txt"})
        payload = json.loads(out.read_text())
        self.assertEqual(payload["event"], "tool_call")
        self.assertEqual(payload["tool"], "write")
        self.assertEqual(payload["input"], {"path": "a.txt"})
        self.assertEqual(payload["session_id"], "s")
        self.assertEqual(payload["cwd"], str(self.tmp))
        self.assertEqual(payload["agent_id"], "main")
        self.assertEqual(env.read_text().strip(), "tool_call write s")

    def test_match_limits_a_hook_to_the_tools_whose_whole_name_matches(self):
        self.start({"event": "tool_call", "match": "write|edit", "command": "exit 1"})
        self.assertEqual(self.call("read"), [])
        self.assertEqual(self.call("rewrite"), [])
        self.assertEqual(len(self.call("edit")), 1)

    def test_tool_result_hooks_get_the_output_and_never_block(self):
        out = self.tmp / "result.json"
        self.start({"event": "tool_result", "command": f"cat > {out}; exit 3"})
        self.assertEqual(self.fire("tool_result", name="bash", input={}, output="done", is_error=False), [])
        payload = json.loads(out.read_text())
        self.assertEqual((payload["output"], payload["is_error"], payload["tool"]), ("done", False, "bash"))
        (text, kind), = self.notices
        self.assertEqual(kind, "warning")
        self.assertTrue(text.startswith("hooks: tool_result: hook "), text)
        self.assertTrue(text.endswith("exit 3"), text)

    def test_turn_start_gets_the_text(self):
        out = self.tmp / "turn.json"
        self.start({"event": "turn_start", "command": f"cat > {out}"})
        self.fire("turn_start", text="hello")
        self.assertEqual(json.loads(out.read_text())["text"], "hello")

    def test_a_nested_turn_end_runs_no_hook_and_the_users_turn_end_does(self):
        marker = self.tmp / "ran"
        self.start({"event": "turn_end", "command": f"echo x >> {marker}"})
        self.fire("turn_end", messages=[], nested=True)
        self.assertFalse(marker.exists())
        self.fire("turn_end", messages=[], nested=False)
        self.assertTrue(marker.exists())

    def test_session_start_hooks_run(self):
        marker = self.tmp / "started"
        self.start({"event": "session_start", "command": f"touch {marker}"})
        self.fire("session_start", resumed=False)
        self.assertTrue(marker.exists())

    def test_bad_entries_are_skipped_and_reported_by_index(self):
        app = self.make_app(
            ITEM,
            [],
            settings={
                "hooks": [
                    {"event": "nope", "command": "x"},
                    {"event": "tool_call", "command": "  "},
                    {"event": "tool_call", "command": "x", "match": "("},
                    {"event": "turn_end", "command": "x", "match": "a"},
                    {"event": "tool_call", "command": "x", "timeout": 0},
                    {"event": "turn_end", "command": "true"},
                ]
            },
        )
        problems = [p for p in app.extension_problems if p.startswith("hooks: hooks[")]
        self.assertEqual([p.split(":")[1].strip() for p in problems], [f"hooks[{i}]" for i in range(5)])
        self.assertIn("event must be one of", problems[0])
        self.assertIn("command must be", problems[1])
        self.assertIn("regular expression", problems[2])
        self.assertIn("match applies only to", problems[3])
        self.assertIn("timeout must be", problems[4])
        self.assertEqual(len(app.registry._handlers.get("tool_call", [])), 0)
        self.assertEqual(len(app.registry._handlers.get("turn_end", [])), 1)

    def test_hooks_command_lists_each_hook_with_its_last_outcome(self):
        self.start({"event": "tool_call", "match": "bash", "command": "exit 2"}, {"event": "turn_end", "command": "true"})
        command = self.app.registry.commands["hooks"]
        before = command.run("", self.app.context)
        self.assertIn("[0] tool_call match='bash'  exit 2  (not run)", before)
        self.call()
        self.fire("turn_end", messages=[], nested=False)
        after = command.run("", self.app.context)
        self.assertIn("[0] tool_call match='bash'  exit 2  (exit 2)", after)
        self.assertIn("[1] turn_end  true  (ok)", after)
