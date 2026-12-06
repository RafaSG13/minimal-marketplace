"""Worklog: a `plan` checklist and a `note` backlog of loose ends in one panel, kept per project.

The model keeps its plan up to date with the plan tool and records what it could not verify, noticed or left
undone with the note tool; /worklog (alias /ends) shows the plan and lets you close the finished loose ends.
State lives in the extension's project folder, written atomically. Settings (`/ext settings worklog`) set the
panel, glyphs, styles, limits and the texts the model and the review dialog show.
"""

__version__ = "1.1"
__api__ = "2.4"
__tags__ = ["workflow", "ui"]

import contextlib
import json
import os
import re
import tempfile
import threading
from datetime import datetime, timezone
from pathlib import Path

from minimal.api import WIDGET_AREAS, theme

STATE_FILE = "state.json"
STATUSES = ("pending", "active", "done")
KINDS = ("unverified", "noticed", "followup")

DEFAULT_GLYPHS = {
    "done": theme.SUCCESS,
    "active": "◐",
    "pending": "○",
    "bar_empty": "░",
    "unverified": "?",
    "noticed": "!",
    "followup": "→",
}
"""Marks of a done, active and pending step, the empty part of the progress bar, and the three kinds of loose end."""

DEFAULT_STYLES = {
    "heading": "bold muted",
    "done": "dim",
    "done_mark": "success",
    "active": "bold accent",
    "pending": "muted",
    "bar": "success",
    "end": "foreground",
}
"""Style of the section headings, of a done step's text and mark, of the active and pending steps, of the filled
progress bar and of a loose end."""

PLAN_DESCRIPTION = (
    "Show the user your plan as a checklist. Pass the full list of steps every time, "
    "each with a status: pending, active or done."
)
NOTE_DESCRIPTION = (
    "Record a loose end in the user's backlog: something you could not verify (unverified), "
    "a problem you noticed but were not asked to fix (noticed), or work that remains (followup). "
    "One call per item; still mention it in your answer."
)
PROMPT_HINT = (
    "For tasks with three or more steps, call the plan tool with the full list of steps first, "
    "and again with the whole updated list whenever a step changes status; keep at most one step active."
)
PROMPT_NOTE = (
    "Whenever you tell the user that you could not verify something, that you noticed an unrelated "
    "problem, or that work remains, also record it with the note tool."
)
DIALOG_TITLE = "Loose ends · tick the ones that are done"

DEFAULTS = {
    "enabled": True,
    "title": "WORKLOG",
    "area": "sidebar",
    "order": 0,
    "plan_title": "Plan",
    "ends_title": "Loose ends",
    "max_steps": 20,
    "bar_width": 24,
    "step_width": 32,
    "rows": 8,
    "text_width": 32,
    "max_text": 0,
    "glyphs": DEFAULT_GLYPHS,
    "styles": DEFAULT_STYLES,
    "plan_description": PLAN_DESCRIPTION,
    "tool_description": NOTE_DESCRIPTION,
    "prompt_hint": True,
    "prompt_note": PROMPT_NOTE,
    "dialog_title": DIALOG_TITLE,
}

