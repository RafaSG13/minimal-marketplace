"""Scope fence: block edits outside declared paths or over a diff budget.

/fence <path-or-glob>... [--lines N] limits where the model may write and how
many lines it may change; /fence off removes the fence. Settings (`/ext settings
scope_fence`) set a default budget, the guarded tools, exempt prefixes, the
messages the model sees, the panel and an optional status segment and key.

The guard fails closed: if its saved fence cannot be read, or a diff budget cannot be measured (no git repository or
commit), write and edit are blocked with what to do instead of being allowed.
"""

__version__ = "1.11"
__api__ = "2.4"
__tags__ = ["safety"]

import json
import os
import shlex
import subprocess
from pathlib import Path, PurePosixPath

from minimal.api import WIDGET_AREAS, STATUS_SIDES, glob_regex

GIT_SCOPE = ("--", ".", ":(exclude).minimal")
_data_dir = None
"""This extension's ``minimal.data_dir``, set by :func:`register`; the folder is created on first use, not at load."""


def _state_file():
    return _data_dir() / "state.json"


USAGE = "usage: /fence <path-or-glob>... [--lines N] | /fence off"
OUTSIDE_MESSAGE = (
    "{path} is outside the fence ({globs}). Do not work around it: "
    "tell the user why you need this file so they can widen the fence with /fence."
)
BUDGET_MESSAGE = (
    "diff budget used up ({used}/{lines} changed lines). Stop editing, summarise what is done and what remains."
)
UNREADABLE_MESSAGE = (
    "the scope fence state {path} is unreadable ({why}), so edits are blocked rather than allowed. "
    "Do not work around it: tell the user to run /fence off, or /fence <paths> to set a new fence."
)
UNMEASURABLE_MESSAGE = (
    "the diff budget ({lines} lines) cannot be measured: `git diff HEAD` failed in {cwd} (not a git repository, or no "
    "commit yet), so edits are blocked rather than allowed. Tell the user to make a first commit or to run /fence "
    "again without --lines."
)
BASH_MESSAGE = "[fence] this command changed files outside the fence: {paths}. Revert them unless the user asked for it."
MESSAGE_FIELDS = {
    "outside_message": {"path": "src/x.py", "globs": "docs/**"},
    "budget_message": {"used": 10, "lines": 10},
    "bash_message": {"paths": "src/x.py"},
}
GUARDABLE = ("write", "edit")
UNREADABLE_PANEL = "fence state unreadable: edits are blocked; /fence off clears it"

DEFAULTS = {
    "enabled": True,
    "tools": list(GUARDABLE),
    "exempt": [".minimal/"],
    "default_lines": 0,
    "outside_message": OUTSIDE_MESSAGE,
    "budget_message": BUDGET_MESSAGE,
    "bash_message": BASH_MESSAGE,
    "check_bash": True,
    "title": "FENCE",
    "area": "sidebar",
    "order": 0,
    "blocked_shown": 3,
    "status": False,
    "status_side": "left",
    "key": "",
}

SCHEMA = {
    "enabled": {"description": "Enforce the fence; false registers nothing (no guard, command or panel)."},
    "tools": {"description": "Tools whose `path` the fence guards: any of write, edit."},
    "exempt": {"description": "Path prefixes (relative to the project) that are always allowed and never counted as outside."},
    "default_lines": {
        "description": "Diff budget in changed lines for a fence made without --lines (0: no budget).",
        "min": 0,
        "max": 10_000_000,
    },
    "outside_message": {"description": "What the model is told when a path is outside the fence; {path} and {globs}."},
    "budget_message": {"description": "What the model is told when the diff budget is used up; {used} and {lines}."},
    "bash_message": {"description": "Note appended to a bash result that changed files outside the fence; {paths}."},
    "check_bash": {"description": "Compare git status around bash calls and note files changed outside the fence."},
    "title": {"description": "Heading above the panel (empty: no heading)."},
    "area": {"description": "Where the panel goes by default (/ui move changes it).", "enum": list(WIDGET_AREAS)},
    "order": {"description": "Position among the panels of the area (lower first)."},
    "blocked_shown": {"description": "Most recently blocked paths the panel lists (0: none).", "min": 0, "max": 20},
    "status": {"description": "Also show the active fence as a status-line segment."},
    "status_side": {"description": "Side of the status line for that segment.", "enum": list(STATUS_SIDES)},
    "key": {
        "description": "Key that shows the fence as a notice, e.g. ctrl+shift+f or f6 (empty: no key). "
        "Needs ctrl/alt or a function key."
    },
}


