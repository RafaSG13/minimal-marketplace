"""Agent monitor: a live tree of the agents of the session (main, subagents, ...), the session's tool activity and /agents.

A sidebar panel lists one line per agent, indented under the agent that started it: status glyph, name, model, tool
calls and elapsed time. Below it an "Activity" section (from the retired widgets/tool_timeline) shows each turn's tool
calls as coloured marks and the most used tools as bars. The agent rows are hidden while only the idle main agent
exists; the Activity section while no tool has been called. ``/agents`` opens a browser in the terminal UI
(``ctx.ui.screen``): Up/Down select an agent and show its prompt, status, usage, error, recent tool calls and last
reply; ``c`` (``cancel_key``) interrupts the selected running agent (``ctx.cancel_agent``); Esc closes.
``/agents <id|name>`` prints one agent's detail, and ``/agents`` without the terminal UI prints the tree.

Settings from tool_timeline keep their names (``turns``, ``marks``, ``top_tools``, ``bar_width``, ``name_width``);
its ``glyphs`` and ``styles`` are ``activity_glyphs`` and ``activity_styles`` here because ``glyphs`` is the status
glyphs of the agent rows, and ``activity`` switches the section off. Settings are stored per item, so a user of
tool_timeline sets them again under ``widgets/agent_monitor``.
"""

from __future__ import annotations

import re
import threading
import time
from collections import Counter, deque
from typing import NamedTuple

from minimal.api import MAIN_AGENT, WIDGET_AREAS, theme
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical, VerticalScroll
from textual.content import Content
from textual.screen import ModalScreen
from textual.widgets import Label, OptionList, Static
from textual.widgets.option_list import Option

__version__ = "2.1"
__api__ = "2.4"
__tags__ = ["agents", "ui", "diagnostics"]

PANEL = "agent_monitor"

DEFAULT_GLYPHS = {
    "running": theme.RUNNING,
    "done": theme.SUCCESS,
    "error": theme.ERROR,
    "interrupted": theme.WARNING,
    "max_turns": theme.WARNING,
}
"""Glyph of each agent status."""

STATUS_COLOR = {
    "running": "warning",
    "done": "success",
    "error": "error",
    "interrupted": "warning",
    "max_turns": "warning",
}
"""Theme colour of each agent status."""

ACTIVITY_GLYPHS = {"ok": "●", "error": "✘", "pending": "◌", "bar_empty": "░"}
"""Marks of a successful, failed and unfinished call, and the empty part of a bar."""

ACTIVITY_STYLES = {"ok": "success", "error": "error", "pending": "warning", "bar": "accent"}
"""Style of each mark and of the bars (names, ``$var`` or ``#rrggbb``, as in a panel line)."""

DEFAULTS = {
    "enabled": True,
    "panel": True,
    "title": "agents",
    "area": "sidebar",
    "order": 0,
    "interval": 1.0,
    "max_rows": 12,
    "label_width": 24,
    "model_width": 24,
    "trace_lines": 6,
    "reply_lines": 6,
    "prompt_chars": 1500,
    "max_tracked": 200,
    "hide_idle_main": True,
    "browser_interval": 0.5,
    "cancel_key": "c",
    "close_key": "q",
    "glyphs": DEFAULT_GLYPHS,
    "activity": True,
    "turns": 8,
    "marks": 26,
    "top_tools": 6,
    "bar_width": 12,
    "name_width": 8,
    "activity_glyphs": ACTIVITY_GLYPHS,
    "activity_styles": ACTIVITY_STYLES,
}

