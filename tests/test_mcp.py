"""mcp: a fake stdio MCP server written as a Python script."""

import base64
import importlib.util
import json
import os
import sys
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

from support import ROOT, ItemTest, text_reply

ITEM = "extensions/mcp.py"

SERVER = r'''
import json, os, sys, time
marker = sys.argv[1]
with open(marker, "a") as f:
    f.write(str(os.getpid()) + "\n")
PNG = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg=="
PAGE1 = [
    {"name": "echo", "description": "Echo the text back.", "inputSchema": {"type": "object", "properties": {"text": {"type": "string"}}}, "annotations": {"readOnlyHint": True}},
    {"name": "fail", "description": "Always fails.", "inputSchema": {"type": "object"}},
    {"name": "pic", "description": "A picture.", "inputSchema": {"type": "object"}},
]
PAGE2 = [
    {"name": "doc", "description": "An embedded resource.", "inputSchema": {"type": "object"}},
    {"name": "crash", "description": "Exits.", "inputSchema": {"type": "object"}},
    {"name": "slow", "description": "Sleeps.", "inputSchema": {"type": "object"}},
]
def send(m):
    sys.stdout.write(json.dumps(m) + "\n"); sys.stdout.flush()
for line in sys.stdin:
    msg = json.loads(line)
    method, ident = msg.get("method"), msg.get("id")
    if method == "initialize":
        send({"jsonrpc": "2.0", "id": ident, "result": {"protocolVersion": "2025-06-18", "capabilities": {"tools": {}}, "serverInfo": {"name": "fake", "version": "1"}}})
    elif method == "tools/list":
        if not (msg.get("params") or {}).get("cursor"):
            send({"jsonrpc": "2.0", "id": ident, "result": {"tools": PAGE1, "nextCursor": "p2"}})
        else:
            send({"jsonrpc": "2.0", "id": ident, "result": {"tools": PAGE2}})
    elif method == "tools/call":
        name, args = msg["params"]["name"], msg["params"].get("arguments") or {}
        if name == "echo":
            send({"jsonrpc": "2.0", "id": ident, "result": {"content": [{"type": "text", "text": "echo: " + args.get("text", "")}]}})
        elif name == "fail":
            send({"jsonrpc": "2.0", "id": ident, "result": {"isError": True, "content": [{"type": "text", "text": "it broke"}]}})
        elif name == "pic":
            send({"jsonrpc": "2.0", "id": ident, "result": {"content": [{"type": "text", "text": "see"}, {"type": "image", "data": PNG, "mimeType": "image/png"}]}})
        elif name == "doc":
            send({"jsonrpc": "2.0", "id": ident, "result": {"content": [{"type": "resource", "resource": {"uri": "file:///a", "text": "file text"}}]}})
        elif name == "crash":
            sys.stderr.write("boom\n"); sys.stderr.flush()
            os._exit(1)
        elif name == "slow":
            time.sleep(10)
'''


