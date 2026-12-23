"""Hooks: run your own shell commands when minimal's events happen. Install it with `/ext`.

Each hook is an entry of the ``hooks`` setting (``/ext settings hooks``, or ``extensions.settings.hooks.hooks`` in
settings.json; a project's hooks apply only after ``/trust``)::

    {"event": "tool_call", "match": "bash|write", "command": "./check.sh", "timeout": 10}

``event`` is ``tool_call``, ``tool_result``, ``turn_start``, ``turn_end`` or ``session_start``. ``match`` (tool events
only) is a regular expression the whole tool name must match. ``command`` runs with ``/bin/bash -c`` in the working
folder through ``ctx.run_process``, so the ``sandbox`` item applies to it. It gets a JSON object on stdin (``event``,
``session_id``, ``cwd``, ``agent_id``; tool events add ``tool`` and ``input``; ``tool_result`` adds ``output`` and
``is_error``; ``turn_start`` adds ``text``) and ``MINIMAL_EVENT``, ``MINIMAL_SESSION_ID`` and ``MINIMAL_TOOL`` in its
environment.

A ``tool_call`` hook is a guard that fails closed: exit 0 allows the call; any other exit, a timeout or a program that
cannot start blocks it, and the model is told why (the last line of stderr). The other events never block: a failing
hook only shows a warning. ``turn_end`` hooks run for the user's turn, not for agents started by a tool. ``/hooks``
lists the hooks and how each one last ended. Settings: ``hooks`` and ``timeout`` (seconds, when an entry has none).

Install it with ``/ext``.
"""

import json
import re

__version__ = "1.0"
__api__ = "2.6"
__tags__ = ["workflow", "safety"]

DEFAULTS = {"hooks": [], "timeout": 30}

SCHEMA = {
    "hooks": {"description": "Hooks: a list of {event, command, match?, timeout?} objects (events: tool_call, tool_result, turn_start, turn_end, session_start)."},
    "timeout": {"description": "Seconds a hook may run when its entry has no timeout of its own.", "min": 1, "max": 3600},
}

EVENTS = ("tool_call", "tool_result", "turn_start", "turn_end", "session_start")
TOOL_EVENTS = ("tool_call", "tool_result")


def check_entry(entry):
    """``(event, command, match regex or None, timeout or None)`` of a hook entry; ``ValueError`` saying what is wrong."""
    if not isinstance(entry, dict):
        raise ValueError("an entry must be an object with event and command")
    event, command = entry.get("event"), entry.get("command")
    if event not in EVENTS:
        raise ValueError(f"event must be one of {', '.join(EVENTS)}")
    if not isinstance(command, str) or not command.strip():
        raise ValueError("command must be a non-empty string")
    match = entry.get("match")
    if match is not None:
        if event not in TOOL_EVENTS:
            raise ValueError(f"match applies only to {' and '.join(TOOL_EVENTS)}")
        try:
            match = re.compile(str(match))
        except re.error as e:
            raise ValueError(f"match is not a valid regular expression: {e}") from None
    timeout = entry.get("timeout")
    if timeout is not None and (isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or not timeout > 0):
        raise ValueError("timeout must be a number of seconds > 0")
    return event, command, match, timeout


def register(minimal):
    settings = minimal.declare_settings(DEFAULTS, SCHEMA)
    hooks = []
    """``(index, event, command, match, timeout)`` of the valid entries."""
    last = {}
    """``{index: outcome text}``: how each hook last ended."""
    entries = settings["hooks"]
    for i, entry in enumerate(entries):
        try:
            event, command, match, timeout = check_entry(entry)
        except ValueError as e:
            minimal.report_problem(f"hooks[{i}]: {e}")
            continue
        hooks.append((i, event, command, match, timeout))

    def run_hook(index, command, timeout, event, payload, ctx, tool):
        """Run one hook; ``None`` when it succeeded, else the reason it failed."""
        seconds = timeout or settings["timeout"]
        try:
            result = ctx.run_process(
                ["/bin/bash", "-c", command],
                timeout=seconds,
                input=json.dumps(payload, default=str),
                env={"MINIMAL_EVENT": event, "MINIMAL_SESSION_ID": ctx.session_id, "MINIMAL_TOOL": tool or ""},
            )
        except TimeoutError:
            last[index] = "timed out"
            return f"timed out after {seconds:g}s"
        except (OSError, RuntimeError, ValueError) as e:
            last[index] = f"error: {e}"
            return str(e)
        if result.returncode == 0:
            last[index] = "ok"
            return None
        last[index] = f"exit {result.returncode}"
        lines = [line.strip() for line in result.stderr.splitlines() if line.strip()]
        return lines[-1] if lines else f"exit {result.returncode}"

    def fire(event, ev, tool=None, extra=None):
        """Run the hooks of ``event`` that match; the first failing reason of a blocking event is returned."""
        ctx = ev["ctx"]
        payload = {"event": event, "session_id": ctx.session_id, "cwd": ctx.cwd, "agent_id": ev.get("agent_id") or getattr(ctx, "agent_id", "main")}
        if tool is not None:
            payload.update(tool=tool, input=ev.get("input"))
        payload.update(extra or {})
        for index, hook_event, command, match, timeout in hooks:
            if hook_event != event or (match is not None and not match.fullmatch(tool or "")):
                continue
            reason = run_hook(index, command, timeout, event, payload, ctx, tool)
            if reason is None:
                continue
            if event == "tool_call":
                return {"block": True, "reason": f"hook {command!r}: {reason}"}
            ctx.notify(f"hooks: {event}: hook {command!r}: {reason}", "warning")
        return None

    if any(h[1] == "tool_call" for h in hooks):

        @minimal.on("tool_call")
        def on_tool_call(ev):
            return fire("tool_call", ev, tool=ev["name"])

    if any(h[1] == "tool_result" for h in hooks):

        @minimal.on("tool_result")
        def on_tool_result(ev):
            fire("tool_result", ev, tool=ev["name"], extra={"output": ev.get("output"), "is_error": ev.get("is_error")})

    if any(h[1] == "turn_start" for h in hooks):

        @minimal.on("turn_start")
        def on_turn_start(ev):
            fire("turn_start", ev, extra={"text": ev.get("text")})

    if any(h[1] == "turn_end" for h in hooks):

        @minimal.on("turn_end")
        def on_turn_end(ev):
            if not ev["nested"]:
                fire("turn_end", ev)

    if any(h[1] == "session_start" for h in hooks):

        @minimal.on("session_start")
        def on_session_start(ev):
            fire("session_start", ev)

    def hooks_command(args, ctx):
        if not hooks:
            return "No hooks. Add entries to extensions.settings.hooks.hooks (/ext settings hooks)."
        rows = []
        for index, event, command, match, timeout in hooks:
            pattern = f" match={match.pattern!r}" if match is not None else ""
            rows.append(f"[{index}] {event}{pattern}  {command}  ({last.get(index, 'not run')})")
        return "\n".join(rows)

    minimal.register_command("hooks", hooks_command, description="list your hooks and how each last ended")