def check_settings(settings):
    """``(settings, problems)``: ``settings`` as a dict where each key that is inconsistent beyond what the schema checks is
    back to its default, and one text per fix. A guard must keep guarding, so a typo never stops it from loading."""
    fixed, problems = dict(settings), []
    where = "extensions.settings.scope_fence."
    for name, sample in MESSAGE_FIELDS.items():
        try:
            fixed[name].format(**sample)
        except (KeyError, IndexError, ValueError, AttributeError) as exc:
            known = ", ".join("{" + k + "}" for k in sample)
            problems.append(
                f"{where}{name} is not a valid template ({exc!r}); use only {known}, and write literal braces as "
                "{{ and }}; the default message is used until you fix it"
            )
            fixed[name] = DEFAULTS[name]
    for name in ("tools", "exempt"):
        if not all(isinstance(v, str) and v for v in fixed[name]):
            problems.append(f"{where}{name} must be a list of non-empty strings; the default is used until you fix it")
            fixed[name] = list(DEFAULTS[name])
    bad = [t for t in fixed["tools"] if t not in GUARDABLE]
    if bad:
        problems.append(
            f"{where}tools has {', '.join(map(repr, bad))}; the fence guards only {', '.join(GUARDABLE)}; "
            "the default is used until you fix it"
        )
        fixed["tools"] = list(DEFAULTS["tools"])
    return fixed, problems


# --- vendored git ---
SECRET_ENV = ("ANTHROPIC_API_KEY", "OPENAI_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY", "BRAVE_API_KEY")
"""Variables a child process never inherits."""