SCHEMA = {
    "enabled": {"description": "Track agents and offer /agents; false registers nothing."},
    "panel": {"description": "Show the sidebar panel (false: only the /agents command)."},
    "title": {"description": "Heading above the panel (empty: no heading)."},
    "area": {"description": "Where the panel goes by default (/ui move changes it).", "enum": list(WIDGET_AREAS)},
    "order": {"description": "Position among the panels of the area (lower first)."},
    "interval": {
        "description": "Seconds between panel redraws for the running times (0: only on agent events).",
        "min": 0,
        "max": 60,
    },
    "max_rows": {"description": "Agents drawn in the panel; older rows are replaced by a count.", "min": 1, "max": 200},
    "label_width": {"description": "Characters of an agent's name before it is cut (its id is kept).", "min": 4, "max": 80},
    "model_width": {"description": "Characters of the model name shown in a row.", "min": 4, "max": 80},
    "trace_lines": {"description": "Recent tool calls remembered and shown per agent.", "min": 1, "max": 50},
    "reply_lines": {"description": "Lines of an agent's last reply shown in its detail.", "min": 1, "max": 100},
    "prompt_chars": {"description": "Characters of an agent's prompt shown in its detail.", "min": 50, "max": 20000},
    "max_tracked": {
        "description": "Agents whose recent calls are remembered; the oldest is forgotten beyond that.",
        "min": 1,
        "max": 5000,
    },
    "hide_idle_main": {"description": "Hide the panel while only the idle main agent exists."},
    "browser_interval": {"description": "Seconds between refreshes of the /agents browser.", "min": 0.1, "max": 10},
    "cancel_key": {"description": "Key that interrupts the selected running agent in the /agents browser."},
    "close_key": {"description": "Key (besides Esc) that closes the /agents browser."},
    "glyphs": {
        "description": "Glyph per agent status: running, done, error, interrupted, max_turns. "
        "Missing statuses keep the default."
    },
    "activity": {"description": "Show the Activity section: each turn's tool calls as marks and calls per tool as bars."},
    "turns": {"description": "Most recent turns in Activity, one row each (0: no rows).", "min": 0, "max": 100},
    "marks": {"description": "Most marks on one turn's row; the rest are counted as +N.", "min": 1, "max": 200},
    "top_tools": {"description": "Tools shown in the calls-per-tool bars (0: no bars).", "min": 0, "max": 50},
    "bar_width": {"description": "Cells of a calls-per-tool bar.", "min": 1, "max": 60},
    "name_width": {"description": "Columns for a tool name in the bars; longer names are cut.", "min": 3, "max": 40},
    "activity_glyphs": {
        "description": "Glyphs of Activity by key: ok, error, pending (marks), bar_empty. Missing keys keep the default."
    },
    "activity_styles": {
        "description": "Styles of Activity by key: ok, error, pending (marks), bar. Names, $theme_var or #rrggbb, "
        "space-separated, e.g. 'bold $accent'."
    },
}


_STYLE_TOKEN = re.compile(
    r"^(?:\$[A-Za-z][\w-]*|#[0-9A-Fa-f]{6}|bold|italic|underline|reverse|foreground|accent|secondary|success|warning"
    r"|error|muted|dim|diff_added|diff_removed)$"
)


def _valid_style(value: str) -> bool:
    return bool(value.split()) and all(_STYLE_TOKEN.match(token) for token in value.split())


def _merge(kind: str, defaults: dict, user: dict, check) -> dict:
    """``defaults`` with the user's ``user`` overrides; ``ValueError`` naming ``kind`` for a bad key or value."""
    merged = dict(defaults)
    for key, value in user.items():
        if key not in defaults:
            raise ValueError(f"{kind}: unknown key {key!r} (known: {', '.join(defaults)})")
        if not isinstance(value, str) or not check(value):
            raise ValueError(f"{kind}.{key}: invalid value {value!r}")
        merged[key] = value
    return merged


def options(settings) -> dict:
    """The effective settings as a plain dict with the status ``glyphs`` merged over the defaults.

    Raises ``ValueError`` for an unknown status, an empty or unprintable glyph, or an empty key."""
    opts = dict(settings)
    glyphs = dict(DEFAULT_GLYPHS)
    for status, glyph in settings["glyphs"].items():
        if status not in DEFAULT_GLYPHS:
            raise ValueError(f"glyphs: unknown status {status!r} (known: {', '.join(DEFAULT_GLYPHS)})")
        if not isinstance(glyph, str) or not glyph or not glyph.isprintable():
            raise ValueError(f"glyphs.{status} must be a short printable string")
        glyphs[status] = glyph
    opts["glyphs"] = glyphs
    for key in ("cancel_key", "close_key"):
        if not opts[key].strip():
            raise ValueError(f"{key} must not be empty")
    opts["activity_glyphs"] = _merge(
        "activity_glyphs", ACTIVITY_GLYPHS, settings["activity_glyphs"], lambda v: bool(v) and v.isprintable()
    )
    opts["activity_styles"] = _merge("activity_styles", ACTIVITY_STYLES, settings["activity_styles"], _valid_style)
    return opts


