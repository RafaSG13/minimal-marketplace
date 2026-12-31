"""tools/background: real short-lived programs started, read, waited for and stopped."""

import os
import platform
import sys
import time
import unittest

from support import ItemTest, have

ITEM = "tools/background.py"

SERVER = "import time,sys\nprint('starting', flush=True)\ntime.sleep(0.3)\nprint('ready on 3000', flush=True)\ntime.sleep(60)\n"


def alive(pid):
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


class BackgroundTest(ItemTest):
    def use(self, **settings):
        self.registry, errors = self.load(ITEM, **settings)
        self.assertEqual(errors, [])
        self.addCleanup(self.registry.dispose)
        (self.tmp / "server.py").write_text(SERVER)
        return self.ctx()

    def start(self, ctx, command=None, **input):
        return self.registry.tools["bg_start"].run({"command": command or f"{sys.executable} server.py", **input}, ctx)

    def bg(self, ctx, action, **input):
        return self.registry.tools["bg"].run({"action": action, **input}, ctx)

    def test_until_returns_when_the_output_matches_and_the_program_keeps_running(self):
        ctx = self.use()
        out = self.start(ctx, until="ready on \\d+")
        self.assertRegex(out, r"^1  running  0s  .*server\.py\nmatched 'ready on \\\\d\+' after 0s\nstarting\nready on 3000$")
        self.assertRegex(self.bg(ctx, "list"), r"^1  running  ")
        self.assertTrue(self.bg(ctx, "logs", id="1", lines=1).endswith("[1 earlier lines]\nready on 3000"))

    def test_stop_ends_the_program_and_what_it_started(self):
        ctx = self.use()
        (self.tmp / "parent.py").write_text(
            "import subprocess,sys,time\np=subprocess.Popen([sys.executable,'-c','import time;time.sleep(60)'])\n"
            "print('child',p.pid,flush=True)\ntime.sleep(60)\n"
        )
        out = self.start(ctx, f"{sys.executable} parent.py", until="child")
        child = int(out.rsplit(" ", 1)[1])
        self.assertTrue(alive(child))
        self.assertRegex(self.bg(ctx, "stop", id="1"), r"^1  stopped  ")
        deadline = time.monotonic() + 5
        while alive(child) and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertFalse(alive(child))

    def test_a_program_that_ignores_sigterm_is_killed(self):
        ctx = self.use()
        (self.tmp / "deaf.py").write_text(
            "import signal,time,os\nsignal.signal(signal.SIGTERM,signal.SIG_IGN)\nprint('pid',os.getpid(),flush=True)\ntime.sleep(60)\n"
        )
        pid = int(self.start(ctx, f"{sys.executable} deaf.py", until="pid").rsplit(" ", 1)[1])
        self.bg(ctx, "stop", id="1")
        time.sleep(0.2)
        self.assertFalse(alive(pid))

    def test_dispose_stops_everything_and_removes_the_logs(self):
        ctx = self.use()
        (self.tmp / "pid.py").write_text("import os,time\nprint('pid',os.getpid(),flush=True)\ntime.sleep(60)\n")
        pid = int(self.start(ctx, f"{sys.executable} pid.py", until="pid").rsplit(" ", 1)[1])
        self.registry.dispose()
        time.sleep(0.2)
        self.assertFalse(alive(pid))

    def test_a_program_that_fails_at_once_is_reported_with_its_exit_code_and_output(self):
        ctx = self.use()
        (self.tmp / "bad.py").write_text("import sys\nsys.exit('port in use')\n")
        out = self.start(ctx, f"{sys.executable} bad.py")
        self.assertRegex(out, r"^1  exited 1  0s  .*\nport in use$")
        out = self.start(ctx, f"{sys.executable} bad.py", until="ready")
        self.assertIn("ended before the output matched 'ready'", out)

    def test_until_gives_up_after_the_timeout_and_leaves_the_program_running(self):
        ctx = self.use()
        out = self.start(ctx, until="never", timeout=1)
        self.assertIn("no match for 'never' in 1s; it is still running", out)
        self.assertRegex(self.bg(ctx, "list"), r"^1  running")

    def test_commands_that_need_a_shell_or_do_not_exist_are_refused(self):
        ctx = self.use()
        for command, message in (
            ("npm run build && rm -rf x", "'&&' needs a shell"),
            ("echo a; echo b", "'a;' needs a shell"),
            ("", "must be a program"),
            ("echo 'open", "cannot parse"),
            ("definitely-not-installed-xyz", "is not installed or not on PATH"),
        ):
            with self.subTest(command=command), self.assertRaisesRegex(ValueError, message):
                self.start(ctx, command or " ")
        self.assertEqual(self.bg(ctx, "list"), "no background processes")
        self.start(ctx, "echo '$HOME' '*' 'a b'")  # no shell: nothing is expanded
        self.assertTrue(self.bg(ctx, "logs", id="1").endswith("\n$HOME * a b"))

    def test_the_limit_counts_only_running_programs(self):
        ctx = self.use(max_processes=1)
        self.start(ctx, "echo done")
        self.start(ctx)
        with self.assertRaisesRegex(ValueError, r"1 processes are running \(setting max_processes\); stop one with bg first: 2"):
            self.start(ctx)

    def test_redrawn_lines_and_escape_sequences_are_left_out_of_the_log(self):
        ctx = self.use()
        (self.tmp / "bar.py").write_text("print('10%\\r50%\\r\\x1b[32m100%\\x1b[0m\\r\\nend')\n")
        self.assertTrue(self.start(ctx, f"{sys.executable} bar.py").endswith("\n100%\nend"))

    def test_flags_starting_asks_and_only_reading_is_read_only(self):
        ctx = self.use()
        start, bg = self.registry.tools["bg_start"], self.registry.tools["bg"]
        self.assertEqual((start.confirm, start.read_only, start.subject_key), (True, False, "command"))
        self.assertEqual([bg.read_only({"action": a}, ctx) for a in ("list", "logs", "stop")], [True, True, False])
        with self.assertRaisesRegex(ValueError, r"^bg: no process '7' \(processes: none\)$"):
            self.bg(ctx, "logs", id="7")

    def test_the_command_and_the_panel(self):
        ctx = self.use()
        run, panel = self.registry.commands["bg"].run, self.registry.panels["background"].render
        self.assertIsNone(panel(ctx))
        self.start(ctx)
        self.assertEqual(panel(ctx)[0][0], ("● ", "success"))
        self.assertRegex(run("", ctx), r"^1  running")
        self.assertIn("usage: /bg", run("nope", ctx))
        self.assertRegex(run("stop all", ctx), r"^1  stopped")

    @unittest.skipUnless(platform.system() == "Darwin" and have("sandbox-exec"), "needs sandbox-exec")
    def test_the_sandbox_item_applies_to_what_it_starts(self):
        work = self.tmp / "work"
        work.mkdir()
        app = self.make_app(ITEM, [], extra=[ITEM_SANDBOX], cwd=work)
        self.addCleanup(app.shutdown)
        # The sandbox allows writing in the temp folder, where this test runs: try the home folder.
        target = os.path.expanduser("~/.minimal-background-test")
        self.addCleanup(lambda: os.path.exists(target) and os.unlink(target))
        out = app.registry.tools["bg_start"].run({"command": f"touch {target}"}, app.context)
        self.assertRegex(out, r"^1  exited 1 ")
        self.assertFalse(os.path.exists(target))


ITEM_SANDBOX = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "extensions", "sandbox.py")


if __name__ == "__main__":
    unittest.main()
