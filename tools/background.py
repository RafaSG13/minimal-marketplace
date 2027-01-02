"""Background processes: the model starts dev servers, watchers and long builds, reads their output later and stops them.

`bash` waits for its command to end, so a server started there runs into the timeout. ``bg_start`` starts a program
and returns at once, or as soon as its output matches ``until`` ("ready on port 3000"); ``bg`` lists the processes, reads
the end of a log (optionally waiting for a text in it) and stops a process with everything it started. A sidebar panel
shows what runs, and ``/bg`` does the same for you: ``/bg``, ``/bg logs <id>``, ``/bg stop <id>|all``.

``bg_start`` asks first. It runs the program directly, not through a shell, so ``&&``, ``|`` and ``>`` are refused and a
permission rule such as ``bg_start(npm run *)`` cannot cover a second command. The program starts through
``ctx.run_process``: the ``sandbox`` item applies and minimal's saved keys are not in its environment. A backend that
does not let a process outlive its launcher (``docker``) makes ``bg_start`` fail; it never runs outside the sandbox.

Every process is stopped on ``/reload`` and when minimal exits. Its log is a file in the temp folder until then.
Settings (``/ext settings tools/background``): ``max_processes``, ``tail_lines``, ``max_chars``, ``wait_timeout`` and
``panel``.

Install it with ``/ext``.
"""

import os
import re
import shlex
import shutil
import signal
import subprocess
import tempfile
import threading
import time

__version__ = "1.1"
__api__ = "3"
__tags__ = ["workflow"]

DEFAULTS = {"max_processes": 8, "tail_lines": 60, "max_chars": 20000, "wait_timeout": 30, "panel": True}

SCHEMA = {
    "max_processes": {"description": "Most processes running at once.", "min": 1, "max": 100},
    "tail_lines": {"description": "Lines from the end of a log shown when the model asks for no number.", "min": 1, "max": 2000},
    "max_chars": {"description": "Longest log excerpt in characters; its start is cut.", "min": 500, "max": 1_000_000},
    "wait_timeout": {"description": "Seconds `until` waits when the model gives no timeout.", "min": 1, "max": 600},
    "panel": {"description": "Show the processes in a sidebar panel while there are any."},
}

LAUNCHER = 'd=$1; shift; ( "$@"; echo $? >"$d/exit" ) </dev/null >"$d/log" 2>&1 & echo $!'
"""Starts ``"$@"`` detached from the launcher's pipes and prints the process id; its exit code ends up in ``$d/exit``."""

GRACE = 0.7
"""Seconds ``bg_start`` watches a new process without ``until``, so a command that fails at once is reported as failed."""

MAX_WAIT = 600
"""Longest ``timeout`` the model may ask for, in seconds."""

OPERATORS = frozenset(("&&", "||", "|", ";", "&", ">", ">>", "<", "2>", "2>&1", "&>"))
ANSI = re.compile(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\)|[@-Z\\-_])")
READ_BYTES = 2_000_000
"""How much of the end of a log is read at most."""


def parse_command(command):
    """The argv of ``command``; ``ValueError`` when it is empty or needs a shell."""
    if not isinstance(command, str) or not command.strip():
        raise ValueError("bg_start: command must be a program and its arguments, such as 'npm run dev'")
    try:
        argv = shlex.split(command)
    except ValueError as e:
        raise ValueError(f"bg_start: cannot parse the command ({e})") from None
    used = next((word for word in argv if word in OPERATORS or word.endswith(";")), None)
    if used is not None:
        raise ValueError(
            f"bg_start: {used!r} needs a shell and bg_start runs one program; use cwd for a folder, "
            "'env NAME=value program' for variables, and one call per program"
        )
    return argv


def process_info(pid):
    """``(process group, command line)`` of a live process; ``None`` if there is none."""
    out = subprocess.run(["ps", "-ww", "-o", "pgid=,args=", "-p", str(pid)], capture_output=True, text=True, errors="replace")
    group, _, args = out.stdout.strip().partition(" ")
    return (int(group), args) if group.isdigit() else None


