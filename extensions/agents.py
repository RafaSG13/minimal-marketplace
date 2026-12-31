"""Named agents: Markdown files that define specialists the model can hand tasks to, several at a time. Install it with `/ext`.

An agent is a file ``<name>.md`` under ``~/.minimal/agents/`` or, in a trusted project, ``.minimal/agents/`` (a project
agent wins over a global one of the same name). The frontmatter says when to use it and what it may do; the body is added
to its system prompt::

    ---
    description: Reviews a diff for security problems.
    tools: read, grep, glob
    model: claude-haiku-4-5
    reasoning_effort: low
    max_turns: 20
    ---
    You review code for security problems only. Report each one as path:line, the risk and the fix.

``description`` is required. ``tools`` is a comma-separated allow-list, or ``read-only`` for every tool that changes
nothing; without it the agent has all the tools of the session. ``provider`` picks another provider (its default model
unless ``model`` is given). Permissions, confirmations and the current mode apply to an agent as to the main one.

The model calls the tool ``agent`` with one or more tasks. Each runs in a fresh agent that sees nothing of the
conversation; only final messages come back. Tasks whose agent can only read run side by side (``max_parallel``), the
others one after another, so two agents never edit at the same time (for that, see ``tools/worktrees``). The item
brings one agent, ``explore``, which searches the codebase and reports; a file ``explore.md`` replaces it.

``/agent`` lists the agents, ``/agent <name> <task>`` asks for one by name. A changed file is picked up when the next
turn starts. Settings (``/ext settings agents``): ``global_dir``, ``project_dir``, ``builtin`` and ``max_parallel``.

Install it with ``/ext``.
"""

import os
import re
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

from minimal.api import REASONING_EFFORTS, TurnInterrupted

__version__ = "1.0"
__api__ = "2.6"
__tags__ = ["agents", "workflow"]

TOOL = "agent"
READ_ONLY = "read-only"
NAME = re.compile(r"[a-z0-9][a-z0-9_-]*")
KEYS = ("description", "tools", "model", "provider", "reasoning_effort", "max_turns")
MAX_TASKS = 16
"""Most tasks in one call."""

NOTE = (
    "You are the agent {name}, started by another agent. Do the task with the tools you have and finish with a concise "
    "report: the caller sees only your last message and cannot answer questions, so state any assumption you made."
)

DEFAULTS = {"global_dir": "~/.minimal/agents", "project_dir": ".minimal/agents", "builtin": True, "max_parallel": 4}

SCHEMA = {
    "global_dir": {"description": "Folder of your agents (<name>.md files); ~ is expanded."},
    "project_dir": {"description": "Folder of a trusted project's agents, relative to the working folder."},
    "builtin": {"description": "Offer the agent explore, which searches the codebase with read-only tools."},
    "max_parallel": {"description": "Most read-only agents of one call running at once.", "min": 1, "max": 16},
}


@dataclass(frozen=True)
class Agent:
    """One definition; ``tools`` is ``None`` for all of the session's, or :data:`READ_ONLY`, or a tuple of names."""

    name: str
    description: str
    prompt: str
    tools: "tuple[str, ...] | str | None" = None
    model: "str | None" = None
    provider: "str | None" = None
    reasoning_effort: "str | None" = None
    max_turns: "int | None" = None
    source: str = "built in"


EXPLORE = Agent(
    "explore",
    "Searches the codebase and reports where things are and how they work, without changing anything. Use it for "
    "questions that need many searches or files.",
    "Search widely first (several patterns and names at once), then read only the parts that matter. Report the answer, "
    "then the evidence as path:line with a few words each. Do not paste long code, and say what you did not find.",
    tools=READ_ONLY,
)


def parse_agent(path):
    """The :class:`Agent` the file at ``path`` defines; ``ValueError`` saying what is wrong with it."""
    lines = Path(path).read_text(encoding="utf-8").splitlines()
    if not lines or lines[0].strip() != "---":
        raise ValueError("it must start with a frontmatter block (---) that has a description")
    end = next((i for i, line in enumerate(lines) if i and line.strip() == "---"), None)
    if end is None:
        raise ValueError("the frontmatter block is not closed with ---")
    fields = {}
    for line in lines[1:end]:
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        key, sep, value = line.partition(":")
        key = key.strip()
        if not sep or key not in KEYS:
            raise ValueError(f"unknown frontmatter line {line.strip()!r} (fields: {', '.join(KEYS)}, each on one line)")
        fields[key] = value.strip().strip("\"'")
    if not fields.get("description"):
        raise ValueError("description is missing: the model reads it to decide when to use the agent")
    tools = None
    if "tools" in fields:
        names = tuple(dict.fromkeys(t.strip() for t in fields["tools"].strip("[]").split(",") if t.strip()))
        if not names:
            raise ValueError(f"tools is empty; list tool names, write {READ_ONLY}, or remove the line for all tools")
        tools = READ_ONLY if names == (READ_ONLY,) else names
    effort = fields.get("reasoning_effort") or None
    if effort is not None and effort not in REASONING_EFFORTS:
        raise ValueError(f"reasoning_effort must be one of {', '.join(REASONING_EFFORTS)}, not {effort!r}")
    turns = fields.get("max_turns") or None
    if turns is not None and (not turns.isdecimal() or int(turns) < 1):
        raise ValueError(f"max_turns must be a whole number from 1, not {turns!r}")
    return Agent(
        name=Path(path).stem,
        description=fields["description"],
        prompt="\n".join(lines[end + 1 :]).strip(),
        tools=tools,
        model=fields.get("model") or None,
        provider=fields.get("provider") or None,
        reasoning_effort=effort,
        max_turns=int(turns) if turns else None,
        source=str(path),
    )


