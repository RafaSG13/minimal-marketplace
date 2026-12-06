"""Sessions: /sessions is a filterable list of this project's saved sessions with a preview, the fork tree and an export.

`/sessions` opens a list (title, date, messages, the session it was forked from) whose side pane shows the first and the
last message of the highlighted session; typing filters the titles and the first message. Enter resumes the session
(`/resume <id>`). The last two rows of the list show the fork tree (how sessions descend from each other) and export the
highlighted session as Markdown; both stay available as `/sessions tree` and `/sessions export [id] [path] [--force]`.
`/sessions --all` lists every project's sessions; `/sessions list` prints minimal's plain list. Nothing is written
except an export you confirm. Settings (`/ext settings sessions`) set the title, the list length, the preview and the date.
"""

from __future__ import annotations

import json
import shlex
from datetime import datetime
from pathlib import Path

from minimal.api import result_text

__version__ = "1.0"
__api__ = "2.4"
__tags__ = ["workflow", "ui"]

USAGE = "usage: /sessions [--all] | list [--all] | tree [--all] | export [id] [path] [--force]"
SUBCOMMANDS = ("list", "tree", "export")
ACTION_TREE = ":tree"
ACTION_EXPORT = ":export"
"""Values of the two action rows; a session id never holds ``:`` so they cannot collide with one."""

DEFAULTS = {
    "enabled": True,
    "title": "Sessions",
    "limit": 200,
    "actions": True,
    "date_format": "%Y-%m-%d %H:%M",
    "label_width": 50,
    "preview_chars": 400,
    "preview_limit": 2000,
}

SCHEMA = {
    "enabled": {"description": "Register /sessions; false leaves minimal's own /sessions in place."},
    "title": {"description": "Heading of the list; ' · this project' or ' · every project' follows."},
    "limit": {"description": "Most recent sessions the list and the fork tree read.", "min": 1, "max": 5000},
    "actions": {"description": "Add the fork tree and export rows at the end of the list (the subcommands stay)."},
    "date_format": {"description": "strftime format of a session's last-written time, in local time."},
    "label_width": {"description": "Columns of a row's title (longer is cut with an ellipsis).", "min": 10, "max": 200},
    "preview_chars": {"description": "Characters of the first and the last message in the preview pane.", "min": 40, "max": 5000},
    "preview_limit": {
        "description": "Sessions with more messages than this show no message preview (reading one parses its whole file).",
        "min": 1,
        "max": 100000,
    },
}


# --- vendored clean ---
def clean(text, width=None):
    """``text`` as one printable line (control characters become spaces), cut with ``…`` beyond ``width``."""
    out = " ".join("".join(ch if ch.isprintable() else " " for ch in str(text)).split())
    return out if width is None or len(out) <= width else out[: max(width - 1, 0)].rstrip() + "…"
# --- end vendored clean ---


def when(timestamp, date_format):
    """``timestamp`` as local time in ``date_format``; ISO minutes if the format is unusable."""
    moment = datetime.fromtimestamp(timestamp)
    try:
        return moment.strftime(date_format)
    except (ValueError, OSError):
        return moment.strftime("%Y-%m-%d %H:%M")


def name_of(info, width=None):
    """What a session is called: its title, else the start of its first message, else ``(no text)``."""
    return clean(info.title or info.preview, width) or "(no text)"


def message_text(message):
    """``(role, text)`` of one message on one line each: its text blocks, else a note of its tool calls or results."""
    content = message.get("content")
    role = message.get("role", "?")
    if isinstance(content, str):
        return role, clean(content)
    if not isinstance(content, list):
        return role, ""
    text = clean(result_text([b for b in content if isinstance(b, dict) and b.get("type") == "text"]))
    if text:
        return role, text
    calls = [b.get("name", "?") for b in content if isinstance(b, dict) and b.get("type") == "tool_use"]
    if calls:
        return role, f"[tool call: {clean(', '.join(map(str, calls)))}]"
    results = [b for b in content if isinstance(b, dict) and b.get("type") == "tool_result"]
    if results:
        return role, f"[tool result] {clean(result_text(results[0].get('content', '')))}"
    return role, ""


