"""Changes: files read, edited and written this session with +/−, the turn's diff, and files other tools changed; `/diff` opens it all."""

from __future__ import annotations

import difflib
import functools
import os
import queue
import threading
import unicodedata
from pathlib import Path

from minimal.api import WIDGET_AREAS

__version__ = "1.0"
__api__ = "2.4"
__tags__ = ["context", "git", "ui"]

DEFAULT_GLYPHS = {
    "added": "A",
    "modified": "M",
    "deleted": "D",
    "read": "R",
    "bar": "█",
    "bar_empty": "·",
    "minus": "−",
}
"""Marker letters (a file created, modified, deleted, only read), the diff-bar cell, its empty filler and the minus sign."""

MARKER_STYLES = {"A": "success", "M": "warning", "D": "error", "R": "muted"}
MARKER_GLYPHS = {"A": "added", "M": "modified", "D": "deleted", "R": "read"}

DEFAULTS = {
    "enabled": True,
    "title": "CHANGES",
    "area": "sidebar",
    "order": 0,
    "rows": 12,
    "name_width": 14,
    "counts_width": 8,
    "bar_width": 5,
    "show_reads": True,
    "sort": "recent",
    "glyphs": DEFAULT_GLYPHS,
    "git_changes": True,
    "max_file_bytes": 200_000,
    "max_hunks": 6,
    "max_lines": 24,
    "context": 2,
    "tools": ["edit", "write"],
}

SCHEMA = {
    "enabled": {"description": "Show the panel and /diff; false registers nothing."},
    "title": {"description": "Heading above the panel (empty: no heading)."},
    "area": {"description": "Where the panel goes by default (/ui move changes it).", "enum": list(WIDGET_AREAS)},
    "order": {"description": "Position among the panels of the area (lower first)."},
    "rows": {"description": "Most files listed.", "min": 1, "max": 200},
    "name_width": {"description": "Columns for a file name; longer names lose their start.", "min": 6, "max": 120},
    "counts_width": {"description": "Columns for '+added -removed' so the bars line up.", "min": 0, "max": 30},
    "bar_width": {"description": "Cells of the added/removed bar (0: no bar).", "min": 0, "max": 30},
    "show_reads": {"description": "List files that were only read, not changed."},
    "sort": {"description": "Row order: most recently touched or biggest change first.", "enum": ["recent", "size"]},
    "glyphs": {
        "description": "Glyphs by key: added, modified, deleted, read (marker letters), bar, bar_empty, minus. "
        "Keys you leave out keep their default."
    },
    "git_changes": {
        "description": "At the end of a turn that ran a tool able to change files (bash, fs_*, git_*...), list the "
        "files git reports as changed since the turn began, next to those edit and write changed."
    },
    "max_file_bytes": {"description": "Largest file diffed; bigger ones are listed, not diffed.", "min": 1},
    "max_hunks": {
        "description": "Hunks of the turn's diff shown in the panel (the latest ones; 0: none); /diff shows all.",
        "min": 0,
        "max": 100,
    },
    "max_lines": {"description": "Diff lines shown in the panel in all; /diff shows all.", "min": 1, "max": 500},
    "context": {"description": "Unchanged lines around each change.", "min": 0, "max": 20},
    "tools": {"description": "Names of the tools whose file changes are diffed (each takes a 'path' input)."},
}

BINARY_PROBE = 8192
"""How many leading bytes are checked for a NUL byte, which marks a file as binary."""

MISSING = ("missing", "")
"""Snapshot of a file that does not exist."""


# --- pure helpers -------------------------------------------------------------


def merge_glyphs(user: dict) -> dict[str, str]:
    """The default glyphs with the user's non-empty string overrides; ``ValueError`` for an unknown key or value."""
    glyphs = dict(DEFAULT_GLYPHS)
    for key, value in user.items():
        if key not in DEFAULT_GLYPHS:
            raise ValueError(f"glyphs: unknown key {key!r} (known: {', '.join(DEFAULT_GLYPHS)})")
        if not isinstance(value, str) or not value or not value.isprintable():
            raise ValueError(f"glyphs.{key} must be a short printable string")
        glyphs[key] = value
    return glyphs


def one_line(text: object) -> str:
    """``text`` as one printable line: control characters (escape sequences, newlines) become spaces."""
    return " ".join("".join(ch if ch.isprintable() else " " for ch in str(text)).split())


