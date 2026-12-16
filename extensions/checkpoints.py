"""Checkpoints: a snapshot of your files before every message you send; /undo and /rewind go back to one.

Inside a git repository, each message you send first records the working tree (tracked files and untracked ones
that are not ignored) as a commit under refs/minimal/checkpoints/<session>/<n>. It is built in a temporary index,
so your index, your branch and HEAD stay as they are. /undo restores the files of the last checkpoint and cuts the
conversation back to before that message; /rewind lists the checkpoints and goes back to the one you pick (/rewind
<n> names one). Files created since the checkpoint are listed and deleted only if you confirm. Before it changes
anything, /undo keeps the state it replaces in refs/minimal/undo/<session>. Outside a git repository both commands
say so and do nothing. This item replaces minimal's own /rewind, which only cuts the conversation.

Checkpoints belong to a session id (a fork or /new starts without any) and are kept per session, newest `keep`.
Clear them all with: git for-each-ref refs/minimal --format='delete %(refname)' | git update-ref --stdin
"""

__version__ = "1.1"
__api__ = "2.4"
__tags__ = ["git", "workflow", "safety"]

import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from typing import NamedTuple

CHECKPOINTS = "refs/minimal/checkpoints"
UNDO = "refs/minimal/undo"
GITLINK = "160000"
LISTED = 20
"""Most created files /undo lists before the confirmation (the confirmation counts them all)."""

SECRET_ENV = ("ANTHROPIC_API_KEY", "OPENAI_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY", "BRAVE_API_KEY")
GIT_ENV = ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR", "GIT_PREFIX")
"""Variables that would point git at another repository or index than the one we mean."""

DEFAULTS = {"enabled": True, "keep": 50, "timeout": 30}
SCHEMA = {
    "enabled": {"description": "Take checkpoints and register /undo and /rewind; false registers nothing."},
    "keep": {
        "description": "Checkpoints kept per session: older ones are deleted as new ones are taken.",
        "min": 1,
        "max": 1000,
    },
    "timeout": {
        "description": "Seconds each git command may take before the checkpoint is skipped or the command fails.",
        "min": 1,
        "max": 600,
    },
}

NOT_A_REPO = "This directory is not inside a git repository, so there are no checkpoints. Nothing was changed."
NO_CHECKPOINT = (
    "No checkpoint in this session yet: one is taken each time you send a message inside a git repository, "
    "and /undo goes back to the last one."
)


# --- vendored clean ---
def clean(text, width=None):
    """``text`` as one printable line (control characters become spaces), cut with ``…`` beyond ``width``."""
    out = " ".join("".join(ch if ch.isprintable() else " " for ch in str(text)).split())
    return out if width is None or len(out) <= width else out[: max(width - 1, 0)].rstrip() + "…"
# --- end vendored clean ---


class GitError(Exception):
    """A git command that failed; ``code`` is its exit status, ``None`` when it did not run or did not finish."""

    def __init__(self, message, code=None):
        super().__init__(message)
        self.code = code


def _git(cwd, *args, env=None, stdin=None, timeout=30):
    """The stdout (text) of ``git <args>`` run in ``cwd``; ``GitError`` if it fails, times out or git is missing.

    ``env`` adds variables (the temporary index). The child gets no secret keys, no prompts, no pager, no hooks of
    the repository's config that run programs (``core.fsmonitor`` off, no signing) and a fixed identity, so it works
    without ``user.name`` and never signs.
    """
    child = {k: v for k, v in os.environ.items() if k not in SECRET_ENV and k not in GIT_ENV}
    child.update(
        GIT_TERMINAL_PROMPT="0",
        GIT_OPTIONAL_LOCKS="0",
        PAGER="cat",
        GIT_PAGER="cat",
        NO_COLOR="1",
        GIT_AUTHOR_NAME="minimal checkpoints",
        GIT_AUTHOR_EMAIL="checkpoints@minimal.invalid",
        GIT_COMMITTER_NAME="minimal checkpoints",
        GIT_COMMITTER_EMAIL="checkpoints@minimal.invalid",
    )
    child.update(env or {})
    argv = ["git", "-c", "core.fsmonitor=false", "-c", "commit.gpgsign=false", *args]
    try:
        result = subprocess.run(
            argv,
            cwd=cwd,
            capture_output=True,
            timeout=timeout,
            input=None if stdin is None else stdin.encode("utf-8", "surrogateescape"),
            stdin=None if stdin is not None else subprocess.DEVNULL,
            env=child,
        )
    except FileNotFoundError:
        raise GitError("git is not installed or not on PATH; install it to use checkpoints") from None
    except subprocess.TimeoutExpired:
        raise GitError(
            f"git {args[0]} did not finish in {timeout}s; raise extensions.settings.checkpoints.timeout "
            "or move large untracked folders into .gitignore"
        ) from None
    except OSError as e:
        raise GitError(f"could not run git: {e}") from None
    if result.returncode:
        detail = result.stderr.decode("utf-8", "replace").strip() or f"exit status {result.returncode}"
        raise GitError(f"git {args[0]} failed: {detail}", result.returncode)
    return result.stdout.decode("utf-8", "surrogateescape")