def preview_text(info, messages, current, settings):
    """The preview pane of a session: a heading line, then its first user message and its last message."""
    head = [name_of(info), clean(info.id)]
    meta = [when(info.mtime, settings["date_format"]), f"{info.n_messages} messages"]
    if info.parent:
        meta.append(f"fork of {clean(info.parent)}")
    if current:
        meta.append("this session")
    head.append(" · ".join(meta))
    if messages is None:
        return "\n".join([*head, "", f"(more than {settings['preview_limit']} messages: no message preview)"])
    width = settings["preview_chars"]
    first = next((i for i, m in enumerate(messages) if m.get("role") == "user" and message_text(m)[1]), None)
    last = next((i for i in range(len(messages) - 1, -1, -1) if message_text(messages[i])[1]), None)
    lines = list(head)
    if first is None and last is None:
        lines += ["", "(no messages with text)"]
    for label, index in (("First", first), ("Last", last if last != first else None)):
        if index is not None:
            role, text = message_text(messages[index])
            lines += ["", f"{label} · {role}", clean(text, width)]
    return "\n".join(lines)


def fork_tree(infos, current, date_format):
    """The fork tree of ``infos`` as text lines: oldest first, a session under the one it was forked from; a session
    whose parent is not in ``infos`` is a root and says where it came from."""
    ids = {i.id for i in infos}
    children = {}
    roots = []
    for info in sorted(infos, key=lambda i: (i.created or i.mtime, i.id)):
        if info.parent and info.parent in ids and info.parent != info.id:
            children.setdefault(info.parent, []).append(info)
        else:
            roots.append(info)
    seen = set()
    lines = []

    def line(info):
        mark = "● " if info.id == current else ""
        text = f"{mark}{name_of(info, 40)}  {clean(info.id)}  {when(info.mtime, date_format)}  {info.n_messages} msgs"
        if info.parent and info.parent not in ids:
            text += f"  (fork of {clean(info.parent)}, not listed)"
        return text

    def emit(root):
        stack = [(root, "", "", True)]  # not recursive: a chain of compactions can be long
        while stack:
            info, prefix, connector, tail = stack.pop()
            seen.add(info.id)
            lines.append(prefix + connector + line(info))
            kids = [k for k in children.get(info.id, []) if k.id not in seen]
            pad = prefix + ("" if not connector else ("   " if tail else "│  "))
            for n in range(len(kids) - 1, -1, -1):
                last = n == len(kids) - 1
                stack.append((kids[n], pad, "└─ " if last else "├─ ", last))

    for root in roots:
        emit(root)
    # sessions only reachable through a parent loop (a forked from b forked from a) are listed too
    for info in sorted(infos, key=lambda i: (i.created or i.mtime, i.id)):
        if info.id not in seen:
            emit(info)
    return lines


def fenced(text, lang=""):
    """``text`` in a Markdown code fence longer than any run of backticks inside it."""
    ticks = "```"
    while ticks in text:
        ticks += "`"
    return f"{ticks}{lang}\n{text}\n{ticks}"


def markdown(info, messages):
    """The session as Markdown: a heading with its id, then every message under its role."""
    out = [f"# {name_of(info)}", "", f"- Session: `{info.id}`"]
    if info.cwd:
        out.append(f"- Project: `{info.cwd}`")
    out += [f"- Messages: {len(messages)}", ""]
    for message in messages:
        out += [f"## {str(message.get('role', '?')).capitalize()}", ""]
        content = message.get("content")
        blocks = [{"type": "text", "text": content}] if isinstance(content, str) else content
        for block in blocks if isinstance(blocks, list) else []:
            if not isinstance(block, dict):
                continue
            kind = block.get("type")
            if kind == "text" and block.get("text", "").strip():
                out += [block["text"].strip(), ""]
            elif kind == "tool_use":
                args = json.dumps(block.get("input", {}), ensure_ascii=False, indent=2)
                out += [f"**Tool call** `{block.get('name', '?')}`", "", fenced(args, "json"), ""]
            elif kind == "tool_result":
                error = " (error)" if block.get("is_error") else ""
                out += [f"**Tool result**{error}", "", fenced(result_text(block.get("content", "")) or "(no output)"), ""]
            elif kind == "image":
                out += ["[image]", ""]
    return "\n".join(out).rstrip() + "\n"