SCHEMA = {
    "enabled": {"description": "Register the plan and note tools, /worklog, /ends and the panel; false registers nothing."},
    "title": {"description": "Heading above the panel (empty: no heading)."},
    "area": {"description": "Where the panel goes by default (/ui move changes it).", "enum": list(WIDGET_AREAS)},
    "order": {"description": "Position among the panels of the area (lower first)."},
    "plan_title": {"description": "Heading of the plan section, followed by the done count."},
    "ends_title": {"description": "Heading of the loose ends section, followed by the open count."},
    "max_steps": {"description": "Most steps a plan may have; the model is told when it sends more.", "min": 1, "max": 100},
    "bar_width": {"description": "Cells of the progress bar (0: no bar).", "min": 0, "max": 80},
    "step_width": {"description": "Columns of a step's text; longer steps are cut with an ellipsis.", "min": 8, "max": 200},
    "rows": {"description": "Newest open loose ends the panel lists.", "min": 1, "max": 100},
    "text_width": {"description": "Columns of each loose end row (glyph and text; longer is cut).", "min": 8, "max": 120},
    "max_text": {
        "description": "Longest note text the tool accepts; a longer one is refused so the model shortens it (0: no limit).",
        "min": 0,
        "max": 10000,
    },
    "glyphs": {
        "description": "Glyphs by key: done, active, pending (step marks), bar_empty, and unverified, noticed, followup "
        "(loose end kinds). Missing keys keep the default."
    },
    "styles": {
        "description": "Styles by key: heading, done (text), done_mark, active, pending, bar, end (a loose end). Names, "
        "$theme_var or #rrggbb, space-separated, e.g. 'bold $accent'."
    },
    "plan_description": {"description": "What the model reads about the plan tool."},
    "tool_description": {"description": "What the model reads about the note tool."},
    "prompt_hint": {"description": "Add a sentence about the plan tool to the system prompt (costs a few tokens)."},
    "prompt_note": {"description": "Paragraph about the note tool added to the system prompt (empty: none)."},
    "dialog_title": {"description": "Title of the /worklog review dialog."},
}

_STYLE_TOKEN = re.compile(
    r"^(?:\$[A-Za-z][\w-]*|#[0-9A-Fa-f]{6}|bold|italic|underline|reverse|foreground|accent|secondary|success|warning"
    r"|error|muted|dim|diff_added|diff_removed)$"
)


# --- vendored clean ---
def clean(text, width=None):
    """``text`` as one printable line (control characters become spaces), cut with ``…`` beyond ``width``."""
    out = " ".join("".join(ch if ch.isprintable() else " " for ch in str(text)).split())
    return out if width is None or len(out) <= width else out[: max(width - 1, 0)].rstrip() + "…"
# --- end vendored clean ---


def _valid_glyph(value):
    return bool(value) and value.isprintable()


def _valid_style(value):
    return bool(value.split()) and all(_STYLE_TOKEN.match(token) for token in value.split())


def merge(kind, defaults, user, check, expected):
    """``(merged, problems)``: ``defaults`` with the user's string overrides that pass ``check``, and one text per key
    or value that is ignored (its key keeps the default)."""
    merged, problems = dict(defaults), []
    where = f"extensions.settings.worklog.{kind}"
    for key, value in user.items():
        if key not in defaults:
            problems.append(f"{where} has unknown key {key!r} (known: {', '.join(defaults)}); ignored")
        elif not isinstance(value, str) or not check(value):
            problems.append(f"{where}.{key} must be {expected}; the default {defaults[key]!r} is used")
        else:
            merged[key] = value
    return merged, problems


def _schema(max_steps):
    return {
        "type": "object",
        "properties": {
            "steps": {
                "type": "array",
                "maxItems": max_steps,
                "items": {
                    "type": "object",
                    "properties": {
                        "text": {"type": "string"},
                        "status": {"type": "string", "enum": list(STATUSES)},
                    },
                    "required": ["text", "status"],
                },
            }
        },
        "required": ["steps"],
    }


def _bar(fraction, width, color, empty):
    """A gauge of ``width`` cells, filled to ``fraction`` with eighth-cell precision."""
    fraction = max(0.0, min(1.0, fraction))
    eighths = round(fraction * width * 8)
    full, part = divmod(eighths, 8)
    filled = "█" * full + ("▏▎▍▌▋▊▉"[part - 1] if part and full < width else "")
    return [(filled, color), (empty * (width - len(filled)), "dim")]


def _validate(steps, max_steps):
    """Raise ``ValueError`` unless ``steps`` is a list of 1..``max_steps`` valid step dicts."""
    if not isinstance(steps, list) or not 1 <= len(steps) <= max_steps:
        raise ValueError(f"steps must be a list of 1-{max_steps} items")
    for step in steps:
        if not isinstance(step, dict):
            raise ValueError("each step must be an object with text and status")
        if not isinstance(step.get("text"), str) or not step["text"].strip():
            raise ValueError("each step needs a non-empty text")
        if step.get("status") not in STATUSES:
            raise ValueError(f"step status must be one of {', '.join(STATUSES)}")