class Checkpoint(NamedTuple):
    n: int
    commit: str
    tree: str
    at: int
    """How many messages the session had then: the index of the message that started the turn."""
    prompt: str
    time: int


class Changes(NamedTuple):
    restore: list
    """Paths the checkpoint has and the working tree lacks or changed."""
    created: list
    """Paths the working tree has and the checkpoint lacks."""


def _part(session):
    """``session`` as one valid ref component."""
    part = re.sub(r"[^A-Za-z0-9._-]", "_", str(session)).strip(".") or "session"
    return part.replace("..", "_").removesuffix(".lock") or "session"


class Repo:
    """The git repository around a folder: snapshots of its working tree and the checkpoint refs."""

    def __init__(self, top, index, timeout):
        self.top = top
        self.index = index
        self.timeout = timeout

    @classmethod
    def find(cls, cwd, timeout):
        """The repository ``cwd`` is in, or ``None`` outside one (or in a bare one); ``GitError`` if git is missing."""
        try:
            out = _git(cwd, "rev-parse", "--show-toplevel", "--git-path", "index", timeout=timeout)
        except GitError as e:
            if e.code is None:
                raise
            return None
        lines = out.splitlines()
        if len(lines) < 2:
            return None
        return cls(lines[0], os.path.join(cwd, lines[1]), timeout)

    def git(self, *args, **kw):
        return _git(self.top, *args, timeout=self.timeout, **kw)

    def _temp_index(self):
        """A folder with a copy of the user's index (so unchanged files are not hashed again, and tracked files stay
        tracked); returns ``(folder, env)``. ``copy2`` keeps the index's mtime, which git compares with each entry's
        to catch same-second edits (racy git)."""
        folder = tempfile.mkdtemp(prefix="minimal-checkpoint-")
        index = os.path.join(folder, "index")
        try:
            shutil.copy2(self.index, index)
        except OSError:
            pass  # no index yet (a new repository): start empty
        return folder, {"GIT_INDEX_FILE": index}

    def snapshot(self):
        """The tree of the working tree now: tracked files and untracked ones that are not ignored."""
        folder, env = self._temp_index()
        try:
            self.git("add", "-A", "--", ".", env=env)
            return self.git("write-tree", env=env).strip()
        finally:
            shutil.rmtree(folder, ignore_errors=True)

    def commit(self, tree, subject, body=""):
        args = ["commit-tree", tree, "-m", subject]
        if body:
            args += ["-m", body]
        return self.git(*args).strip()

    def checkpoints(self, session):
        """The session's checkpoints, oldest first."""
        prefix = f"{CHECKPOINTS}/{_part(session)}/"
        out = self.git(
            "for-each-ref", "--format=%(refname)%1f%(objectname)%1f%(tree)%1f%(contents:body)%1e", prefix
        )
        found = []
        for record in out.split("\x1e"):
            fields = record.strip("\n").split("\x1f")
            if len(fields) != 4 or not fields[0].startswith(prefix):
                continue
            try:
                n = int(fields[0][len(prefix):])
                meta = json.loads(fields[3])
                at, prompt, taken = int(meta["at"]), str(meta["prompt"]), int(meta["time"])
                found.append(Checkpoint(n, fields[1], fields[2], at, prompt, taken))
            except (ValueError, KeyError, TypeError):
                continue  # not one of ours
        return sorted(found)

    def take(self, session, at, text, keep):
        """Record the working tree as the next checkpoint of ``session``; older ones beyond ``keep`` are deleted."""
        existing = self.checkpoints(session)
        n = max((cp.n for cp in existing), default=0) + 1
        now = int(time.time())
        meta = {"at": at, "prompt": clean(text, 200), "time": now, "session": str(session)}
        commit = self.commit(self.snapshot(), f"minimal checkpoint {n}", json.dumps(meta))
        self.git("update-ref", f"{CHECKPOINTS}/{_part(session)}/{n}", commit)
        stale = [cp.n for cp in existing][: max(len(existing) + 1 - keep, 0)]
        self.delete(session, stale)
        return n

    def delete(self, session, numbers):
        if numbers:
            lines = "".join(f"delete {CHECKPOINTS}/{_part(session)}/{n}\n" for n in numbers)
            self.git("update-ref", "--stdin", stdin=lines)

    def changes(self, current, target):
        """What going from tree ``current`` to tree ``target`` does to the files. Submodules are left alone."""
        out = self.git("diff-tree", "-r", "-z", "--no-renames", "--no-ext-diff", current, target)
        parts = out.split("\0")
        restore, created = [], []
        for i in range(0, len(parts) - 1, 2):
            fields = parts[i].lstrip(":").split()
            path = parts[i + 1]
            if len(fields) < 5 or GITLINK in fields[:2]:
                continue
            (created if fields[4][0] == "D" else restore).append(path)
        return Changes(restore, created)

    def restore_files(self, tree, paths):
        """Write ``paths`` as they are in ``tree`` into the working tree (the user's index is not touched)."""
        folder, env = self._temp_index()
        try:
            self.git("read-tree", tree, env=env)
            self.git("checkout-index", "-f", "-z", "--stdin", env=env, stdin="".join(p + "\0" for p in paths))
        finally:
            shutil.rmtree(folder, ignore_errors=True)

    def delete_files(self, paths):
        """Delete ``paths`` (relative to the top) and the folders that this empties; returns ``(deleted, problems)``."""
        top = os.path.realpath(self.top)
        deleted, problems = 0, []
        for path in paths:
            full = os.path.join(top, path)
            parent = os.path.realpath(os.path.dirname(full))
            if os.path.commonpath([top, parent]) != top:
                problems.append(f"{clean(path)}: outside the repository")
                continue
            try:
                if os.path.islink(full) or os.path.isfile(full):
                    os.unlink(full)
                    deleted += 1
                elif os.path.lexists(full):
                    problems.append(f"{clean(path)}: no longer a file")
                    continue
                while parent != top:
                    os.rmdir(parent)
                    parent = os.path.dirname(parent)
            except OSError as e:
                if os.path.lexists(full):
                    problems.append(f"{clean(path)}: {clean(e.strerror or e)}")
        return deleted, problems