def module():
    spec = importlib.util.spec_from_file_location("mcp_under_test", ROOT / ITEM)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class McpTest(ItemTest):
    def setUp(self):
        super().setUp()
        self.script = self.tmp / "server.py"
        self.script.write_text(SERVER)
        self.marker = self.tmp / "started"
        self.mod = module()
        self.entry = {"command": [sys.executable, str(self.script), str(self.marker)], "env": {}, "cwd": ""}
        self.cache_path = self.tmp / "home" / "data" / "global" / "mcp" / "mcp_cache.json"

    def server_settings(self, **extra):
        return {"servers": {"fake": {"command": self.entry["command"], **extra}}}

    def prime_cache(self, tools=None, entry=None):
        entry = entry or self.entry
        self.cache_path.parent.mkdir(parents=True, exist_ok=True)
        tools = tools if tools is not None else [
            {"name": "echo", "description": "Echo the text back.", "inputSchema": {"type": "object", "properties": {"text": {"type": "string"}}}, "annotations": {"readOnlyHint": True}},
            {"name": "fail", "description": "Always fails.", "inputSchema": {"type": "object"}},
            {"name": "pic", "inputSchema": {"type": "object"}},
            {"name": "doc", "inputSchema": {"type": "object"}},
            {"name": "crash", "inputSchema": {"type": "object"}},
            {"name": "slow", "inputSchema": {"type": "object"}},
        ]
        self.cache_path.write_text(json.dumps({"fake": {"hash": self.mod.config_hash({**entry, "env": entry.get("env", {}), "cwd": entry.get("cwd", "")}), "tools": tools}}))

    def load_mcp(self, server=None, **settings):
        self.prime_cache()
        registry, errors = self.load(ITEM, **{**self.server_settings(**(server or {})), **settings})
        self.assertEqual(errors, [])
        self.addCleanup(registry.dispose)
        return registry

    def call(self, registry, tool, **input):
        return registry.tools[f"mcp__fake__{tool}"].run(input, self.ctx())

    def test_cached_tools_register_without_starting_the_server(self):
        registry = self.load_mcp()
        self.assertEqual(sorted(t for t in registry.tools if t.startswith("mcp__")), [f"mcp__fake__{n}" for n in ("crash", "doc", "echo", "fail", "pic", "slow")])
        self.assertFalse(self.marker.exists())
        self.assertEqual(registry.tools["mcp__fake__echo"].description, "[fake] Echo the text back.")

    def test_a_call_starts_the_server_once_and_round_trips(self):
        registry = self.load_mcp()
        self.assertEqual(self.call(registry, "echo", text="hi"), "echo: hi")
        self.assertEqual(self.call(registry, "echo", text="again"), "echo: again")
        self.assertEqual(len(self.marker.read_text().split()), 1)

    def test_errors_images_and_resources(self):
        registry = self.load_mcp()
        with self.assertRaisesRegex(RuntimeError, "^it broke$"):
            self.call(registry, "fail")
        out = self.call(registry, "pic")
        self.assertEqual(out[0], {"type": "text", "text": "see"})
        self.assertEqual(out[1]["type"], "image")
        self.assertEqual(out[1]["source"]["media_type"], "image/png")
        self.assertEqual(base64.b64decode(out[1]["source"]["data"])[:4], b"\x89PNG")
        self.assertEqual(self.call(registry, "doc"), "file text")

    def test_every_tool_confirms_unless_the_server_is_trusted_for_read_only_hints(self):
        registry = self.load_mcp()
        for name in ("echo", "fail"):
            tool = registry.tools[f"mcp__fake__{name}"]
            self.assertTrue(tool.confirm is True and not tool.read_only, name)
        registry = self.load_mcp(server={"trust_hints": True})
        echo, fail = registry.tools["mcp__fake__echo"], registry.tools["mcp__fake__fail"]
        self.assertTrue(echo.read_only is True and not echo.confirm)
        self.assertTrue(fail.confirm is True and not fail.read_only)

    def test_long_output_is_clipped(self):
        registry = self.load_mcp(max_chars=1000)
        out = self.call(registry, "echo", text="x" * 2000)
        self.assertRegex(out, r"\n\[clipped 1006 chars; ask the server for less")

    def test_tool_names_are_sanitised_and_truncated(self):
        self.assertEqual(self.mod.tool_name("fs", "read file!"), "mcp__fs__read_file_")
        long = self.mod.tool_name("srv", "t" * 80)
        self.assertEqual(len(long), 64)
        self.assertRegex(long, r"^mcp__srv__t+_[0-9a-f]{8}$")
        self.assertNotEqual(long, self.mod.tool_name("srv", "t" * 81))

    def test_the_process_is_gone_after_dispose(self):
        registry = self.load_mcp()
        self.call(registry, "echo", text="x")
        pid = int(self.marker.read_text().split()[0])
        os.kill(pid, 0)  # alive
        registry.dispose()
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                return
            time.sleep(0.1)
        self.fail("the server is still running after dispose")

    def test_a_crashed_server_restarts_once_then_errors_with_its_stderr(self):
        registry = self.load_mcp()
        with self.assertRaisesRegex(RuntimeError, "the server exited"):
            self.call(registry, "crash")
        self.assertEqual(self.call(registry, "echo", text="back"), "echo: back")  # restarted
        with self.assertRaisesRegex(RuntimeError, "the server exited"):
            self.call(registry, "crash")
        with self.assertRaises(RuntimeError) as caught:
            self.call(registry, "echo", text="x")
        self.assertIn("mcp server fake exited again after a restart", str(caught.exception))
        self.assertIn("boom", str(caught.exception))
        self.assertEqual(len(self.marker.read_text().split()), 2)  # started once, restarted once

    def test_a_slow_call_times_out(self):
        registry = self.load_mcp(call_timeout=1)
        start = time.monotonic()
        with self.assertRaisesRegex(RuntimeError, r"^mcp server fake: tools/call timed out after 1s$"):
            self.call(registry, "slow")
        self.assertLess(time.monotonic() - start, 6)

    def test_a_missing_program_says_how_to_fix_it(self):
        entry = {"command": ["definitely-not-installed-xyz"], "env": {}, "cwd": ""}
        self.prime_cache(entry=entry)
        registry, _ = self.load(ITEM, servers={"fake": {"command": entry["command"]}})
        with self.assertRaisesRegex(ValueError, r"^mcp server fake: 'definitely-not-installed-xyz' is not installed or not on PATH; install it or fix extensions\.settings\.mcp\.servers\.fake\.command$"):
            self.call(registry, "echo", text="x")

    def test_a_changed_command_makes_the_cache_stale_and_registers_nothing(self):
        self.prime_cache()
        registry, _ = self.load(ITEM, servers={"fake": {"command": [*self.entry["command"], "--other"]}})
        self.assertEqual([t for t in registry.tools if t.startswith("mcp__")], [])

    def test_discovery_on_session_start_lists_every_page_writes_the_cache_and_notifies(self):
        registry, errors = self.load(ITEM, **self.server_settings())
        self.assertEqual((errors, self.marker.exists()), ([], False))  # loading starts nothing
        notes = []
        ctx = self.ctx(notify=lambda text, kind="info": notes.append((text, kind)))
        registry.emit("session_start", {"ctx": ctx, "resumed": False})
        deadline = time.monotonic() + 15
        while not notes and time.monotonic() < deadline:
            time.sleep(0.1)
        self.assertEqual(notes, [("mcp: fake: 6 tools ready", "info")])
        self.assertIn("mcp__fake__echo", registry.tools)  # registered by the discovery, no /reload
        cached = json.loads(self.cache_path.read_text())["fake"]
        self.assertEqual([t["name"] for t in cached["tools"]], ["echo", "fail", "pic", "doc", "crash", "slow"])
        self.assertEqual(oct(self.cache_path.stat().st_mode & 0o777), "0o600")
        pid = int(self.marker.read_text().split()[0])
        time.sleep(0.5)
        with self.assertRaises(ProcessLookupError):
            os.kill(pid, 0)  # the discovery process does not stay
        registry.dispose()
        registry2, _ = self.load(ITEM, **self.server_settings())
        self.assertIn("mcp__fake__echo", registry2.tools)  # the next load registers the cached tools

    def test_discovered_tools_reach_the_next_request_without_a_reload(self):
        app = self.make_app(ITEM, [text_reply("one"), text_reply("two")], settings=self.server_settings())
        self.addCleanup(app.shutdown)
        app.registry.emit("session_start", {"ctx": app.context, "resumed": False})  # discovers in the background
        self.run_turn(app, "first")
        deadline = time.monotonic() + 15
        while "mcp__fake__echo" not in app.registry.tools and time.monotonic() < deadline:
            time.sleep(0.1)
        self.run_turn(app, "second")
        self.assertIn("mcp__fake__echo", app.provider.requests[1].tools)

    def test_a_server_that_fails_to_start_is_reported_by_the_notice(self):
        registry, _ = self.load(ITEM, servers={"broken": {"command": ["definitely-not-installed-xyz"]}})
        notes = []
        registry.emit("session_start", {"ctx": self.ctx(notify=lambda text, kind="info": notes.append((text, kind))), "resumed": False})
        deadline = time.monotonic() + 10
        while not notes and time.monotonic() < deadline:
            time.sleep(0.1)
        self.assertEqual(notes[0][1], "warning")
        self.assertIn("mcp: broken: mcp server broken: 'definitely-not-installed-xyz' is not installed", notes[0][0])

    def test_mcp_command_lists_and_refreshes(self):
        registry = self.load_mcp()
        ctx = self.ctx()
        listing = registry.commands["mcp"].run("", ctx)
        self.assertRegex(listing, r"^fake +cached +6 tools +")
        self.assertTrue(listing.endswith("A server's tools appear after its first discovery."))
        self.call(registry, "echo", text="x")
        self.assertRegex(registry.commands["mcp"].run("", ctx), r"^fake +running +6 tools")
        self.assertEqual(registry.commands["mcp"].run("refresh nope", ctx), "unknown server 'nope'; configured: fake")
        out = registry.commands["mcp"].run("refresh fake", ctx)
        self.assertEqual(out, "fake: 6 tools found\nNew tools are ready; tools a server dropped stay until /reload.")

    def test_loading_with_no_server_does_not_create_the_data_folder(self):
        registry, errors = self.load(ITEM)
        self.assertEqual(errors, [])
        self.addCleanup(registry.dispose)
        self.assertFalse((self.tmp / "home" / "data").exists())

    def test_bad_server_entries_are_reported_and_skipped(self):
        servers = {
            "Bad Name": {"command": ["x"]},
            "nocmd": {},
            "badenv": {"command": ["x"], "env": {"A": 1}},
            "extra": {"command": ["x"], "colour": "red"},
            "ok": {"command": ["x"]},
        }
        registry, errors = self.load(ITEM, servers=servers)
        self.assertEqual(errors, [])
        problems = "\n".join(registry.problems)
        for needle in ("'Bad Name' is not a server name", "nocmd: command must be a non-empty list", "badenv: env must be an object of text values", "extra: unknown field 'colour'"):
            self.assertIn(needle, problems)
        self.assertEqual(len(registry.problems), 4)
        self.assertIn("ok  ", registry.commands["mcp"].run("", self.ctx()) + "  ")