def clean(text: str) -> str:
    """``text`` with control characters (and line/paragraph separators) shown as ``\\xNN``/``\\uNNNN``; tabs as spaces."""
    out = []
    for ch in text:
        if ch == "\t":
            out.append("    ")
        elif unicodedata.category(ch) in ("Cc", "Zl", "Zp"):
            out.append(f"\\x{ord(ch):02x}" if ord(ch) < 0x100 else f"\\u{ord(ch):04x}")
        else:
            out.append(ch)
    return "".join(out)


def snapshot(path: Path, max_bytes: int) -> tuple[str, str]:
    """``(kind, text)`` of the file now: ``text`` for readable text (bytes that are not UTF-8 become U+FFFD),
    ``missing`` when absent, ``binary`` (a NUL in the first bytes), ``large`` (over ``max_bytes``) or ``unreadable``."""
    try:
        if path.stat().st_size > max_bytes:
            return ("large", "")
        data = path.read_bytes()
    except FileNotFoundError:
        return MISSING
    except OSError:  # a directory, a permission error, a device...
        return ("unreadable", "")
    if b"\0" in data[:BINARY_PROBE]:
        return ("binary", "")
    return ("text", data.decode("utf-8", errors="replace"))


def split_hunks(lines: list[str]) -> list[list[str]]:
    """Group unified-diff body lines (no ``---``/``+++`` headers) into hunks, each starting at its ``@@`` line."""
    hunks: list[list[str]] = []
    for line in lines:
        if line.startswith("@@"):
            hunks.append([line])
        elif hunks:
            hunks[-1].append(line)
    return hunks


def _lines(text: str) -> list[str]:
    """``text`` split on ``\\n`` only (other separators stay inside their line)."""
    lines = text.split("\n")
    if lines[-1] == "":
        lines.pop()
    return lines


def make_change(before: tuple[str, str], after: tuple[str, str], context: int = 2) -> dict | None:
    """What changing a file from snapshot ``before`` to ``after`` did, or None if nothing visible changed.

    The result has ``status`` (``new``, ``deleted``, ``modified`` or ``skipped``), ``note`` (why a file was
    not diffed, else ``""``), ``hunks`` (lists of unified-diff lines) and the ``added``/``removed`` counts.
    """
    (kind_a, old), (kind_b, new) = before, after
    if kind_a == kind_b == "missing":
        return None
    for kind in (kind_a, kind_b):
        if kind not in ("text", "missing"):
            note = {"binary": "binary file", "large": "file too large", "unreadable": "unreadable"}[kind]
            return {"status": "skipped", "note": note, "hunks": [], "added": 0, "removed": 0}
    status = "new" if kind_a == "missing" else "deleted" if kind_b == "missing" else "modified"
    if status == "modified" and old == new:
        return None
    body = list(difflib.unified_diff(_lines(old), _lines(new), "a", "b", n=max(0, context), lineterm=""))[2:]
    hunks = split_hunks(body)
    added = sum(1 for h in hunks for line in h[1:] if line.startswith("+"))
    removed = sum(1 for h in hunks for line in h[1:] if line.startswith("-"))
    return {"status": status, "note": "", "hunks": hunks, "added": added, "removed": removed}


def display_name(path: Path, cwd: Path) -> str:
    """``path`` relative to ``cwd`` when under it, else absolute."""
    try:
        return path.relative_to(cwd).as_posix()
    except ValueError:
        return str(path)


def _header(name: str, change: dict) -> list:
    """The name row of a file in the diff section (a note for a file that was not diffed), as pieces."""
    status, note = change["status"], change["note"]
    tag = {"new": " (new)", "deleted": " (deleted)", "skipped": f" ({note}, not diffed)"}.get(status, "")
    return [(clean(name), "bold"), (tag, "dim")]


def _line(text: str) -> tuple[str, str]:
    style = "success" if text.startswith("+") else "error" if text.startswith("-") else "dim"
    return clean(text), style