class Sessions:
    def __init__(self, settings):
        self.settings = settings

    # --- the list ------------------------------------------------------------------

    def rows(self, infos, current, all_projects):
        s = self.settings
        names = {i.id: name_of(i) for i in infos}
        rows = []
        for info in infos:
            label = name_of(info, s["label_width"])
            if info.id == current:
                label = f"● {label}"
            meta = [when(info.mtime, s["date_format"]), f"{info.n_messages} msgs"]
            if info.parent:
                meta.append(f"fork of {clean(names.get(info.parent, info.parent), 30)}")
            if info.locked and info.id != current:
                meta.append("open elsewhere")
            if all_projects and info.cwd:
                meta.append(clean(info.cwd))
            detail = " · ".join(meta)
            if info.preview and (info.title or len(clean(info.preview)) > s["label_width"]):
                detail += f" · {clean(info.preview, 200)}"  # filtered on, though the label shows only the title
            rows.append((info.id, label, detail))
        if s["actions"]:
            rows.append((ACTION_TREE, "» fork tree", ""))
            rows.append((ACTION_EXPORT, "» export the highlighted session", ""))
        return rows

    def browse(self, ctx, all_projects):
        s = self.settings
        scope = "every project" if all_projects else "this project"
        while True:
            infos = ctx.sessions_info(s["limit"], all_projects=all_projects)
            if not infos:
                print("No saved sessions" + ("." if all_projects else " for this project; /sessions --all lists every project's."))
                return
            current = ctx.session_id
            by_id = {i.id: i for i in infos}
            highlighted = []
            cache = {}

            def on_highlight(value, highlighted=highlighted):
                if value not in (ACTION_TREE, ACTION_EXPORT):
                    highlighted[:] = [value]  # the session an export acts on

            def preview(value, by_id=by_id, cache=cache, current=current):
                if value == ACTION_TREE:
                    return "Enter shows how these sessions were forked from each other."
                if value == ACTION_EXPORT:
                    return "Enter writes the session that was highlighted last as Markdown into the project (you confirm first)."
                info = by_id[value]
                if value not in cache:
                    cache[value] = self.preview(ctx, info, current)
                return cache[value]

            choice = ctx.ui.pick(
                f"{s['title']} · {scope}",
                self.rows(infos, current, all_projects),
                preview=preview,
                on_highlight=on_highlight,
            )
            if choice is None:
                print("Cancelled.")
                return
            if choice == ACTION_TREE:
                self.show_tree(ctx, infos)
            elif choice == ACTION_EXPORT:
                self.export_highlighted(ctx, highlighted[0] if highlighted else None)
            else:
                ctx.run_command(f"/resume {choice}")
                return

    def preview(self, ctx, info, current):
        s = self.settings
        if info.n_messages > s["preview_limit"]:
            messages = None
        else:
            try:
                messages = ctx.messages if info.id == ctx.session_id else ctx.read_session(info.id)
            except ValueError as e:
                return "\n".join([name_of(info), clean(info.id), "", f"(cannot read the session: {clean(e)})"])
        return preview_text(info, messages, info.id == current, s)

    # --- the fork tree -------------------------------------------------------------

    def show_tree(self, ctx, infos):
        scope = "fork tree · ● is the current session"
        ctx.ui.overlay("\n".join(fork_tree(infos, ctx.session_id, self.settings["date_format"])), scope)

    def tree(self, ctx, all_projects):
        infos = ctx.sessions_info(self.settings["limit"], all_projects=all_projects)
        if not infos:
            print("No saved sessions to draw a tree of.")
            return
        self.show_tree(ctx, infos)

    # --- export --------------------------------------------------------------------

    def export_highlighted(self, ctx, session_id):
        if session_id is None:
            print("Highlight a session first (the plain terminal cannot): /sessions export <id> [path] writes one.")
            return
        name = f"minimal-session-{session_id}.md"
        if not ctx.ui.ask(f"Export session {session_id} to {Path(ctx.cwd, name)}?"):
            print("Export cancelled.")
            return
        try:
            self.export(ctx, session_id, name, False)
        except ValueError as e:
            print(f"Error: {clean(e)}")

    def export(self, ctx, session_id, name, force):
        """Write ``session_id`` as Markdown to ``name`` (default ``minimal-session-<id>.md``) in the project."""
        name = name or f"minimal-session-{session_id}.md"
        if session_id == ctx.session_id:  # minimal's own /export writes the live conversation
            ctx.run_command(f"/export {shlex.quote(name)}{' --force' if force else ''}")
            return
        try:
            info = ctx.session_info(session_id)
            messages = ctx.read_session(session_id)
        except ValueError:
            raise ValueError(f"no session {clean(session_id)!r}; /sessions --all lists every project's") from None
        if not messages:
            raise ValueError(f"session {session_id} has no messages; there is nothing to export")
        path = Path(ctx.cwd, Path(name).expanduser())
        try:
            with open(path, "w" if force else "x", encoding="utf-8") as f:
                f.write(markdown(info, messages))
        except FileExistsError:
            raise ValueError(
                f"{path} already exists; /sessions export {session_id} {shlex.quote(name)} --force overwrites it"
            ) from None
        except OSError as e:
            raise ValueError(f"cannot write {path}: {e.strerror or e}; choose another path") from None
        print(f"Exported {len(messages)} messages of {session_id} to {path}")

    # --- the command ---------------------------------------------------------------

    def run(self, args, ctx):
        try:
            words = shlex.split(args)
        except ValueError as e:
            raise ValueError(f"{e}; {USAGE}") from None
        all_projects, force = "--all" in words, "--force" in words
        rest = [w for w in words if w not in ("--all", "--force")]
        sub = rest[0] if rest else ""
        if sub not in ("", *SUBCOMMANDS) or (sub == "" and (rest or force)) or (force and sub != "export"):
            raise ValueError(USAGE)
        if sub == "export":
            if all_projects or len(rest) > 3:
                raise ValueError(USAGE)
            self.export(ctx, rest[1] if len(rest) > 1 else ctx.session_id, rest[2] if len(rest) > 2 else None, force)
        elif len(rest) > 1:
            raise ValueError(USAGE)
        elif sub == "list":
            ctx.run_command("/sessions --all" if all_projects else "/sessions", builtin=True)
        elif sub == "tree":
            self.tree(ctx, all_projects)
        else:
            self.browse(ctx, all_projects)


def complete(args, ctx):
    """Completions of the text after ``/sessions ``: the subcommands, then ``--all``."""
    words = args.split(" ")
    if len(words) == 1:
        return [w for w in ("--all", *SUBCOMMANDS) if w.startswith(args)]
    if len(words) == 2 and words[0] in ("list", "tree"):
        return [f"{words[0]} --all"] if "--all".startswith(words[1]) else []
    return []


def register(minimal):
    settings = minimal.declare_settings(DEFAULTS, SCHEMA)
    if not settings["enabled"]:
        return
    sessions = Sessions(settings)
    minimal.register_command(
        "sessions",
        sessions.run,
        "pick a saved session to resume, with a preview: /sessions [--all] | list | tree | export [id] [path]",
        complete=complete,
    )