DEFAULT_OPTS = options(DEFAULTS)
"""The defaults, for the pure helpers when no settings are passed."""

CALL_ARGS = ("path", "command", "pattern", "url", "query", "prompt", "name")
"""Tool input keys, in order of preference, shown next to a tool's name in the recent calls."""


# --- text helpers --------------------------------------------------------------


def _escape(ch: str) -> str:
    return ch.encode("unicode_escape").decode("ascii")


def one_line(text: object, width: int | None = None) -> str:
    """``text`` as one line: whitespace collapses to single spaces and other control characters are shown
    escaped (``\\x1b``), never sent to the terminal. Cut with ``…`` beyond ``width`` characters."""
    chars = (" " if ch.isspace() else ch if ch.isprintable() else _escape(ch) for ch in str(text))
    out = " ".join("".join(chars).split())
    return out if width is None or len(out) <= width else out[: max(width - 1, 0)].rstrip() + "…"


def block(text: object, limit: int) -> str:
    """``text`` keeping its line breaks, with other whitespace as spaces and control characters escaped; cut
    with ``…`` beyond ``limit`` characters."""
    text = str(text)
    cut = len(text) > limit
    chars = (
        "\n" if ch == "\n" else " " if ch.isspace() else ch if ch.isprintable() else _escape(ch) for ch in text[:limit]
    )
    out = "".join(chars).strip("\n")
    return out + "…" if cut else out


def elapsed(agent, now: float) -> float:
    """Seconds the agent has run: until it finished, or until ``now`` while it runs."""
    end = now if agent.finished is None else agent.finished
    return max(0.0, end - agent.started)


def format_elapsed(seconds: float) -> str:
    """``3.2s``, ``42s``, ``2m05s`` or ``1h02m``."""
    seconds = max(0.0, seconds)
    if seconds < 10:
        return f"{seconds:.1f}s"
    if seconds < 60:
        return f"{int(seconds)}s"
    minutes, secs = divmod(int(seconds), 60)
    if minutes < 60:
        return f"{minutes}m{secs:02d}s"
    return f"{minutes // 60}h{minutes % 60:02d}m"


# --- tree ----------------------------------------------------------------------


def flatten(agents) -> list[tuple[object, int]]:
    """``(agent, depth)`` in tree order: each agent is followed by the agents it started, oldest first.

    An agent whose parent is not in ``agents`` (or is itself) is a root, so nothing is lost; agents that only
    appear in a parent cycle are appended as roots, so nothing is listed twice either."""
    ids = {a.id for a in agents}
    children: dict[str, list] = {}
    roots = []
    for agent in agents:
        if agent.parent_id is None or agent.parent_id == agent.id or agent.parent_id not in ids:
            roots.append(agent)
        else:
            children.setdefault(agent.parent_id, []).append(agent)
    out: list[tuple[object, int]] = []
    seen: set[str] = set()

    def walk(start: list) -> None:
        stack = [(a, 0) for a in reversed(start)]
        while stack:
            agent, depth = stack.pop()
            if agent.id in seen:
                continue
            seen.add(agent.id)
            out.append((agent, depth))
            stack.extend((child, depth + 1) for child in reversed(children.get(agent.id, ())))

    walk(roots)
    walk([a for a in agents if a.id not in seen])
    return out


def visible(agents, opts: dict | None = None) -> bool:
    """Whether the panel shows: not when there is no agent or (with ``hide_idle_main``) only the idle main agent."""
    opts = opts or DEFAULT_OPTS
    if not agents:
        return False
    if not opts["hide_idle_main"]:
        return True
    return not (len(agents) == 1 and agents[0].id == MAIN_AGENT and agents[0].status != "running")


class Row(NamedTuple):
    """One agent's line: ``indent glyph label  details``; ``style`` is the theme colour name of the glyph."""

    indent: str
    glyph: str
    style: str
    label: str
    details: str

    def text(self) -> str:
        return f"{self.indent}{self.glyph} {self.label}  {self.details}"


def _calls(agent) -> str:
    return f"{agent.tool_calls} call{'' if agent.tool_calls == 1 else 's'}"


