"""Transcript minimap: one coloured cell per message of the conversation; click a cell to scroll to it."""

import re

from minimal.api import WIDGET_AREAS
from textual.content import Content
from textual.widgets import Static

__version__ = "2.0"
__api__ = "2.4"
__tags__ = ["ui"]

DEFAULT_COLORS = {
    "user": "$accent",
    "assistant": "$foreground",
    "tool_ok": "$success",
    "tool_error": "$error",
    "tool_pending": "$warning",
    "tool": "$dim",
    "error": "$error",
    "output": "$muted",
    "other": "$dim",
}
"""Colour of each kind of message: a ``$theme_variable`` or ``#rrggbb``. ``error`` and ``output`` are no longer drawn (the map
follows the messages, not the blocks) but stay valid so saved settings still load."""

DEFAULTS = {
    "enabled": True,
    "title": "MAP",
    "area": "sidebar",
    "order": 0,
    "cols": 15,
    "glyph": "■",
    "max_rows": 0,
    "colors": DEFAULT_COLORS,
}

SCHEMA = {
    "enabled": {"description": "Show the minimap; false registers nothing."},
    "title": {"description": "Heading above the map (empty: no heading)."},
    "area": {"description": "Where the map goes by default (/ui move changes it).", "enum": list(WIDGET_AREAS)},
    "order": {"description": "Position among the widgets of the area (lower first)."},
    "cols": {"description": "Cells per row; each cell is two columns wide.", "min": 1, "max": 40},
    "glyph": {"description": "One character drawn for each block."},
    "max_rows": {"description": "Most rows drawn, the newest messages (0: no limit, the map grows with the session).", "min": 0},
    "colors": {
        "description": "Colour by message kind: user, assistant, tool_ok, tool_error, tool_pending, tool, error, "
        "output, other. Each is $theme_variable or #rrggbb; missing kinds keep the default."
    },
}

_COLOR = re.compile(r"^(?:\$[A-Za-z][\w-]*|#[0-9A-Fa-f]{6})$")


def merge_colors(user: dict) -> dict[str, str]:
    """The default colours with the user's overrides; ``ValueError`` for an unknown kind or a bad colour."""
    colors = dict(DEFAULT_COLORS)
    for kind, value in user.items():
        if kind not in DEFAULT_COLORS:
            raise ValueError(f"colors: unknown kind {kind!r} (known: {', '.join(DEFAULT_COLORS)})")
        if not isinstance(value, str) or not _COLOR.match(value):
            raise ValueError(f"colors.{kind}: {value!r} is not $theme_variable or #rrggbb")
        colors[kind] = value
    return colors


def kind(message: dict, last: bool = False) -> str:
    """The kind of a message: a user's text, an assistant's reply, or a turn of tool calls.

    A message of tool results is ``tool_error`` if any failed, else ``tool_ok``; an assistant message with calls and no
    text is ``tool``, or ``tool_pending`` while it is the last message (the calls have no results yet).
    """
    content = message.get("content")
    parts = [p for p in content if isinstance(p, dict)] if isinstance(content, list) else []
    role = message.get("role")
    if role == "user":
        results = [p for p in parts if p.get("type") == "tool_result"]
        if results:
            return "tool_error" if any(p.get("is_error") for p in results) else "tool_ok"
        return "user"
    if role == "assistant":
        if any(p.get("type") == "tool_use" for p in parts) and not any(p.get("type") == "text" and p.get("text") for p in parts):
            return "tool_pending" if last else "tool"
        return "assistant"
    return "other"


def check(settings) -> None:
    """``ValueError`` unless the ``colors`` and ``glyph`` settings are usable (reported when the extension loads)."""
    merge_colors(settings["colors"])
    glyph = settings["glyph"]
    if len(glyph) != 1 or not glyph.isprintable() or glyph.isspace():
        raise ValueError("glyph must be one printable character")


class TranscriptMinimap(Static):
    DEFAULT_CSS = "TranscriptMinimap { padding: 0 1; margin-bottom: 1; height: auto; }"

    def __init__(self, settings):
        super().__init__()
        self.settings = settings
        self.kind_colors = merge_colors(settings["colors"])
        self.cell = settings["glyph"] + " "
        self.display = False
        self.ctx = None
        self._count = 0
        self._kinds: list[str] | None = None
        self._first = 0

    def refresh_state(self, ctx):
        self._draw(ctx)

    def refresh_live(self, ctx, event):
        self._draw(ctx)

    def _draw(self, ctx):
        self.ctx = ctx
        messages = list(ctx.messages)
        if not messages:
            self._kinds = None
            self._count = 0
            self.display = False
            return
        kinds = [kind(m, i == len(messages) - 1) for i, m in enumerate(messages)]
        if kinds == self._kinds:
            return
        self._kinds = kinds
        self._count = len(kinds)
        cols = self.settings["cols"]
        rows = self.settings["max_rows"]
        # With a row limit, the first message drawn starts a row, so the cells keep their columns as the session grows.
        self._first = -(-max(0, len(kinds) - rows * cols) // cols) * cols if rows else 0
        shown = kinds[self._first :]
        lines = [Content.assemble((f"{len(kinds)} messages", "$dim"))]
        for start in range(0, len(shown), cols):
            lines.append(Content.assemble(*((self.cell, self.kind_colors[k]) for k in shown[start : start + cols])))
        self.update(Content("\n").join(lines))
        self.display = True

    def on_click(self, event):
        off = event.get_content_offset(self)
        if off is None or off.y == 0 or self.ctx is None:
            return
        i = self._first + (off.y - 1) * self.settings["cols"] + off.x // len(self.cell)
        if 0 <= i < self._count:
            self.ctx.transcript.scroll_to(i)


def register(minimal):
    settings = minimal.declare_settings(DEFAULTS, SCHEMA)
    if not settings["enabled"]:
        return
    check(settings)
    minimal.register_widget(
        "transcript_minimap",
        lambda ctx: TranscriptMinimap(settings),
        area=settings["area"],
        order=settings["order"],
        title=settings["title"] or None,
        collapsible=True,
    )
