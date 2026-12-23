"""Worktrees: the `worktree_task` tool runs a task in a fresh agent inside its own git worktree and branch, and `/worktrees` lists and removes them.

The worktree lives in `<repo>/.minimal/worktrees/<name>` on the branch `minimal/<name>`, created from `HEAD`; the
folder is added to the repository's `info/exclude`, so the main checkout never shows it. The agent works there and,
with the `commit` setting, its changes are committed on that branch. Nothing is merged: you review the branch and
merge it. Install it with `/ext`.
"""

from __future__ import annotations

import os
import re
from datetime import datetime

__version__ = "1.0"
__api__ = "2.6"
__tags__ = ["git", "agents"]

NAME = "worktree_task"
"""The tool's name."""

NAME_PATTERN = re.compile(r"[a-z0-9][a-z0-9-]{0,39}")
"""A worktree name: also the folder and, after ``minimal/``, the branch."""

FOLDER = os.path.join(".minimal", "worktrees")
"""Where the worktrees live, relative to the repository root."""

EXCLUDE_LINE = "/.minimal/worktrees/"
"""The line kept in ``info/exclude`` so the folder never shows as untracked."""

CHILD_ENV = {"GIT_TERMINAL_PROMPT": "0", "PAGER": "cat", "GIT_PAGER": "cat", "NO_COLOR": "1"}
"""Environment added to every git call: no prompts, pager or colour."""

NOTE = (
    "You work in your own git worktree on the branch {branch}, a copy of the project made for this task. "
    "Do not switch branches or touch other worktrees. Your changes are committed on this branch when you finish."
)
"""Appended to the agent's system prompt (``{branch}`` is filled in)."""

DEFAULTS = {"max_turns": 0, "commit": True}

SCHEMA = {
    "max_turns": {
        "description": "Most model requests the task's agent may make; 0 uses the session's agent.max_turns.",
        "min": 0,
    },
    "commit": {"description": "Commit the agent's changes on its branch when it finishes."},
}
"""Description and range of each setting (``/ext settings tools/worktrees``)."""


def git(ctx, *args: str, cwd: str | None = None):
    """Run ``git`` through ``ctx.run_process``; returns its ``ProcessResult``."""
    return ctx.run_process(["git", *args], timeout=120, cwd=cwd, env=CHILD_ENV)


def stderr_of(result) -> str:
    """The last line git wrote on stderr (or stdout), or ``exit N``."""
    lines = (result.stderr.strip() or result.stdout.strip()).splitlines()
    return lines[-1] if lines else f"exit {result.returncode}"


def repo_root(ctx) -> str:
    """The top folder of the repository around ``ctx.cwd``.

    Raises:
        ValueError: if there is none, or git is missing.
    """
    try:
        result = git(ctx, "rev-parse", "--show-toplevel")
    except (OSError, TimeoutError) as error:
        raise ValueError(f"worktree_task needs a git repository; {error}") from error
    if result.returncode != 0:
        raise ValueError(f"worktree_task needs a git repository; {stderr_of(result)}")
    return result.stdout.strip()


def worktree_path(root: str, name: str) -> str:
    return os.path.join(root, FOLDER, name)


def ensure_excluded(ctx, root: str) -> None:
    """Add :data:`EXCLUDE_LINE` to the repository's ``info/exclude`` when it is missing."""
    result = git(ctx, "rev-parse", "--git-common-dir", cwd=root)
    if result.returncode != 0:
        raise ValueError(f"worktree_task: cannot find the git directory: {stderr_of(result)}")
    common = os.path.join(root, result.stdout.strip())
    exclude = os.path.join(common, "info", "exclude")
    existing = ""
    if os.path.isfile(exclude):
        with open(exclude, encoding="utf-8", errors="replace") as handle:
            existing = handle.read()
    if EXCLUDE_LINE in existing.splitlines():
        return
    os.makedirs(os.path.dirname(exclude), exist_ok=True)
    with open(exclude, "a", encoding="utf-8") as handle:
        handle.write(("\n" if existing and not existing.endswith("\n") else "") + EXCLUDE_LINE + "\n")


def listed(ctx, root: str) -> list[tuple[str, str, str]]:
    """``(name, branch, path)`` of the worktrees under ``<root>/.minimal/worktrees/``."""
    result = git(ctx, "worktree", "list", "--porcelain", cwd=root)
    if result.returncode != 0:
        raise ValueError(f"git worktree list failed: {stderr_of(result)}")
    base = os.path.realpath(os.path.join(root, FOLDER))
    found = []
    for block in result.stdout.split("\n\n"):
        path, branch = "", ""
        for line in block.splitlines():
            if line.startswith("worktree "):
                path = line[len("worktree ") :]
            elif line.startswith("branch "):
                branch = line[len("branch ") :].removeprefix("refs/heads/")
        if path and os.path.dirname(os.path.realpath(path)) == base:
            found.append((os.path.basename(path), branch or "(detached)", path))
    return found


def first_line(task: str) -> str:
    """The commit subject for ``task``: its first line, cut to 72 characters."""
    line = next((line.strip() for line in task.splitlines() if line.strip()), "worktree task")
    return line[:72]