def diff_lines(changes: list[tuple[str, dict]], max_hunks: int, max_lines: int) -> list:
    """Styled lines for ``(name, change)`` pairs, oldest first: the last ``max_hunks`` hunks of all of them (added
    ``success``, removed ``error``, context ``dim``), each file under its name row, at most ``max_lines`` lines in
    all, with a note when something is left out. A file that was not diffed keeps its row with the reason."""
    if max_hunks <= 0:
        return []
    positions = [(i, j) for i, (_, change) in enumerate(changes) for j in range(len(change["hunks"]))]
    keep = set(positions[-max_hunks:])
    lines: list = []
    for i, (name, change) in enumerate(changes):
        shown = [j for j in range(len(change["hunks"])) if (i, j) in keep]
        if not shown and change["status"] != "skipped":
            continue
        lines.append(_header(name, change))
        for j in shown:
            lines.extend(_line(text) for text in change["hunks"][j])
    hidden = len(positions) - len(keep)
    if len(lines) > max_lines:
        extra = len(lines) - max(1, max_lines)
        lines = lines[: max(1, max_lines)]
        lines.append((f"… {extra} more lines, /diff shows all", "dim"))
    elif hidden:
        lines.append((f"… {hidden} earlier hunks, /diff shows all", "dim"))
    return lines


def full_diff(changes: list[tuple[str, dict]], others: list[tuple[str, str]] = ()) -> list:
    """The whole unified diff of ``(name, change)`` pairs as styled lines, control characters escaped, then the
    ``(marker, name)`` files other tools changed (they have no snapshot to diff against)."""
    out: list = []
    for name, change in changes:
        label = clean(name)
        if change["status"] == "skipped":
            out.append((f"# {label}: {change['note']}, not diffed", "dim"))
            continue
        out.append((f"--- {'/dev/null' if change['status'] == 'new' else 'a/' + label}", "bold"))
        out.append((f"+++ {'/dev/null' if change['status'] == 'deleted' else 'b/' + label}", "bold"))
        out.extend(_line(line) for hunk in change["hunks"] for line in hunk)
    if others:
        if out:
            out.append("")
        out.append(("Changed by other tools (no diff here, see git diff):", "dim"))
        out.extend([(f"{marker} ", MARKER_STYLES[marker]), clean(name)] for marker, name in others)
    return out


def _diff_bar(added: int, removed: int, cells: int, glyphs: dict[str, str]) -> list:
    """``cells`` blocks split between added (green) and removed (red) lines, as pieces."""
    if cells <= 0:
        return []
    total = added + removed
    if not total:
        return [(glyphs["bar_empty"] * cells, "dim")]
    plus = round(cells * added / total)
    return [(glyphs["bar"] * plus, "diff_added"), (glyphs["bar"] * (cells - plus), "diff_removed")]


def _join(cwd: str, path: str) -> str:
    """``path`` made absolute against ``cwd`` and normalised, with no filesystem access."""
    return os.path.normpath(os.path.join(cwd, path))


def _name(path: str, cwd: str, home: str, width: int) -> str:
    """``path`` relative to ``cwd`` when under it, else absolute with ``~`` for home; cut to ``width``."""
    if path == cwd or path.startswith(cwd.rstrip(os.sep) + os.sep):
        name = os.path.relpath(path, cwd)
    elif home and path.startswith(home.rstrip(os.sep) + os.sep):
        name = "~" + path[len(home.rstrip(os.sep)) :]
    else:
        name = path
    name = one_line(name)
    return name if len(name) <= width else "…" + name[-(width - 1) :]


def repo_root(cwd: str) -> str:
    """The folder holding ``.git`` at or above ``cwd`` (``cwd`` itself outside a repository). ``GitInfo.files`` paths
    are relative to it."""
    folder = os.path.abspath(cwd)
    while True:
        if os.path.exists(os.path.join(folder, ".git")):
            return folder
        parent = os.path.dirname(folder)
        if parent == folder:
            return os.path.abspath(cwd)
        folder = parent


def git_marker(code: str) -> str:
    """The marker letter of a git status ``code``: ``D`` deleted, ``A`` added or untracked, else ``M``."""
    if "D" in code:
        return "D"
    return "A" if code == "??" or "A" in code else "M"


@functools.lru_cache(maxsize=512)
def _edit_counts(old: str, new: str) -> tuple[int, int]:
    """``(added, removed)`` line counts of replacing ``old`` with ``new``."""
    added = removed = 0
    matcher = difflib.SequenceMatcher(None, old.splitlines(), new.splitlines(), autojunk=False)
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag in ("delete", "replace"):
            removed += i2 - i1
        if tag in ("insert", "replace"):
            added += j2 - j1
    return added, removed