def scan(folder):
    """``({name: Agent}, [problem texts])`` of the definitions in ``folder``."""
    found, problems = {}, []
    try:
        children = sorted(os.listdir(folder))
    except OSError:
        return found, problems
    for child in children:
        path = Path(folder, child)
        if path.suffix != ".md" or not path.is_file():
            continue
        if not NAME.fullmatch(path.stem):
            problems.append(f"{path}: the name must be lowercase letters, digits, _ and -; skipped")
            continue
        try:
            found[path.stem] = parse_agent(path)
        except (ValueError, OSError) as e:  # UnicodeDecodeError is a ValueError
            problems.append(f"{path}: {e}; skipped")
    return found, problems


def stamp(folder):
    """What changes when a definition in ``folder`` does."""
    try:
        return tuple((c, os.stat(Path(folder, c)).st_mtime_ns) for c in sorted(os.listdir(folder)) if c.endswith(".md"))
    except OSError:
        return ()


def tools_of(agent, registered):
    """The ``tools`` argument of the agent's run: ``None`` for all, else the names in ``registered`` it may use.

    Raises:
        ValueError: if it lists a tool that is not registered.
    """
    if agent.tools is None:
        return None
    if agent.tools == READ_ONLY:
        return [name for name, tool in registered.items() if tool.read_only is True and name != TOOL]
    unknown = [name for name in agent.tools if name not in registered]
    if unknown:
        raise ValueError(
            f"agent {agent.name}: unknown tool(s) {', '.join(unknown)} in {agent.source} (tools: {', '.join(registered)})"
        )
    return [name for name in agent.tools if name != TOOL]


def only_reads(agent, registered):
    """Whether nothing the agent can call changes anything, so it may run next to others."""
    if agent.tools is None:
        return False
    return agent.tools == READ_ONLY or all(
        name in registered and registered[name].read_only is True for name in agent.tools if name != TOOL
    )