class Checkpoints:
    def __init__(self, settings):
        self.settings = settings
        self.warned = set()

    def repo(self, ctx):
        return Repo.find(ctx.cwd, self.settings["timeout"])

    def warn(self, ctx, text):
        """Tell the user once per distinct problem: a checkpoint that cannot be taken must not stop the turn."""
        if text not in self.warned:
            self.warned.add(text)
            ctx.notify(f"checkpoints: {clean(text)}; this message has no checkpoint", "warning")

    def on_turn_start(self, event):
        ctx = event["ctx"]
        try:
            repo = self.repo(ctx)
            if repo is not None:
                repo.take(ctx.session_id, len(ctx.messages), event.get("text") or "", self.settings["keep"])
        except GitError as e:
            self.warn(ctx, str(e))

    # --- commands -------------------------------------------------------------------

    def valid(self, ctx, repo):
        """The session's checkpoints that still match its messages (older ones are what a compaction or an earlier
        cut left behind), oldest first."""
        messages = ctx.messages
        return [
            cp
            for cp in repo.checkpoints(ctx.session_id)
            if cp.at <= len(messages) and (cp.at == len(messages) or messages[cp.at].get("role") == "user")
        ]

    def undo(self, args, ctx):
        if args:
            raise ValueError("usage: /undo (goes back to the last checkpoint; /rewind picks an older one)")
        repo = self._repo_or_say(ctx)
        if repo is None:
            return
        found = self.valid(ctx, repo)
        if not found:
            print(NO_CHECKPOINT)
            return
        self.go_back(ctx, repo, found[-1])

    def rewind(self, args, ctx):
        word = args.strip()
        if word and not word.isdigit():
            raise ValueError("usage: /rewind [n] (no number: pick a checkpoint from the list)")
        repo = self._repo_or_say(ctx)
        if repo is None:
            return
        found = self.valid(ctx, repo)
        if not found:
            print(NO_CHECKPOINT)
            return
        by_number = {cp.n: cp for cp in found}
        if word:
            target = by_number.get(int(word))
            if target is None:
                numbers = ", ".join(str(n) for n in by_number)
                raise ValueError(f"no checkpoint {word} in this session; /rewind lists {numbers}")
        else:
            total = len(ctx.messages)
            rows = [
                (
                    str(cp.n),
                    f"#{cp.n}  {time.strftime('%H:%M', time.localtime(cp.time))}  {cp.prompt[:60] or '(no text)'}",
                    f"drops {total - cp.at} messages",
                )
                for cp in reversed(found)
            ]

            def preview(value):
                cp = by_number[int(value)]
                taken = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(cp.time))
                return (
                    f"Checkpoint {cp.n}, taken {taken}\n"
                    f"before your message:\n{cp.prompt or '(no text)'}\n\n"
                    f"Going back drops {total - cp.at} messages and restores the files as they were then."
                )

            choice = ctx.ui.pick("Rewind to a checkpoint", rows, preview=preview)
            if choice is None:
                print("Cancelled; nothing was changed.")
                return
            target = by_number[int(choice)]
        self.go_back(ctx, repo, target)

    def _repo_or_say(self, ctx):
        try:
            repo = self.repo(ctx)
        except GitError as e:
            print(clean(e))
            return None
        if repo is None:
            print(NOT_A_REPO)
        return repo

    def go_back(self, ctx, repo, cp):
        """Restore the files of ``cp`` (deleting the files created since only if the user confirms), cut the
        conversation to before its message and forget the checkpoints from it on."""
        dropped = len(ctx.messages) - cp.at
        current = repo.snapshot()
        changes = repo.changes(current, cp.tree)
        if not (changes.restore or changes.created or dropped):
            print(f"Nothing to undo: the files and the conversation are as they were at checkpoint {cp.n}.")
            return
        delete = []
        if changes.created:
            shown = [f"  {clean(p, 100)}" for p in changes.created[:LISTED]]
            if len(changes.created) > LISTED:
                shown.append(f"  ... and {len(changes.created) - LISTED} more")
            print(f"Files created since checkpoint {cp.n}:\n" + "\n".join(shown))
            count = len(changes.created)
            if ctx.ui.ask(f"Delete the {count} file{'s' if count != 1 else ''} created since checkpoint {cp.n}?"):
                delete = changes.created
            else:
                print("Those files were kept.")
        saved = None
        if changes.restore or delete:
            saved = f"{UNDO}/{_part(ctx.session_id)}"
            kept = repo.commit(current, f"minimal: files before going back to checkpoint {cp.n}")
            repo.git("update-ref", saved, kept)
        deleted, problems = repo.delete_files(delete)
        if changes.restore:
            repo.restore_files(cp.tree, changes.restore)
        done = f"Restored {len(changes.restore)} file(s)" + (f", deleted {deleted}" if delete else "")
        lines = [f"{done} from checkpoint {cp.n}."]
        lines += [f"Could not delete {p}" for p in problems]
        if saved:
            lines.append(f"The files as they were before are kept in {saved} (git diff {saved} shows the difference).")
        print("\n".join(lines))
        try:
            ctx.truncate(cp.at)
        except ValueError as e:
            raise ValueError(f"the files are restored but the conversation was not cut: {e}") from None
        repo.delete(ctx.session_id, [c.n for c in repo.checkpoints(ctx.session_id) if c.n >= cp.n])
        print(f"The conversation is back before your message: {cp.prompt or '(no text)'} ({dropped} messages dropped).")


def register(minimal):
    settings = minimal.declare_settings(DEFAULTS, SCHEMA)
    if not settings["enabled"]:
        return
    checkpoints = Checkpoints(settings)
    minimal.on("turn_start", checkpoints.on_turn_start)
    minimal.register_command(
        "undo", checkpoints.undo, description="restore the files and the conversation to before your last message"
    )
    minimal.register_command("rewind", checkpoints.rewind, description="go back to a checkpoint: /rewind [n]")