def _files(messages: list[dict], cwd: str, live: dict[str, bool]) -> dict[str, dict]:
    """Stats per normalised path of every successful read/edit/write; ``live`` maps call ids to ``is_error``."""
    errors: dict[str, bool] = {}
    for message in messages:
        if message.get("role") == "user" and isinstance(message.get("content"), list):
            for block in message["content"]:
                if isinstance(block, dict) and block.get("type") == "tool_result":
                    errors[block.get("tool_use_id")] = bool(block.get("is_error"))
    errors.update(live)
    files: dict[str, dict] = {}
    for index, message in enumerate(messages):
        if message.get("role") != "assistant" or not isinstance(message.get("content"), list):
            continue
        for block in message["content"]:
            if not isinstance(block, dict):
                continue
            name, inp = block.get("name"), block.get("input") or {}
            if block.get("type") != "tool_use" or name not in ("read", "edit", "write"):
                continue
            if errors.get(block.get("id"), True) or not isinstance(inp.get("path"), str):
                continue
            stats = files.setdefault(
                _join(cwd, inp["path"]),
                {"first": name, "reads": 0, "edits": 0, "writes": 0, "added": 0, "removed": 0, "last": 0},
            )
            stats["last"] = index
            if name == "read":
                stats["reads"] += 1
            elif name == "edit":
                stats["edits"] += 1
                # One replacement (old_string/new_string) or, since minimal 0.5, several (edits).
                replacements = inp["edits"] if isinstance(inp.get("edits"), list) else [inp]
                for e in replacements:
                    if isinstance(e, dict):
                        added, removed = _edit_counts(str(e.get("old_string", "")), str(e.get("new_string", "")))
                        stats["added"] += added
                        stats["removed"] += removed
            else:
                stats["writes"] += 1
                stats["added"] += len(str(inp.get("content", "")).splitlines())
    return files


def _marker(stats: dict) -> str:
    """``A`` created by a write, ``M`` edited or rewritten after a read, ``R`` only read. A file only read that a
    git status reported changed has the marker of that change (``stats["git"]``)."""
    if stats["edits"] or (stats["writes"] and stats["first"] != "write"):
        return "M"
    if stats["writes"]:
        return "A"
    return git_marker(stats["git"]) if stats.get("git") else "R"


# --- bookkeeping --------------------------------------------------------------


class Turn:
    """Per-turn record: each touched file's first snapshot and its latest change, in order of first touch.

    The snapshots are read on the agent thread (they must bracket the tool call), but the diffing runs on a worker
    thread that asks the UI to redraw when a change is ready, so an edit is never held up by ``difflib``."""

    def __init__(self, settings) -> None:
        self.settings = settings
        self.tools = tuple(settings["tools"])
        self.lock = threading.Lock()
        self.jobs: queue.Queue = queue.Queue()
        self.thread: threading.Thread | None = None
        self.generation = 0
        self.version = 0
        self.reset()

    def reset(self, *_args) -> None:
        with self.lock:
            self.generation += 1
            self.version += 1
            self.before: dict[Path, tuple[str, str]] = {}
            self.changes: dict[Path, dict] = {}
            self.cwd = Path(".")

    def _path(self, event) -> Path | None:
        if event.get("name") not in self.tools:
            return None
        raw = (event.get("input") or {}).get("path")
        if not isinstance(raw, str) or not raw:
            return None
        cwd = Path(event["ctx"].cwd)
        try:
            return Path(cwd, raw).resolve()
        except (OSError, RuntimeError, ValueError):
            return None

    def on_call(self, event) -> None:
        """Snapshot the file before the call (the first time this turn); never blocks the call."""
        try:
            path = self._path(event)
            if path is None:
                return
            with self.lock:
                if path in self.before:
                    return
            snap = snapshot(path, self.settings["max_file_bytes"])
            with self.lock:
                self.before.setdefault(path, snap)
                self.cwd = Path(event["ctx"].cwd).resolve()
        except Exception:  # an observer must not break the call
            return

    def on_result(self, event) -> None:
        """Snapshot the file now and hand the comparison with its first snapshot of the turn to the worker."""
        try:
            path = self._path(event)
            if path is None:
                return
            with self.lock:
                before = self.before.get(path)
                generation = self.generation
            if before is None:
                return
            after = snapshot(path, self.settings["max_file_bytes"])
            self._submit((generation, path, before, after, event["ctx"]))
        except Exception:
            return

    def _submit(self, job) -> None:
        with self.lock:
            if self.thread is None:
                self.thread = threading.Thread(target=self._work, name="changes", daemon=True)
                self.thread.start()
        self.jobs.put(job)

    def _work(self) -> None:
        while True:
            job = self.jobs.get()
            try:
                if job is None:
                    return
                generation, path, before, after, ctx = job
                change = make_change(before, after, self.settings["context"])
                with self.lock:
                    if generation != self.generation:
                        continue
                    if change is None:
                        self.changes.pop(path, None)
                    else:
                        self.changes[path] = change
                    self.version += 1
                ctx.invalidate()
            except Exception:
                pass
            finally:
                self.jobs.task_done()

    def flush(self) -> None:
        """Wait until every submitted comparison is done."""
        self.jobs.join()

    def dispose(self) -> None:
        """Stop the worker thread (before a reload and on exit)."""
        with self.lock:
            thread, self.thread = self.thread, None
        if thread is not None:
            self.jobs.put(None)
            thread.join(timeout=2)

    def named(self) -> list[tuple[str, dict]]:
        with self.lock:
            return [(display_name(p, self.cwd), c) for p, c in self.changes.items()]