class Process:
    """One started program: its id, command, folder of state files and process group."""

    def __init__(self, ident, command, folder, pid):
        self.id, self.command, self.folder, self.pid = ident, command, folder, pid
        self.started = time.monotonic()
        self.ended = None  # when it was first seen ended
        self.stopped = False  # bg stop or a dispose ended it
        self.group = None
        info = process_info(pid)
        # Only signal what is certainly ours: a sandbox may report an id that means another process out here.
        if info is not None and folder in info[1] and info[0] != os.getpgrp():
            self.group = info[0]

    @property
    def log(self):
        return os.path.join(self.folder, "log")

    def exit_code(self):
        """The program's exit code; ``None`` while it runs, or if it was killed before writing one."""
        try:
            with open(os.path.join(self.folder, "exit"), encoding="ascii") as f:
                return int(f.read())  # empty while it is being written: not a number
        except (OSError, ValueError):
            return None

    def running(self):
        if self.ended is not None:
            return False
        if self.group is not None and self.exit_code() is None:
            try:
                os.kill(self.pid, 0)
                return True
            except OSError:
                pass
        self.ended = time.monotonic()
        return False

    def status(self):
        if self.running():
            return "running"
        code = self.exit_code()
        return "stopped" if self.stopped else f"exited {code}" if code is not None else "killed"

    def seconds(self):
        return (self.ended or time.monotonic()) - self.started

    def text(self):
        """The end of the log as plain text: no escape sequences, and only the last state of a redrawn line."""
        try:
            with open(self.log, "rb") as f:
                size = f.seek(0, os.SEEK_END)
                f.seek(max(0, size - READ_BYTES))
                raw = f.read().decode("utf-8", errors="replace")
        except OSError:
            return ""
        lines = ANSI.sub("", raw).replace("\r\n", "\n").split("\n")
        return "\n".join(line.rstrip("\r").rpartition("\r")[2] for line in lines)

    def signal(self, sig):
        """Send ``sig`` to the whole group; ``False`` when nothing of it is left."""
        try:
            os.killpg(self.group, sig)
            return True
        except ProcessLookupError:
            return False
        except PermissionError:  # macOS answers this for a group of zombies
            return False


def stop(processes, grace=2.0):
    """End ``processes`` and everything they started: SIGTERM, then SIGKILL for what is left after ``grace`` seconds."""
    live = stopping = [p for p in processes if p.running()]
    for p in live:
        p.stopped = True
        p.signal(signal.SIGTERM)
    deadline = time.monotonic() + grace
    while live and time.monotonic() < deadline:
        live = [p for p in live if p.signal(0)]
        if live:
            time.sleep(0.05)
    for p in live:
        p.signal(signal.SIGKILL)
    for p in stopping:  # its process id answers until it is reaped: do not ask it
        p.ended = time.monotonic()


def elapsed(seconds):
    seconds = int(seconds)
    if seconds < 60:
        return f"{seconds}s"
    if seconds < 3600:
        return f"{seconds // 60}m{seconds % 60:02}s"
    return f"{seconds // 3600}h{seconds % 3600 // 60:02}m"


# --- vendored clean ---
def clean(text, width=None):
    """``text`` as one printable line (control characters become spaces), cut with ``…`` beyond ``width``."""
    out = " ".join("".join(ch if ch.isprintable() else " " for ch in str(text)).split())
    return out if width is None or len(out) <= width else out[: max(width - 1, 0)].rstrip() + "…"
# --- end vendored clean ---