def commit_changes(ctx, path: str, task: str) -> tuple[bool, str]:
    """Commit everything in ``path``; ``(committed, problem)`` where ``problem`` is empty unless the commit failed."""
    added = git(ctx, "add", "-A", cwd=path)
    if added.returncode != 0:
        return False, stderr_of(added)
    if git(ctx, "diff", "--cached", "--quiet", cwd=path).returncode != 1:
        return False, ""
    done = git(ctx, "commit", "-m", first_line(task), cwd=path)
    if done.returncode != 0:
        return False, (done.stderr.strip() or done.stdout.strip() or f"exit {done.returncode}")
    return True, ""


def register(minimal):
    settings = minimal.declare_settings(DEFAULTS, SCHEMA)

    @minimal.tool(
        NAME,
        description=(
            "Run a self-contained task in a fresh agent inside its own git worktree, on a new branch minimal/<name> "
            "made from HEAD. The agent sees nothing of this conversation, so the task must say everything it needs. "
            "Its changes are committed on that branch and nothing is merged: the result names the branch, and the "
            "user merges it. Use it for work that should not touch the current checkout, or to try several "
            "approaches side by side."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "task": {"type": "string", "description": "Everything the agent needs to do the task."},
                "name": {
                    "type": "string",
                    "description": "Worktree name: lowercase letters, digits and -, up to 40 characters, starting "
                    "with a letter or digit. Default: the current date and time.",
                },
            },
            "required": ["task"],
        },
        confirm=True,
        subject_key="name",
    )
    def worktree_task(input, ctx):
        task = str(input.get("task", "")).strip()
        if not task:
            raise ValueError("worktree_task: task must be a non-empty string with everything the agent needs")
        name = input.get("name") or datetime.now().strftime("%Y%m%d-%H%M%S")
        if not isinstance(name, str) or not NAME_PATTERN.fullmatch(name):
            raise ValueError("worktree_task: name must be lowercase letters, digits and -, up to 40 characters")
        root = repo_root(ctx)
        path, branch = worktree_path(root, name), f"minimal/{name}"
        branch_ref = git(ctx, "rev-parse", "--verify", "--quiet", f"refs/heads/{branch}", cwd=root)
        if os.path.exists(path) or branch_ref.returncode == 0:
            raise ValueError(f"worktree {name} exists; pick another name or remove it with /worktrees remove {name}")
        ensure_excluded(ctx, root)
        added = git(ctx, "worktree", "add", "-b", branch, path, "HEAD", cwd=root)
        if added.returncode != 0:
            raise ValueError(f"worktree_task: git worktree add failed: {stderr_of(added)}")
        result = ctx.run_agent_result(
            task,
            name=f"worktree {name}",
            cwd=path,
            exclude_tools=[NAME],
            max_turns=settings["max_turns"] or None,
            system_note=NOTE.format(branch=branch),
        )
        committed, problem = False, ""
        if settings["commit"]:
            committed, problem = commit_changes(ctx, path, task)
        lines = [f"status: {result.status}", f"branch: {branch}", f"path: {path}"]
        if committed:
            shown = git(ctx, "show", "--stat", "--format=", "HEAD", cwd=path)
            lines += ["committed:", shown.stdout.rstrip()]
        else:
            if problem:
                lines.append(f"commit failed, changes left uncommitted: {problem}")
            status = git(ctx, "status", "--short", cwd=path)
            lines += ["changes:", status.stdout.rstrip() or "(none)"]
        lines += ["", result.text or result.error or "(the agent said nothing)"]
        if result.error and result.text:
            lines.append(f"error: {result.error}")
        lines += ["", f"Merge: git merge {branch} · Remove: /worktrees remove {name}"]
        return "\n".join(lines)

    def worktrees(args, ctx):
        """List the worktrees of worktree_task, or remove one: /worktrees [remove <name>]"""
        words = args.split()
        try:
            root = repo_root(ctx)
            if not words:
                rows = listed(ctx, root)
                if not rows:
                    return "no worktrees under " + os.path.join(root, FOLDER)
                return "\n".join(f"{name}  {branch}  {path}" for name, branch, path in rows)
            if len(words) != 2 or words[0] != "remove":
                return "usage: /worktrees [remove <name>]"
            name = words[1]
            known = {row[0]: row for row in listed(ctx, root)}
            if name not in known:
                return f"no worktree {name!r}; /worktrees lists them"
            if not ctx.ui.ask(f"Remove worktree {name} and branch minimal/{name}?"):
                return "kept"
            removed = git(ctx, "worktree", "remove", "--force", known[name][2], cwd=root)
            if removed.returncode != 0:
                return f"git worktree remove failed: {stderr_of(removed)}"
            deleted = git(ctx, "branch", "-D", f"minimal/{name}", cwd=root)
            if deleted.returncode != 0:
                return f"removed worktree {name}; git branch -D failed: {stderr_of(deleted)}"
            return f"removed worktree {name} and branch minimal/{name}"
        except ValueError as error:
            return str(error)
        except (OSError, TimeoutError) as error:
            return f"git failed: {error}"

    def complete(args, ctx):
        words = args.split(" ")
        try:
            if len(words) == 1:
                return [w for w in ("remove",) if w.startswith(words[0])]
            if len(words) == 2 and words[0] == "remove":
                return [row[0] for row in listed(ctx, repo_root(ctx)) if row[0].startswith(words[1])]
        except (ValueError, OSError, TimeoutError):
            pass
        return []

    minimal.register_command(
        "worktrees",
        worktrees,
        description="list the git worktrees of worktree_task, or remove one: /worktrees [remove <name>]",
        complete=complete,
    )