def can_change_files(ctx, name: str, tool_input: dict) -> bool:
    """Whether the call may change files: not ``read``, not a tool that says it is read-only (for this input)."""
    if name == "read":
        return False
    tool = ctx.tools.get(name)
    if tool is None:
        return True
    read_only = tool.read_only
    if callable(read_only):
        try:
            read_only = read_only(tool_input, ctx)
        except Exception:  # the scheduler counts a failing check as not read-only
            return True
    return not read_only


class Changes:
    """The panel and /diff: the session's files with a change marker and added/removed lines, the turn's diff and
    the files git saw change under other tools, cached per state of the transcript."""

    def __init__(self, settings, turn: Turn) -> None:
        self.settings = settings
        self.turn = turn
        self.glyphs = merge_glyphs(settings["glyphs"])
        self.lock = threading.Lock()
        self.errors: dict[str, bool] = {}
        self.version = 0
        self.turn_no = 0
        self.baseline: dict[str, str] | None = None
        self.watching = False
        self.external: dict[str, dict] = {}
        self._key: tuple | None = None
        self._lines: list | None = None

    # -- events ----------------------------------------------------------------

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

    def _take_baseline(self, ctx) -> None:
        """The files git lists now, if its first poll has ended and none was taken this turn."""
        with self.lock:
            if self.baseline is not None:
                return
        info = ctx.git()
        if info is not None:
            with self.lock:
                self.baseline = {path: code for code, path in info.files}

    def turn_start(self, event) -> None:
        self.turn.reset()
        with self.lock:
            self.turn_no += 1
            self.baseline = None
            self.watching = False
            self.version += 1
        if self.settings["git_changes"]:
            self._take_baseline(event["ctx"])

    def session_switch(self, event) -> None:
        self.turn.reset()
        with self.lock:
            self.baseline = None
            self.watching = False
            self.external.clear()
            self.version += 1

    def on_call(self, event) -> None:
        """Note a call that may change files; the git state before it is the baseline of the turn."""
        if not self.settings["git_changes"] or event.get("name") in self.turn.tools:
            return
        try:
            ctx = event["ctx"]
            if not can_change_files(ctx, event["name"], event.get("input") or {}):
                return
            with self.lock:
                self.watching = True
            self._take_baseline(ctx)
        except Exception:  # an observer must not break the call
            return

    def turn_end(self, event) -> None:
        """Ask for a fresh git state; the poller redraws the panel when it has it."""
        if not event["nested"] and self.watching:
            event["ctx"].git_refresh()

    # -- files other tools changed -----------------------------------------------

    def _update_external(self, ctx) -> None:
        """Record the files git lists differently from the turn's baseline (kept for the session)."""
        with self.lock:
            baseline = self.baseline
            if not (self.settings["git_changes"] and self.watching and baseline is not None):
                return
        info = ctx.git()
        if info is None:
            return
        root = repo_root(ctx.cwd or ".")
        with self.lock:
            for code, path in info.files:
                if baseline.get(path) == code:
                    continue
                full = _join(root, path)
                known = self.external.get(full)
                if known is None or known["code"] != code:
                    self.external[full] = {"code": code, "turn": self.turn_no, "order": len(self.external)}
                    self.version += 1

    def others_this_turn(self, cwd: str) -> list[tuple[str, str]]:
        """``(marker, name)`` of the files other tools changed in the current turn."""
        cwd = os.path.abspath(cwd or ".")
        with self.lock:
            found = sorted((e["order"], p, e["code"]) for p, e in self.external.items() if e["turn"] == self.turn_no)
        return [(git_marker(code), display_name(Path(path), Path(cwd))) for _, path, code in found]

    # -- drawing -----------------------------------------------------------------

    def render(self, ctx):
        self._update_external(ctx)
        messages = ctx.messages
        key = (
            id(messages),
            len(messages),
            id(messages[0]) if messages else 0,
            id(messages[-1]) if messages else 0,
            ctx.cwd,
            self.version,
            self.turn.version,
        )
        if key != self._key:
            self._lines = self._build(ctx)
            self._key = key
        return self._lines

    def _file_rows(self, ctx) -> list:
        s = self.settings
        cwd = os.path.abspath(ctx.cwd or ".")
        files = _files(ctx.messages, cwd, self.errors)
        with self.lock:
            external = sorted(self.external.items(), key=lambda item: item[1]["order"])
        last = len(ctx.messages)
        for path, entry in external:
            stats = files.get(path)
            if stats is None:
                stats = files[path] = {"first": "git", "reads": 0, "edits": 0, "writes": 0, "added": 0, "removed": 0}
            if _marker(stats) == "R":  # a file edit/write changed keeps its own counts
                stats["git"] = entry["code"]
                stats["last"] = last + entry["order"]
        if not s["show_reads"]:
            files = {path: stats for path, stats in files.items() if _marker(stats) != "R"}
        if not files:
            return []
        minus = self.glyphs["minus"]
        total_added = sum(stats["added"] for stats in files.values())
        total_removed = sum(stats["removed"] for stats in files.values())
        lines = [[(f"{len(files)} · +{total_added} {minus}{total_removed}", "dim")]]
        if s["sort"] == "size":
            order = lambda item: (item[1]["added"] + item[1]["removed"], item[1]["last"])  # noqa: E731
        else:
            order = lambda item: item[1]["last"]  # noqa: E731
        home = os.path.expanduser("~")
        for path, stats in sorted(files.items(), key=order, reverse=True)[: s["rows"]]:
            marker = _marker(stats)
            glyph = self.glyphs[MARKER_GLYPHS[marker]]
            row = [(glyph, MARKER_STYLES[marker]), f" {_name(path, cwd, home, s['name_width']).ljust(s['name_width'])} "]
            if stats.get("git"):
                row.append(("by a tool", "dim"))
            elif marker == "R":
                row.append((f"read ×{stats['reads']}", "dim"))
            else:
                counts = f"+{stats['added']} {minus}{stats['removed']}"
                row += [
                    (f"+{stats['added']}", "diff_added"),
                    " ",
                    (f"{minus}{stats['removed']}", "diff_removed"),
                    " " * max(1, s["counts_width"] + 1 - len(counts)),
                    *_diff_bar(stats["added"], stats["removed"], s["bar_width"], self.glyphs),
                ]
            lines.append(row)
        return lines

    def _build(self, ctx):
        lines = self._file_rows(ctx)
        diff = diff_lines(self.turn.named(), self.settings["max_hunks"], self.settings["max_lines"])
        if diff:
            lines = [*lines, ("this turn", "dim"), *diff]
        return lines or None

    def command(self, args, ctx) -> None:
        """``/diff``: the turn's whole diff, and the files other tools changed, in an overlay."""
        self.turn.flush()
        self._update_external(ctx)
        changes = self.turn.named()
        others = self.others_this_turn(ctx.cwd)
        if not changes and not others:
            print("No files were changed this turn.")
            return
        ctx.ui.overlay(full_diff(changes, others), "Diff")


def register(minimal):
    settings = minimal.declare_settings(DEFAULTS, SCHEMA)
    if not settings["enabled"]:
        return
    tools = settings["tools"]
    if not tools or not all(isinstance(tool, str) and tool for tool in tools):
        raise ValueError("tools must be a non-empty list of tool names")
    turn = Turn(settings)
    panel = Changes(settings, turn)
    minimal.on("turn_start", panel.turn_start)
    minimal.on("session_switch", panel.session_switch)
    minimal.on("tool_call", turn.on_call)
    minimal.on("tool_call", panel.on_call)
    minimal.on("tool_result", turn.on_result)
    minimal.on("turn_end", panel.turn_end)
    minimal.on_dispose(turn.dispose)
    minimal.register_panel(
        "changes",
        panel.render,
        area=settings["area"],
        live=panel.live,
        order=settings["order"],
        title=settings["title"] or None,
        collapsible=True,
    )
    minimal.register_command("diff", panel.command, description="show the full diff of the files changed this turn")