def _git(cwd, *args, timeout=10, optional_locks=True):
    """``git`` output, or ``None`` if it failed, timed out or git is missing.

    ``core.fsmonitor`` is off: a repository's own config must not run a program because we looked at its status. The
    child gets no secret keys, prompts, pager or colour; ``optional_locks=False`` adds ``--no-optional-locks`` for
    callers that poll, so looking never rewrites the index.
    """
    env = {k: v for k, v in os.environ.items() if k not in SECRET_ENV}
    env.update(GIT_TERMINAL_PROMPT="0", PAGER="cat", GIT_PAGER="cat", NO_COLOR="1")
    argv = ["git", "-c", "core.fsmonitor=false", *([] if optional_locks else ["--no-optional-locks"]), *args]
    try:
        result = subprocess.run(
            argv,
            cwd=cwd,
            capture_output=True,
            text=True,
            errors="replace",
            timeout=timeout,
            stdin=subprocess.DEVNULL,
            env=env,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return result.stdout if result.returncode == 0 else None
# --- end vendored git ---


def _fence(path):
    """The saved fence, or ``None`` when there is none.

    Raises:
        ValueError: if the file exists but is not a fence; a guard that cannot read its fence must not allow everything.
    """
    path = Path(path)
    if not path.exists():
        return None
    try:
        fence = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError(UNREADABLE_MESSAGE.format(path=path, why=str(exc).splitlines()[0] if str(exc) else "unreadable")) from None
    ok = (
        isinstance(fence, dict)
        and isinstance(fence.get("globs"), list)
        and all(isinstance(g, str) for g in fence["globs"])
        and isinstance(fence.get("blocked", []), list)
        and (fence.get("lines") is None or isinstance(fence["lines"], int))
    )
    if not ok:
        raise ValueError(UNREADABLE_MESSAGE.format(path=path, why="not a fence"))
    fence.setdefault("blocked", [])
    return fence


def _save(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def _budget(fence, settings):
    """The fence's line budget: its own ``--lines``, else the ``default_lines`` setting (0: none)."""
    return fence.get("lines") or settings["default_lines"]


def _summary(fence, settings):
    text = f"Fence: {', '.join(fence['globs']) or '(any path)'}"
    if _budget(fence, settings):
        text += f" · budget {_budget(fence, settings)} lines"
    return text


def _used(cwd):
    out = _git(cwd, "diff", "--numstat", "HEAD", *GIT_SCOPE)
    if out is None:
        return None
    total = 0
    for line in out.splitlines():
        added, deleted = line.split("\t")[:2]
        if added != "-" and deleted != "-":
            total += int(added) + int(deleted)
    return total


def _status(cwd):
    out = _git(cwd, "status", "--porcelain", "-uall", *GIT_SCOPE)
    return None if out is None else set(out.splitlines())


def _paths(cwd, lines):
    prefix = (_git(cwd, "rev-parse", "--show-prefix") or "").strip()
    paths = []
    for line in lines:
        p = line[3:]
        if " -> " in p:
            p = p.split(" -> ", 1)[1]
        p = p.strip('"')
        if prefix and p.startswith(prefix):
            p = p[len(prefix) :]
        paths.append(p)
    return paths


def _inside(rel, globs, exempt=(".minimal/",)):
    if rel.startswith(tuple(exempt)) or not globs:
        return True
    return any(
        glob_regex(glob).fullmatch(PurePosixPath(rel).name if "/" not in glob else rel) for glob in globs
    )


def _rel(root, raw):
    p = Path(root, raw).resolve()
    try:
        return p.relative_to(root).as_posix()
    except ValueError:
        return str(p)


class FenceWidget:
    """Panel showing the active fence, budget use and blocked paths.

    ``used`` returns the last measured diff size (``None``: not measured or not measurable): a redraw never runs git.
    """

    def __init__(self, settings, used):
        self.settings = settings
        self.used = used

    def render(self, ctx):
        try:
            fence = _fence(_state_file())
        except ValueError:
            return UNREADABLE_PANEL
        if not fence:
            return None
        lines = list(fence["globs"] or ["(any path)"])
        budget = _budget(fence, self.settings)
        if budget:
            used = self.used()
            lines.append(f"budget {'?' if used is None else used}/{budget} lines")
        blocked = fence.get("blocked", [])
        shown = self.settings["blocked_shown"]
        if blocked and shown:
            lines.append(f"blocked {len(blocked)}: {', '.join(blocked[-shown:])}")
        return "\n".join(lines)


def register(minimal):
    global _data_dir
    settings = minimal.declare_settings(DEFAULTS, SCHEMA)
    if not settings["enabled"]:
        return
    settings, problems = check_settings(settings)
    for problem in problems:
        minimal.report_problem(problem)
    guarded = tuple(settings["tools"])
    exempt = tuple(settings["exempt"])
    _data_dir = minimal.data_dir
    mem = {"before": None, "used": None}

    def measure(root):
        """Measure the diff against HEAD (one git run) and keep it for the panel and the status segment."""
        mem["used"] = _used(Path(root))
        return mem["used"]

    def can_change_files(event):
        """Whether the call just finished may have changed files: false for a tool that is ``read_only`` (for this input)."""
        ctx = event["ctx"]
        check = getattr(ctx.tools.get(event["name"]), "read_only", False)
        if callable(check):
            try:
                return not check(event["input"], ctx)
            except Exception:
                return True
        return not check

    def fence_command(args, ctx):
        path = _state_file()
        tokens = shlex.split(args)
        if not tokens:
            fence = _fence(path)
            print(_summary(fence, settings) if fence else f"No fence. {USAGE}")
            return
        if tokens == ["off"]:
            path.unlink(missing_ok=True)
            mem["used"] = None
            print("Fence removed.")
            return
        globs, lines, i = [], None, 0
        while i < len(tokens):
            token = tokens[i]
            if token == "--lines":
                if i + 1 >= len(tokens) or not tokens[i + 1].isdecimal() or int(tokens[i + 1]) < 1:
                    raise ValueError(USAGE)
                lines = int(tokens[i + 1])
                i += 2
                continue
            token = token.removeprefix("./")
            if Path(ctx.cwd, token).is_dir():
                token = token.rstrip("/") + "/**"
            globs.append(token)
            i += 1
        fence = {"globs": globs, "lines": lines, "blocked": []}
        _save(path, fence)
        if _budget(fence, settings):
            measure(ctx.cwd)
        print(_summary(fence, settings))

    minimal.register_command(
        "fence",
        fence_command,
        description="limit edits: /fence <path-or-glob>... [--lines N] | /fence off",
    )

    def guard(event):
        root = Path(event["ctx"].cwd).resolve()
        path = _state_file()
        name = event["name"]
        is_bash = name == "bash"
        raw = event["input"].get("path") if isinstance(event["input"], dict) else None
        if not is_bash and not (name in guarded and isinstance(raw, str)):
            return None
        try:
            fence = _fence(path)
        except ValueError as exc:
            return None if is_bash else {"block": True, "reason": str(exc)}
        if not fence:
            return None
        if is_bash:
            if settings["check_bash"]:
                mem["before"] = _status(root)
            return None
        rel = _rel(root, raw)
        globs = fence["globs"]
        if not _inside(rel, globs, exempt):
            if rel not in fence["blocked"]:
                fence["blocked"].append(rel)
                _save(path, fence)
            return {"block": True, "reason": settings["outside_message"].format(path=rel, globs=", ".join(globs))}
        lines = _budget(fence, settings)
        if lines and not rel.startswith(exempt):
            used = measure(root)
            if used is None:
                return {"block": True, "reason": UNMEASURABLE_MESSAGE.format(lines=lines, cwd=root)}
            if used >= lines:
                return {"block": True, "reason": settings["budget_message"].format(used=used, lines=lines)}
        return None

    def after_call(event):
        root = Path(event["ctx"].cwd).resolve()
        try:
            fence = _fence(_state_file())
        except ValueError:
            fence = None
        if fence and _budget(fence, settings) and can_change_files(event):
            measure(root)  # what the panel and the status segment show until the next call that may change files
        if event["name"] != "bash":
            return None
        before, mem["before"] = mem["before"], None
        if not fence or before is None:
            return None
        after = _status(root)
        if after is None:
            return None
        outside = [p for p in _paths(root, sorted(after - before)) if not _inside(p, fence["globs"], exempt)]
        if not outside:
            return None
        for p in outside:
            if p not in fence["blocked"]:
                fence["blocked"].append(p)
        _save(_state_file(), fence)
        event["output"] += "\n" + settings["bash_message"].format(paths=", ".join(outside))
        return {"output": event["output"]}

    minimal.on("tool_call", guard)
    minimal.on("tool_result", after_call)

    @minimal.on("session_start")
    def first_measure(event):
        try:
            fence = _fence(_state_file())
        except ValueError:
            return
        if fence and _budget(fence, settings):
            measure(event["ctx"].cwd)

    panel = FenceWidget(settings, lambda: mem["used"])
    minimal.register_panel(
        "fence",
        panel.render,
        area=settings["area"],
        order=settings["order"],
        title=settings["title"] or None,
        collapsible=bool(settings["title"]),
    )

    def segment(ctx):
        try:
            fence = _fence(_state_file())
        except ValueError:
            return "fence unreadable"
        if not fence:
            return None
        budget = _budget(fence, settings)
        text = f"fence {', '.join(fence['globs']) or '(any path)'}"
        if budget:
            used = mem["used"]
            text += f" {'?' if used is None else used}/{budget}"
        return text

    if settings["status"]:
        minimal.register_status("fence", segment, settings["status_side"])

    if settings["key"]:

        def show_fence(ctx):
            """Show the active fence."""
            try:
                fence = _fence(_state_file())
            except ValueError as exc:
                ctx.notify(str(exc), "warning")
                return
            ctx.notify(_summary(fence, settings) if fence else f"No fence. {USAGE}")

        try:
            minimal.register_keybinding(settings["key"], show_fence, "show the active scope fence", name="show")
        except ValueError as exc:
            minimal.report_problem(f"extensions.settings.scope_fence.key: {exc}; set it to \"\" for no key (the fence works without it)")