def register(minimal):
    settings = minimal.declare_settings(DEFAULTS, SCHEMA)
    processes = {}
    lock = threading.Lock()
    counter = {"next": 1}

    def find(ident):
        process = processes.get(str(ident or "").strip())
        if process is None:
            known = ", ".join(processes) or "none"
            raise ValueError(f"bg: no process {ident!r} (processes: {known})")
        return process

    def excerpt(process, lines=None):
        text = process.text().rstrip("\n")
        if not text.strip():
            return "(no output yet)" if process.running() else "(no output)"
        rows = text.split("\n")
        shown = rows[-(lines or settings["tail_lines"]) :]
        out = "\n".join(shown)
        if len(out) > settings["max_chars"]:
            out = f"[start cut; ask for fewer lines]\n{out[-settings['max_chars']:]}"
        elif len(shown) < len(rows):
            out = f"[{len(rows) - len(shown)} earlier lines]\n{out}"
        return out

    def describe(process):
        return f"{process.id}  {process.status()}  {elapsed(process.seconds())}  {process.command}"

    def wait_for(process, pattern, timeout, ctx):
        """Wait until the log matches ``pattern``; returns a line saying how that went."""
        deadline = time.monotonic() + timeout
        while True:
            running = process.running()  # before reading: what a process wrote last is not missed
            if pattern.search(process.text()):
                return f"matched {pattern.pattern!r} after {elapsed(process.seconds())}"
            if not running:
                return f"ended before the output matched {pattern.pattern!r}"
            if time.monotonic() >= deadline:
                return f"no match for {pattern.pattern!r} in {timeout:g}s; it is still running"
            ctx.check_cancelled()
            time.sleep(0.1)

    def waiting(input, tool):
        """``(compiled until or None, timeout)`` of a call."""
        until, timeout = input.get("until"), input.get("timeout", settings["wait_timeout"])
        if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or not 0 < timeout <= MAX_WAIT:
            raise ValueError(f"{tool}: timeout must be a number of seconds from 1 to {MAX_WAIT}")
        if not until:
            return None, timeout
        try:
            return re.compile(until, re.M), timeout
        except (re.error, TypeError) as e:
            raise ValueError(f"{tool}: until is not a valid regular expression: {e}") from None

    def bg_start(input, ctx):
        argv = parse_command(input.get("command"))
        pattern, timeout = waiting(input, "bg_start")
        cwd = os.path.normpath(os.path.join(ctx.cwd, os.path.expanduser(input.get("cwd") or ".")))
        if not os.path.isdir(cwd):
            raise ValueError(f"bg_start: cwd {input['cwd']!r} is not a folder")
        # The program inherits run_process's PATH, but a missing one is only seen in the log: say it here.
        if shutil.which(argv[0] if os.sep not in argv[0] else os.path.join(cwd, argv[0])) is None:
            raise ValueError(f"bg_start: {argv[0]} is not installed or not on PATH")
        with lock:
            running = [p for p in processes.values() if p.running()]
            if len(running) >= settings["max_processes"]:
                raise ValueError(
                    f"bg_start: {len(running)} processes are running (setting max_processes); stop one with bg first: "
                    + ", ".join(p.id for p in running)
                )
            folder = tempfile.mkdtemp(prefix="minimal-bg-")
            try:
                result = ctx.run_process(["/bin/sh", "-c", LAUNCHER, "minimal-bg", folder, *argv], timeout=20, cwd=cwd)
                pid = result.stdout.strip()
                if result.returncode != 0 or not pid.isdigit():
                    raise RuntimeError(f"bg_start: could not start it: {result.stderr.strip() or f'exit {result.returncode}'}")
                process = Process(str(counter["next"]), clean(input["command"]), folder, int(pid))
                if process.group is None and process.exit_code() is None:
                    time.sleep(0.2)  # it may have ended between the launch and the look at it
                    if process.exit_code() is None:
                        raise RuntimeError(
                            "bg_start: the process did not outlive its launcher; the sandbox backend in use does not "
                            "allow background processes"
                        )
            except BaseException:
                shutil.rmtree(folder, ignore_errors=True)
                raise
            counter["next"] += 1
            processes[process.id] = process
        ctx.invalidate()
        note = ""
        if pattern is not None:
            ctx.progress(f"waiting for {clean(pattern.pattern, 40)!r} in the output of {clean(argv[0], 30)}")
            try:
                note = "\n" + wait_for(process, pattern, timeout, ctx)
            finally:
                ctx.progress(None)
        else:
            deadline = time.monotonic() + GRACE
            while process.running() and time.monotonic() < deadline:
                time.sleep(0.05)
        ctx.invalidate()
        return f"{describe(process)}{note}\n{excerpt(process)}"

    def bg(input, ctx):
        action = input.get("action")
        if action == "list":
            return "\n".join(map(describe, processes.values())) or "no background processes"
        if action not in ("logs", "stop"):
            raise ValueError("bg: action must be list, logs or stop")
        process = find(input.get("id"))
        if action == "stop":
            stop([process])
            ctx.invalidate()
            return f"{describe(process)}\n{excerpt(process, 10)}"
        lines = input.get("lines")
        if lines is not None and (isinstance(lines, bool) or not isinstance(lines, int) or lines < 1):
            raise ValueError("bg: lines must be a positive integer")
        pattern, timeout = waiting(input, "bg")
        note = "\n" + wait_for(process, pattern, timeout, ctx) if pattern is not None else ""
        return f"{describe(process)}{note}\n{excerpt(process, lines)}"

    until = {"type": "string", "description": "Wait until the output matches this regular expression, e.g. 'ready|listening'"}
    timeout = {"type": "number", "description": f"Seconds until waits (default {settings['wait_timeout']}); the process keeps running"}
    minimal.register_tool(
        "bg_start",
        bg_start,
        "Start a long-running program (dev server, watcher, long build) in the background and return its id and first "
        "output; bash would wait for it to end. One program without shell operators. Pass until to return when it is "
        "ready. Read its output and stop it with bg.",
        {
            "type": "object",
            "properties": {
                "command": {"type": "string", "description": "Program and arguments, e.g. 'npm run dev'"},
                "cwd": {"type": "string", "description": "Folder to run it in (default: the working directory)"},
                "until": until,
                "timeout": timeout,
            },
            "required": ["command"],
        },
        confirm=True,
        subject_key="command",
    )
    minimal.register_tool(
        "bg",
        bg,
        "Background processes started with bg_start: list them, read the end of one's output (logs) or stop it.",
        {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["list", "logs", "stop"]},
                "id": {"type": "string", "description": "Process id (logs, stop)"},
                "lines": {"type": "integer", "description": f"Lines from the end of the output (default {settings['tail_lines']})"},
                "until": until,
                "timeout": timeout,
            },
            "required": ["action"],
        },
        confirm=False,
        read_only=lambda input, ctx: input.get("action") in ("list", "logs"),
    )

    def command(args, ctx):
        action, _, ident = args.strip().partition(" ")
        if action == "stop" and ident.strip() == "all":
            stop(list(processes.values()))
            ctx.invalidate()
            action = ""
        try:
            return bg({"action": action or "list", "id": ident}, ctx)
        except ValueError as e:
            return f"{e}\nusage: /bg [logs <id> | stop <id> | stop all]"

    def complete(args, ctx):
        words = args.split(" ")
        if len(words) == 1:
            return [w for w in ("logs", "stop") if w.startswith(words[0])]
        return [f"{words[0]} {i}" for i in (*processes, "all") if len(words) == 2 and i.startswith(words[1])]

    minimal.register_command("bg", command, description="background processes: /bg [logs <id> | stop <id> | stop all]", complete=complete)

    def panel(ctx):
        rows = []
        for process in list(processes.values()):
            status = process.status()
            style = "success" if status == "running" else "muted" if status in ("exited 0", "stopped") else "error"
            rows.append([("● ", style), (f"{process.id} ", "muted"), clean(process.command, 30)])
            rows.append([(f"  {status} · {elapsed(process.seconds())}", "muted")])
        return rows or None

    if settings["panel"]:
        minimal.register_panel("background", panel, interval=2, title="Background")

    @minimal.on_dispose
    def stop_all():
        stop(list(processes.values()))
        for process in processes.values():
            shutil.rmtree(process.folder, ignore_errors=True)
        processes.clear()