def register(minimal):
    settings = minimal.declare_settings(DEFAULTS, SCHEMA)
    state = {"stamps": None, "agents": {}, "description": None}
    reported = set()

    def folders(cwd, trusted):
        out = [os.path.expanduser(settings["global_dir"])]
        if trusted:
            out.append(os.path.join(cwd, settings["project_dir"]))
        return out

    def refresh(cwd, trusted):
        """Read the definitions again if a file changed, and offer the tool with the agents there are now."""
        places = folders(cwd, trusted)
        stamps = [(place, stamp(place)) for place in places]
        if stamps == state["stamps"]:
            return
        agents = {EXPLORE.name: EXPLORE} if settings["builtin"] else {}
        for place in places:
            found, problems = scan(place)
            agents.update(found)
            for problem in problems:
                if problem not in reported:
                    reported.add(problem)
                    minimal.report_problem(problem)
        state.update(stamps=stamps, agents=agents)
        # Registering again with other text would make the provider's prompt cache miss: only when the text changes.
        description = describe(agents)
        if description != state["description"]:
            state["description"] = description
            offer(description, sorted(agents))

    def describe(agents):
        listed = "\n".join(f"- {a.name}: {a.description}" for a in sorted(agents.values(), key=lambda a: a.name))
        return (
            "Hand self-contained tasks to specialised agents that work alone and return only their final message. An "
            "agent sees nothing of this conversation: put the goal, the paths and the form of the report in the task. "
            "Pass several tasks at once when they are independent: read-only agents run side by side. Do not hand over "
            f"what takes you a call or two.\nAgents:\n{listed or '(none defined)'}"
        )

    def tasks_of(input):
        """The ``(agent, task)`` pairs of a call."""
        tasks = input.get("tasks")
        if not isinstance(tasks, list) or not 0 < len(tasks) <= MAX_TASKS:
            raise ValueError(f"agent: tasks must be a list of 1 to {MAX_TASKS} {{agent, task}} objects")
        pairs = []
        for number, item in enumerate(tasks, 1):
            name, task = (item.get("agent"), item.get("task")) if isinstance(item, dict) else (None, None)
            if name not in state["agents"]:
                raise ValueError(f"agent: task {number}: no agent {name!r} (agents: {', '.join(sorted(state['agents'])) or 'none'})")
            if not isinstance(task, str) or not task.strip():
                raise ValueError(f"agent: task {number}: task must say everything the agent needs")
            pairs.append((state["agents"][name], task.strip()))
        return pairs

    def run_one(agent, task, tools, ctx):
        """``(finished, text)`` of one run."""
        limits = {"exclude_tools": {TOOL}} if tools is None else {"tools": tools}
        note = NOTE.format(name=agent.name)
        result = ctx.run_agent_result(
            task,
            name=agent.name,
            system_note=f"{note}\n\n{agent.prompt}" if agent.prompt else note,
            model=agent.model,
            provider=agent.provider,
            reasoning_effort=agent.reasoning_effort,
            max_turns=agent.max_turns,
            **limits,
        )
        text = result.text.strip()
        if result.status == "done":
            return True, text or "(no text)"
        why = {"max_turns": "ran out of turns: split the task", "interrupted": "was interrupted"}.get(result.status, "failed")
        return False, f"The agent {why}{f' ({result.error})' if result.error else ''}." + (f"\nIts last message:\n{text}" if text else "")

    def run(input, ctx):
        pairs = tasks_of(input)
        tools = [tools_of(agent, ctx.tools) for agent, _ in pairs]  # before any starts: a bad definition runs nothing
        results = [None] * len(pairs)

        def work(index):
            agent, task = pairs[index]
            try:
                results[index] = run_one(agent, task, tools[index], ctx)
            except TurnInterrupted:
                raise
            except Exception as e:  # an unknown provider or model: the other tasks go on
                results[index] = (False, f"The agent could not run: {e}")

        readers = [i for i, (agent, _) in enumerate(pairs) if only_reads(agent, ctx.tools)]
        if len(readers) > 1:
            with ThreadPoolExecutor(min(settings["max_parallel"], len(readers)), thread_name_prefix="agent") as pool:
                list(pool.map(work, readers))
        for index in range(len(pairs)):
            if results[index] is None:
                ctx.check_cancelled()
                work(index)
        ctx.check_cancelled()
        if len(pairs) == 1:
            finished, text = results[0]
            if not finished:
                raise RuntimeError(text)
            return text
        if not any(finished for finished, _ in results):
            raise RuntimeError("\n\n".join(text for _, text in results))
        return "\n\n".join(
            f"## {number}. {agent.name}{'' if finished else ' (failed)'}\n{text}"
            for number, ((agent, _), (finished, text)) in enumerate(zip(pairs, results), 1)
        )

    def calls_only_readers(input, ctx):
        return all(only_reads(agent, ctx.tools) for agent, _ in tasks_of(input))

    def offer(description, names):
        minimal.register_tool(
            TOOL,
            run,
            description,
            {
                "type": "object",
                "properties": {
                    "tasks": {
                        "type": "array",
                        "minItems": 1,
                        "maxItems": MAX_TASKS,
                        "items": {
                            "type": "object",
                            "properties": {
                                "agent": {"type": "string", "enum": names},
                                "task": {"type": "string", "description": "Complete instructions for the agent"},
                            },
                            "required": ["agent", "task"],
                        },
                    }
                },
                "required": ["tasks"],
            },
            confirm=False,  # what an agent does is confirmed tool by tool
            read_only=calls_only_readers,
        )

    register_lock = threading.Lock()

    @minimal.on("turn_start")
    def pick_up_changes(event):
        with register_lock:
            refresh(event["ctx"].cwd, event["ctx"].project_trusted)

    refresh(os.getcwd(), minimal.project_trusted)

    def command(args, ctx):
        with register_lock:
            refresh(ctx.cwd, ctx.project_trusted)
        agents = state["agents"]
        name, _, task = args.strip().partition(" ")
        if not name:
            rows = []
            for agent in sorted(agents.values(), key=lambda a: a.name):
                tools = "all tools" if agent.tools is None else agent.tools if agent.tools == READ_ONLY else ", ".join(agent.tools)
                model = " / ".join(v for v in (agent.provider, agent.model, agent.reasoning_effort) if v) or "session model"
                rows.append(f"{agent.name}  {agent.description}\n  {tools} · {model} · {agent.source}")
            places = ", ".join(folders(ctx.cwd, ctx.project_trusted))
            return "\n".join(rows) or f"No agents. Put <name>.md files in {places}."
        if name not in agents:
            return f"no agent {name!r}; /agent lists them"
        if not task.strip():
            return f"usage: /agent {name} <task>"
        ctx.queue_user_message(f"Use the {TOOL} tool to have the agent {name!r} do this, then tell me the result: {task.strip()}")
        return None

    def complete(args, ctx):
        return [name for name in sorted(state["agents"]) if name.startswith(args)] if " " not in args else []

    minimal.register_command("agent", command, description="list the named agents, or use one: /agent [name task]", complete=complete)