class RemoteTest(ItemTest):
    """A server reached by url: a real HTTP server on this machine."""

    def setUp(self):
        super().setUp()
        test = self
        self.requests, self.sessions, self.mode = [], 0, "json"

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def reply(self, code, body=b"", kind="application/json", **headers):
                self.send_response(code)
                for key, value in {"Content-Type": kind, "Content-Length": str(len(body)), **headers}.items():
                    self.send_header(key.replace("_", "-"), value)
                self.end_headers()
                self.wfile.write(body)

            def do_DELETE(self):
                test.requests.append(("DELETE", self.headers, None))
                self.reply(200)

            def do_POST(self):
                message = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                test.requests.append((message["method"], self.headers, message))
                if test.mode == "redirect":
                    return self.reply(302, Location="https://elsewhere.example/mcp")
                if self.headers.get("Authorization") != "Bearer s3cret":
                    return self.reply(401)
                if "id" not in message:
                    return self.reply(202)
                if message["method"] == "initialize":
                    test.sessions += 1
                    return self.answer(message, {"protocolVersion": "2025-06-18"}, Mcp_Session_Id=f"s{test.sessions}")
                if self.headers.get("Mcp-Session-Id") != f"s{test.sessions}":
                    return self.reply(404)
                if message["method"] == "tools/list":
                    return self.answer(message, {"tools": [{"name": "echo", "inputSchema": {"type": "object"}}]})
                text = message["params"]["arguments"].get("text", "")
                if text == "slow":
                    time.sleep(3)
                self.answer(message, {"content": [{"type": "text", "text": "echo: " + text}]})

            def answer(self, message, result, **headers):
                body = json.dumps({"jsonrpc": "2.0", "id": message["id"], "result": result})
                if test.mode == "json":
                    return self.reply(200, body.encode(), **headers)
                note = json.dumps({"jsonrpc": "2.0", "method": "notifications/progress", "params": {}})
                self.reply(200, f": hi\n\nevent: message\ndata: {note}\n\ndata: {body}\n\n".encode(), "text/event-stream", **headers)

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.httpd.daemon_threads = True
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.addCleanup(self.httpd.server_close)
        self.addCleanup(self.httpd.shutdown)
        self.url = f"http://127.0.0.1:{self.httpd.server_port}/mcp"
        env = mock.patch.dict(os.environ, {"TRACKER_TOKEN": "s3cret"})
        env.start()
        self.addCleanup(env.stop)

    def connect(self, headers=None, **settings):
        """The registry after the discovery of the server, and what it notified."""
        entry = {"url": self.url, "headers": headers if headers is not None else {"Authorization": "Bearer ${TRACKER_TOKEN}"}}
        registry, errors = self.load(ITEM, servers={"tracker": entry}, **settings)
        self.assertEqual((errors, registry.problems), ([], []))
        self.addCleanup(registry.dispose)
        notes = []
        registry.emit("session_start", {"ctx": self.ctx(notify=lambda text, kind="info": notes.append(text)), "resumed": False})
        deadline = time.monotonic() + 10
        while not notes and time.monotonic() < deadline:
            time.sleep(0.02)
        return registry, notes

    def test_tools_are_listed_and_called_with_json_and_with_event_stream_replies(self):
        for self.mode in ("json", "sse"):
            with self.subTest(mode=self.mode):
                registry, notes = self.connect()
                self.assertEqual(notes, ["mcp: tracker: 1 tools ready"] if self.mode == "json" else [])  # cached by then
                self.assertEqual(registry.tools["mcp__tracker__echo"].run({"text": "hi"}, self.ctx()), "echo: hi")
                self.assertIn(self.url, registry.commands["mcp"].run("", self.ctx()))
                self.assertTrue(registry.tools["mcp__tracker__echo"].confirm)

    def test_the_token_comes_from_the_environment_and_stays_out_of_the_cache(self):
        self.connect()
        self.assertEqual({h["Authorization"] for _, h, _ in self.requests}, {"Bearer s3cret"})
        cache = (self.tmp / "home" / "data" / "global" / "mcp" / "mcp_cache.json").read_text()
        self.assertNotIn("s3cret", cache)
        with mock.patch.dict(os.environ):
            del os.environ["TRACKER_TOKEN"]
            registry, _ = self.load(ITEM, servers={"tracker": {"url": self.url, "headers": {"Authorization": "Bearer ${TRACKER_TOKEN}"}}})
            with self.assertRaisesRegex(ValueError, "environment variable TRACKER_TOKEN is not set; export it"):
                registry.tools["mcp__tracker__echo"].run({}, self.ctx())

    def test_an_expired_session_is_replaced_on_the_next_call(self):
        registry, _ = self.connect()
        echo = registry.tools["mcp__tracker__echo"].run
        echo({"text": "a"}, self.ctx())
        self.sessions += 1  # the server forgot the session
        with self.assertRaisesRegex(RuntimeError, "its session expired; call the tool again"):
            echo({"text": "b"}, self.ctx())
        self.assertEqual(echo({"text": "c"}, self.ctx()), "echo: c")

    def test_refused_tokens_and_redirects_say_how_to_fix_them(self):
        _, notes = self.connect(headers={"Authorization": "Bearer wrong"})
        self.assertRegex(notes[0], r"HTTP 401 Unauthorized; check the token in extensions\.settings\.mcp\.servers\.tracker\.headers")
        self.mode = "redirect"
        _, notes = self.connect(headers={"Authorization": "Bearer s3cret", "X": "1"})
        self.assertIn("it redirects to https://elsewhere.example/mcp: put the final address in url", notes[0])

    def test_a_slow_call_times_out_and_an_interrupt_does_not_wait(self):
        registry, _ = self.connect(call_timeout=1)
        echo = registry.tools["mcp__tracker__echo"].run
        with self.assertRaisesRegex(RuntimeError, r"^mcp server tracker: tools/call timed out after 1s$"):
            echo({"text": "slow"}, self.ctx())
        started = time.monotonic()
        with self.assertRaisesRegex(RuntimeError, "^interrupted$"):
            echo({"text": "slow"}, self.ctx(cancelled=True))
        self.assertLess(time.monotonic() - started, 0.9)

    def test_entries_that_would_leak_or_make_no_sense_are_refused(self):
        servers = {
            "plain": {"url": "http://example.com/mcp"},
            "both": {"url": "https://example.com", "command": ["x"]},
            "scheme": {"url": "file:///etc/passwd"},
            "heads": {"command": ["x"], "headers": {"A": "b"}},
            "ok": {"url": "https://example.com/mcp"},
        }
        registry, errors = self.load(ITEM, servers=servers)
        self.assertEqual(errors, [])
        problems = "\n".join(registry.problems)
        for needle in ("plain: url must use https", "both: give either command or url", "scheme: url must be an http(s) address", "heads: headers must be"):
            self.assertIn(needle, problems)
        self.assertEqual(len(registry.problems), 4)


if __name__ == "__main__":
    unittest.main()