def make_row(agent, depth: int, now: float, opts: dict | None = None) -> Row:
    """The row of ``agent`` drawn ``depth`` levels deep."""
    opts = opts or DEFAULT_OPTS
    style = STATUS_COLOR.get(agent.status, "muted")
    glyph = opts["glyphs"].get(agent.status, "?")
    name = one_line(agent.name, opts["label_width"]) or "agent"
    label = name if agent.id == name else f"{name}#{one_line(agent.id)}"
    parts = [one_line(agent.model, opts["model_width"]), _calls(agent), format_elapsed(elapsed(agent, now))]
    return Row("  " * depth, glyph, style, label, " · ".join(p for p in parts if p))


def panel_lines(agents, now: float, opts: dict | None = None, activity: list | None = None) -> list | None:
    """The panel's lines for ``agents`` followed by the ``activity`` section (``None`` to hide the panel)."""
    opts = opts or DEFAULT_OPTS
    tree = agent_lines(agents, now, opts)
    if tree and activity:
        return [*tree, "", *activity]
    return tree or activity or None


def agent_lines(agents, now: float, opts: dict) -> list | None:
    """The agent tree's lines (``None`` when :func:`visible` says to hide it)."""
    if not visible(agents, opts):
        return None
    flat = flatten(agents)
    running = sum(a.status == "running" for a in agents)
    lines: list = [[(f"{running} running · {len(agents)} total", "dim")]]
    limit = opts["max_rows"]
    if len(flat) > limit:
        lines.append([(f"… {len(flat) - limit} earlier", "muted")])
        flat = flat[-limit:]
    for agent, depth in flat:
        row = make_row(agent, depth, now, opts)
        lines.append([row.indent, (row.glyph, row.style), " ", (row.label, "bold"), (f"  {row.details}", "dim")])
    return lines


# --- activity (from tool_timeline) ----------------------------------------------------


def _bar(fraction: float, width: int, color: str, empty: str) -> list:
    """A ``width``-cell gauge filled to ``fraction`` in ``color``, with eighth-cell precision, as pieces."""
    eighths = round(max(0.0, min(1.0, fraction)) * width * 8)
    full, part = divmod(eighths, 8)
    filled = "█" * full + ("▏▎▍▌▋▊▉"[part - 1] if part else "")
    return [(filled, color), (empty * (width - len(filled)), "dim")]


def turn_calls(messages: list[dict], live: dict[str, bool]) -> list[list[tuple[str, str]]]:
    """Per turn, its tool calls as ``(name, state)`` (``ok``, ``error`` or ``pending``); ``live`` maps call ids to
    ``is_error`` for the results the transcript does not hold yet."""
    errors: dict[str, bool] = {}
    for message in messages:
        if message.get("role") == "user" and isinstance(message.get("content"), list):
            for block in message["content"]:
                if isinstance(block, dict) and block.get("type") == "tool_result":
                    errors[block.get("tool_use_id")] = bool(block.get("is_error"))
    errors.update(live)
    turns: list[list[tuple[str, str]]] = []
    for message in messages:
        content = message.get("content")
        if message.get("role") == "user" and (
            isinstance(content, str) or not any(b.get("type") == "tool_result" for b in content or [])
        ):
            turns.append([])
        elif message.get("role") == "assistant" and isinstance(content, list):
            for block in content:
                if not isinstance(block, dict) or block.get("type") != "tool_use":
                    continue
                if not turns:
                    turns.append([])
                error = errors.get(block.get("id"))
                state = "pending" if error is None else "error" if error else "ok"
                turns[-1].append((str(block.get("name", "?")), state))
    return turns