def _load(path):
    """The state at ``path``: a dict, empty when the file is missing or unreadable."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _save(path, data):
    """Write ``data`` to ``path`` through a temporary file in the same folder and ``os.replace``, so a reader (or a
    crash) never sees half a file."""
    fd, temp = tempfile.mkstemp(dir=path.parent, prefix=f"{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(data, handle, indent=2)
        os.replace(temp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(temp)
        raise


class Store:
    """The project's worklog file. ``folder()`` is asked on first use only: ``minimal.data_dir`` creates the folder,
    and ``register`` must not write anything."""

    def __init__(self, folder):
        self._folder = folder
        self._path = None
        self._lock = threading.Lock()
        self._seen = None
        self._state = {}

    @property
    def path(self):
        if self._path is None:
            self._path = Path(self._folder()) / STATE_FILE
        return self._path

    def read(self):
        """The current state; do not modify it. Parsed again only when the file changed."""
        try:
            info = self.path.stat()
        except OSError:
            return {}
        seen = (info.st_ino, info.st_mtime_ns, info.st_size)
        if seen != self._seen:
            self._state, self._seen = _load(self.path), seen
        return self._state

    def update(self, change):
        """Load the state, let ``change(state)`` modify it and save it atomically; returns what ``change`` returned."""
        with self._lock:
            state = _load(self.path)
            result = change(state)
            _save(self.path, state)
            self._seen = None
            return result


def _items(state):
    items = state.get("items")
    return items if isinstance(items, list) else []


def _plan(state, session, max_steps):
    """The steps stored by ``session``'s last plan call, or ``None`` when it made none (or the file is damaged)."""
    plan = state.get("plan")
    if not isinstance(plan, dict) or plan.get("session") != session:
        return None
    steps = plan.get("steps")
    try:
        _validate(steps, max_steps)
    except ValueError:
        return None
    return steps


