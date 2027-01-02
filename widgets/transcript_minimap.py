"""Transcript minimap: one coloured cell per message of the conversation; click a cell to scroll to it."""

import re

from minimal.api import WIDGET_AREAS, ui

__version__ = "2.1"
__api__ = "3"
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
    "order": {"description": "Position among the panels of the area (lower first)."},
    "cols": {"description": "Cells per row; each cell takes two columns.", "min": 1, "max": 40},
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


def cells(messages: list[dict], settings, colors: dict[str, str]) -> tuple[int, list[tuple[str, str]]]:
    """``(first, cells)``: a styled glyph per message from the message number ``first`` on."""
    cols, rows = settings["cols"], settings["max_rows"]
    # With a row limit, the first message drawn starts a row, so the cells keep their columns as the session grows.
    first = -(-max(0, len(messages) - rows * cols) // cols) * cols if rows else 0
    last = len(messages) - 1
    return first, [(settings["glyph"], colors[kind(m, i == last)]) for i, m in enumerate(messages[first:], first)]


def register(minimal):
    settings = minimal.declare_settings(DEFAULTS, SCHEMA)
    if not settings["enabled"]:
        return
    check(settings)
    colors = merge_colors(settings["colors"])

    def draw(ctx):
        messages = list(ctx.messages)
        if not messages:
            return None
        first, drawn = cells(messages, settings, colors)
        grid = ui.grid(drawn, settings["cols"], lambda ctx, index: ctx.transcript.scroll_to(first + index))
        return ui.column((f"{len(messages)} messages", "dim"), grid)

    minimal.register_panel(
        "transcript_minimap",
        draw,
        area=settings["area"],
        order=settings["order"],
        title=settings["title"] or None,
        collapsible=True,
    )