def activity_lines(turns: list[list[tuple[str, str]]], opts: dict | None = None) -> list | None:
    """The Activity section for ``turns`` (see :func:`turn_calls`): a heading, a row of marks per recent turn and the
    most used tools as bars; ``None`` when no tool was called."""
    opts = opts or DEFAULT_OPTS
    calls = [call for turn in turns for call in turn]
    if not calls:
        return None
    glyphs, styles = opts["activity_glyphs"], opts["activity_styles"]
    errors = sum(state == "error" for _, state in calls)
    lines: list = [[("activity", "bold"), (f"  {len(calls)} calls · {errors} errors", "dim")]]
    first = max(0, len(turns) - opts["turns"])
    for n, turn in enumerate(turns[first:], first + 1):
        row = [(f"{n:>3} ", "dim"), *((glyphs[state], styles[state]) for _, state in turn[: opts["marks"]])]
        if len(turn) > opts["marks"]:
            row.append((f"+{len(turn) - opts['marks']}", "dim"))
        lines.append(row)
    if opts["top_tools"]:
        lines.append("")
        top = Counter(name for name, _ in calls).most_common(opts["top_tools"])
        most = top[0][1]
        width = opts["name_width"]
        for name, count in top:
            bar = _bar(count / most, opts["bar_width"], styles["bar"], glyphs["bar_empty"])
            lines.append([f"{one_line(name, width):<{width}} ", *bar, f" {count}"])
    return lines


class Activity:
    """The Activity section, cached per transcript state; ``live`` follows the tool results of the turn running."""

    def __init__(self, opts: dict) -> None:
        self.opts = opts
        self.errors: dict[str, bool] = {}
        self.version = 0
        self._key: tuple | None = None
        self._lines: list | None = None

    def live(self, ctx, event: dict) -> None:
        if event["kind"] == "start":
            changed = bool(self.errors)
            self.errors.clear()
        elif event["kind"] == "tool_result":
            changed = True
            self.errors[event["call"]["id"]] = bool(event["result"].get("is_error"))
        else:
            return
        if changed:
            self.version += 1

    def lines(self, messages: list[dict]) -> list | None:
        key = (
            id(messages),
            len(messages),
            id(messages[0]) if messages else 0,
            id(messages[-1]) if messages else 0,
            self.version,
        )
        if key != self._key:
            self._lines = activity_lines(turn_calls(messages, self.errors), self.opts)
            self._key = key
        return self._lines


def tree_text(agents, now: float, opts: dict | None = None) -> str:
    """The tree as plain text, one row per agent."""
    return "\n".join(make_row(agent, depth, now, opts).text() for agent, depth in flatten(agents))


def find_agent(agents, query: str):
    """The agent whose id is ``query`` or, failing that, the newest one named ``query``; ``None`` if none."""
    query = query.strip()
    for agent in agents:
        if agent.id == query:
            return agent
    named = [a for a in agents if a.name == query]
    return named[-1] if named else None


# --- what the agents did, from events ------------------------------------------------


def _call_line(event: dict) -> str:
    glyph = theme.ERROR if event.get("is_error") else theme.SUCCESS
    args = event.get("input") if isinstance(event.get("input"), dict) else {}
    arg = next((args[key] for key in CALL_ARGS if isinstance(args.get(key), str) and args[key].strip()), "")
    line = f"{glyph} {one_line(event.get('name', '?'), 40)} {one_line(arg, 60)}".rstrip()
    if event.get("is_error"):
        line += f" - {one_line(event.get('output', ''), 80)}"
    return line


class Monitor:
    """What ``ctx.agents()`` does not carry: each agent's recent tool calls and last reply, from the events.

    The agent's own transcript (``AgentResult.messages``) is only handed to whoever started it, so the monitor
    keeps what it can see."""

    def __init__(self, opts: dict | None = None) -> None:
        self.opts = opts or DEFAULT_OPTS
        self._lock = threading.Lock()
        self._calls: dict[str, deque[str]] = {}
        self._replies: dict[str, str] = {}

    def tool_result(self, event: dict) -> None:
        agent_id = event.get("agent_id")
        if not isinstance(agent_id, str):
            return
        line = _call_line(event)
        with self._lock:
            calls = self._calls.get(agent_id)
            if calls is None:
                if len(self._calls) >= self.opts["max_tracked"]:
                    self._calls.pop(next(iter(self._calls)))
                calls = self._calls[agent_id] = deque(maxlen=self.opts["trace_lines"])
            calls.append(line)

    def agent_end(self, event: dict) -> None:
        agent_id, text = event.get("agent_id"), event.get("text")
        if isinstance(agent_id, str) and isinstance(text, str):
            with self._lock:
                if agent_id not in self._replies and len(self._replies) >= self.opts["max_tracked"]:
                    self._replies.pop(next(iter(self._replies)))
                self._replies[agent_id] = text[-4000:]

    def clear(self, _event: dict | None = None) -> None:
        with self._lock:
            self._calls.clear()
            self._replies.clear()

    def trace(self, agent_id: str) -> tuple[list[str], str]:
        """``(recent tool call lines, last reply)`` of the agent."""
        with self._lock:
            return list(self._calls.get(agent_id, ())), self._replies.get(agent_id, "")