class Worklog:
    def __init__(self, settings, store, glyphs, styles):
        self.settings = settings
        self.store = store
        self.glyphs = glyphs
        self.styles = styles

    def plan(self, input, ctx):
        steps = input.get("steps")
        _validate(steps, self.settings["max_steps"])
        kept = [{"text": step["text"], "status": step["status"]} for step in steps]
        self.store.update(lambda state: state.__setitem__("plan", {"session": ctx.session_id, "steps": kept}))
        done = sum(step["status"] == "done" for step in kept)
        return f"Plan updated: {done}/{len(kept)} done"

    def note(self, input, ctx):
        kind, text, path = input.get("kind"), input.get("text"), input.get("path")
        if kind not in KINDS:
            raise ValueError(f"kind must be one of: {', '.join(KINDS)}")
        if not isinstance(text, str) or not text.strip():
            raise ValueError("text must be a non-empty string")
        max_text = self.settings["max_text"]
        if max_text and len(text.strip()) > max_text:
            raise ValueError(f"text is {len(text.strip())} characters; keep it under {max_text} and call note again")
        if path is not None and not isinstance(path, str):
            raise ValueError("path must be a string")

        def add(state):
            items = state.setdefault("items", [])
            new_id = max((i["id"] for i in items), default=0) + 1
            items.append(
                {
                    "id": new_id,
                    "kind": kind,
                    "text": text.strip(),
                    "path": path or None,
                    "session": ctx.session_id,
                    "at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                    "done": False,
                }
            )
            return new_id

        return f"Noted #{self.store.update(add)}"

    def render(self, ctx):
        state = self.store.read()
        steps = _plan(state, ctx.session_id, self.settings["max_steps"])
        open_items = [i for i in _items(state) if not i.get("done")]
        if steps is None and not open_items:
            return None
        lines = []
        if steps is not None:
            lines.extend(self._plan_lines(steps))
        if open_items:
            if lines:
                lines.append("")
            lines.extend(self._end_lines(open_items))
        return lines

    def _plan_lines(self, steps):
        s, styles, glyphs = self.settings, self.styles, self.glyphs
        done = sum(step["status"] == "done" for step in steps)
        lines = [[(s["plan_title"], styles["heading"]), (f" {done}/{len(steps)}", "dim")]]
        if s["bar_width"]:
            lines.append(_bar(done / len(steps), s["bar_width"], styles["bar"], glyphs["bar_empty"]))
        for step in steps:
            status = step["status"]
            text = clean(step["text"], s["step_width"])
            if status == "done":
                lines.append([(glyphs["done"], styles["done_mark"]), " ", (text, styles["done"])])
            else:
                lines.append([(f"{glyphs[status]} {text}", styles[status])])
        return lines

    def _end_lines(self, open_items):
        s = self.settings
        lines = [[(s["ends_title"], self.styles["heading"]), (f" ({len(open_items)})", "dim")]]
        for item in sorted(open_items, key=lambda i: i["id"], reverse=True)[: s["rows"]]:
            glyph = self.glyphs.get(item["kind"], "?")
            lines.append([(clean(f"{glyph} {item['text']}", s["text_width"]), self.styles["end"])])
        return lines

    def review(self, args, ctx):
        """/worklog: print the plan, then let the user tick the loose ends that are done."""
        state = self.store.read()
        steps = _plan(state, ctx.session_id, self.settings["max_steps"])
        if steps is not None:
            done = sum(step["status"] == "done" for step in steps)
            print(f"{self.settings['plan_title']} ({done}/{len(steps)} done)")
            for step in steps:
                print(f"  {self.glyphs[step['status']]} {clean(step['text'])}")
        open_items = [i for i in _items(state) if not i.get("done")]
        if not open_items:
            print("No loose ends.")
            return
        options = [
            (str(i["id"]), f"[{i['kind']}] {clean(i['text'])}" + (f" ({clean(i['path'])})" if i.get("path") else ""), False)
            for i in open_items
        ]
        ticked = ctx.ui.choose_many(self.settings["dialog_title"], options)
        if ticked is None:
            print("Cancelled.")
            return

        def close(state):
            closed = 0
            for item in _items(state):
                if str(item.get("id")) in ticked and not item.get("done"):
                    item["done"] = True
                    closed += 1
            return closed

        print(f"Closed {self.store.update(close)} loose end(s).")


def register(minimal):
    settings = minimal.declare_settings(DEFAULTS, SCHEMA)
    if not settings["enabled"]:
        return
    glyphs, problems = merge("glyphs", DEFAULT_GLYPHS, settings["glyphs"], _valid_glyph, "a short printable string")
    styles, more = merge("styles", DEFAULT_STYLES, settings["styles"], _valid_style, "space-separated style names")
    for problem in problems + more:
        minimal.report_problem(problem)
    worklog = Worklog(settings, Store(minimal.data_dir), glyphs, styles)
    minimal.register_tool(
        name="plan",
        description=settings["plan_description"],
        input_schema=_schema(settings["max_steps"]),
        run=worklog.plan,
        confirm=False,
        read_only=True,
    )
    minimal.register_tool(
        name="note",
        description=settings["tool_description"],
        input_schema={
            "type": "object",
            "properties": {
                "kind": {"type": "string", "enum": list(KINDS)},
                "text": {"type": "string"},
                "path": {"type": "string"},
            },
            "required": ["kind", "text"],
        },
        run=worklog.note,
        confirm=False,
    )
    if settings["prompt_hint"]:
        minimal.append_system_prompt(PROMPT_HINT)
    if settings["prompt_note"]:
        minimal.append_system_prompt(settings["prompt_note"])
    minimal.register_panel(
        "worklog",
        worklog.render,
        area=settings["area"],
        order=settings["order"],
        title=settings["title"] or None,
        collapsible=True,
    )
    minimal.register_command("worklog", worklog.review, description="show the plan and close the finished loose ends")
    minimal.register_command("ends", worklog.review, description="alias of /worklog")