def format_detail(agent, now: float, calls: list[str] = (), reply: str = "", opts: dict | None = None) -> str:
    """Everything known about one agent, as plain text."""
    opts = opts or DEFAULT_OPTS
    row = make_row(agent, 0, now, opts)
    usage = agent.usage
    tokens = f"{usage.input_tokens:,} in · {usage.output_tokens:,} out"
    if usage.cache_read_tokens or usage.cache_write_tokens:
        tokens += f" · cache {usage.cache_read_tokens:,} read / {usage.cache_write_tokens:,} written"
    lines = [
        f"{row.glyph} {row.label} · {agent.status} · {format_elapsed(elapsed(agent, now))}",
        f"parent: {one_line(agent.parent_id) if agent.parent_id else '-'} · "
        f"model: {one_line(agent.model)} ({one_line(agent.provider)}) · {_calls(agent)}",
        f"tokens: {tokens}",
    ]
    if agent.error:
        lines.append(f"error: {block(agent.error, 600)}")
    lines += ["", "prompt:", *(f"  {line.rstrip()}" for line in block(agent.prompt, opts["prompt_chars"]).splitlines())]
    if calls:
        lines += ["", "recent tool calls:", *(f"  {one_line(line, 200)}" for line in calls)]
    reply_lines = [line.rstrip() for line in block(reply, 4000).splitlines() if line.strip()][-opts["reply_lines"] :]
    if reply_lines:
        lines += ["", "last reply:", *(f"  {one_line(line, 200)}" for line in reply_lines)]
    return "\n".join(lines)


# --- terminal UI -----------------------------------------------------------------


class AgentsScreen(ModalScreen[None]):
    """The agent tree with the selected agent's detail; refreshes while open."""

    DEFAULT_CSS = """
    AgentsScreen { align: center middle; background: $modal-overlay; }
    AgentsScreen > Vertical {
        width: 90%; max-width: 120; height: auto; max-height: 90%;
        padding: 1 2; background: $surface;
    }
    AgentsScreen .title { width: 100%; text-style: bold; margin-bottom: 1; }
    AgentsScreen OptionList { height: auto; max-height: 10; background: $surface; }
    AgentsScreen OptionList:focus { background-tint: $foreground 0%; }
    AgentsScreen OptionList > .option-list--option-highlighted,
    AgentsScreen OptionList:focus > .option-list--option-highlighted {
        color: $foreground; background: $panel; text-style: bold;
    }
    AgentsScreen VerticalScroll { height: auto; max-height: 18; margin-top: 1; border-top: solid $border-muted; }
    AgentsScreen #detail { height: auto; padding: 1 0 0 0; }
    AgentsScreen .hint { color: $dim; margin-top: 1; }
    """

    BINDINGS = [Binding("escape", "close", "Close")]

    def __init__(self, ctx, monitor: Monitor, opts: dict) -> None:
        super().__init__()
        self.ctx = ctx
        self.monitor = monitor
        self.opts = opts
        self.selected: str | None = None
        self.ids: list[str] = []
        self.rows: list[str] = []
        self.shown = ""

    def compose(self) -> ComposeResult:
        cancel, close = self.opts["cancel_key"], self.opts["close_key"]
        with Vertical():
            yield Label("Agents", classes="title")
            yield OptionList(id="agents")
            with VerticalScroll():
                yield Static("", id="detail", markup=False)
            yield Label(f"↑↓ select · {cancel} interrupt the selected running agent · esc/{close} close", classes="hint")

    def on_mount(self) -> None:
        self.query_one(OptionList).focus()
        self.refresh_agents()
        self.set_interval(self.opts["browser_interval"], self.refresh_agents)

    def on_key(self, event) -> None:
        if event.key == self.opts["cancel_key"]:
            event.stop()
            self.action_cancel_agent()
        elif event.key == self.opts["close_key"]:
            event.stop()
            self.action_close()

    def _content(self, agent, depth: int, now: float) -> Content:
        row = make_row(agent, depth, now, self.opts)
        return Content.assemble(row.indent, (row.glyph, f"${row.style}"), " ", row.label, f"  {row.details}")

    def refresh_agents(self) -> None:
        agents = self.ctx.agents()
        flat = flatten(agents)
        now = time.time()
        ids = [agent.id for agent, _ in flat]
        rows = [make_row(agent, depth, now, self.opts).text() for agent, depth in flat]
        options = self.query_one(OptionList)
        if ids == self.ids:
            for index, ((agent, depth), text) in enumerate(zip(flat, rows)):
                if text != self.rows[index]:
                    options.replace_option_prompt_at_index(index, self._content(agent, depth, now))
        else:
            options.clear_options()
            options.add_options([Option(self._content(agent, depth, now), id=agent.id) for agent, depth in flat])
            if ids:
                index = ids.index(self.selected) if self.selected in ids else 0
                options.highlighted = index
                self.selected = ids[index]
        self.ids, self.rows = ids, rows
        self.show_detail(agents, now)

    def show_detail(self, agents, now: float) -> None:
        agent = next((a for a in agents if a.id == self.selected), None)
        text = (
            "No agents yet."
            if agent is None
            else format_detail(agent, now, *self.monitor.trace(agent.id), opts=self.opts)
        )
        if text != self.shown:
            self.shown = text
            self.query_one("#detail", Static).update(text)

    def on_option_list_option_highlighted(self, event: OptionList.OptionHighlighted) -> None:
        event.stop()
        self.selected = event.option.id
        self.show_detail(self.ctx.agents(), time.time())

    def action_cancel_agent(self) -> None:
        agent = next((a for a in self.ctx.agents() if a.id == self.selected), None)
        if agent is None:
            return
        if agent.status != "running" or not self.ctx.cancel_agent(agent.id):
            self.app.notify(f"Agent {one_line(agent.id)} is not running ({agent.status}): nothing to interrupt.",
                            severity="warning", markup=False)
            return
        self.app.notify(f"Interrupting agent {one_line(agent.id)}.", markup=False)
        self.refresh_agents()

    def action_close(self) -> None:
        self.dismiss(None)


# --- registration ----------------------------------------------------------------------


def register(minimal) -> None:
    settings = minimal.declare_settings(DEFAULTS, SCHEMA)
    if not settings["enabled"]:
        return
    opts = options(settings)
    monitor = Monitor(opts)

    activity = Activity(opts)

    def render(ctx):
        return panel_lines(ctx.agents(), time.time(), opts, activity.lines(ctx.messages) if opts["activity"] else None)

    def agents(args, ctx):
        found = ctx.agents()
        if not found:
            print("No agents yet: the main agent appears after the first turn, the others when a tool starts one.")
            return
        now = time.time()
        if args:
            agent = find_agent(found, args)
            if agent is None:
                raise ValueError(f"no agent {one_line(args, 40)!r}; run /agents to list them")
            print(format_detail(agent, now, *monitor.trace(agent.id), opts=opts))
            return
        try:
            ctx.ui.screen(lambda dismiss: AgentsScreen(ctx, monitor, opts))
        except RuntimeError:  # the plain terminal has no screens
            print(tree_text(found, now, opts))
            print("(The interactive browser needs the terminal UI; /agents <id|name> prints one agent in full.)")

    def poke(event: dict) -> None:
        invalidate = getattr(event.get("ctx"), "invalidate", None)
        if invalidate is not None:
            invalidate()

    minimal.on("tool_result", monitor.tool_result)
    minimal.on("agent_end", monitor.agent_end)
    minimal.on("session_switch", monitor.clear)
    if opts["panel"]:
        minimal.on("agent_start", poke)
        minimal.on("agent_end", poke)
        minimal.register_panel(
            PANEL,
            render,
            area=opts["area"],
            interval=opts["interval"],
            order=opts["order"],
            title=opts["title"] or None,
            collapsible=True,
            live=activity.live,
        )
    minimal.register_command(
        "agents", agents, description="show the agent tree; /agents opens a browser, /agents <id|name> prints one agent"
    )
