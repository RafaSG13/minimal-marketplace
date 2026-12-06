"""Status line kit: choose extra status-line segments (title, turns, usage), their order and side.

The title is the session's ``/title`` name, else the start of its first message (``ctx.session_info()``).

minimal's own status line has the model, folder, branch, session and context tokens, so the kit no longer draws them.
Settings gone with them: the segments ``model``, ``cwd``, ``branch``, ``session`` and ``tokens`` (a saved list naming
one is a load error that says so), ``cwd_folders``, ``tokens_percent``, the labels ``session`` and ``tokens``, the
glyphs ``branch``, ``dirty`` and ``home`` and the styles of those segments.
"""

from __future__ import annotations

from minimal.api import styled_line

__version__ = "3.0"
__api__ = "2.4"
__tags__ = ["ui"]

SEGMENTS = ("title", "turns", "usage")
"""Every segment a ``segments_left`` / ``segments_right`` entry may name; they are drawn in the order listed."""

CORE_SEGMENTS = ("model", "cwd", "branch", "session", "tokens", "cost")
"""Segment names of earlier versions, which minimal's own status line (or another item) covers now."""

LABELS = {"turn": "turn", "turns": "turns"}
"""Words in segments (``turn`` and ``turns`` follow the number); ``labels`` overrides them."""

GLYPHS = {"up": "↑", "down": "↓", "ellipsis": "…"}
"""Marks in segments; ``glyphs`` overrides them."""

STYLES = {"title": "foreground", "turns": "muted", "usage": "muted", "separator": "dim"}
"""Style of each segment and of the separator; ``styles`` overrides them."""

DEFAULTS = {
    "enabled": True,
    "segments_left": ["title", "turns", "usage"],
    "segments_right": [],
    "separator": "·",
    "order": 0,
    "title_width": 32,
    "labels": {},
    "glyphs": {},
    "styles": {},
}

SCHEMA = {
    "enabled": {"description": "Show the segments; false registers nothing."},
    "segments_left": {
        "description": "Segments on the left of the status line, in order: " + ", ".join(SEGMENTS) + "; empty for none."
    },
    "segments_right": {"description": "Segments on the right of the status line, same names; empty for none."},
    "separator": {"description": "Text between the segments of a side."},
    "order": {"description": "Position among the status line's other segments of the same side, lower first."},
    "title_width": {"description": "Columns of the session title.", "min": 4, "max": 200},
    "labels": {"description": "Override a word: " + ", ".join(LABELS) + ", e.g. {\"turns\": \"msgs\"}."},
    "glyphs": {"description": "Override a mark: " + ", ".join(GLYPHS) + ", e.g. {\"up\": \"in\", \"down\": \"out\"}."},
    "styles": {"description": "Override a style: " + ", ".join(STYLES) + ", e.g. {\"title\": \"bold $secondary\"}."},
}
"""Description, enum and range of each setting (``/ext settings widgets/statusline_kit``)."""


def clean(text: object) -> str:
    """``text`` as one printable line: control characters (escape sequences, newlines) become spaces."""
    return " ".join("".join(ch if ch.isprintable() else " " for ch in str(text)).split())


def clip(text: str, width: int, ellipsis: str = "…") -> str:
    """``text`` cut to ``width`` columns with a trailing ``ellipsis``."""
    return text if len(text) <= width else text[: max(1, width - len(ellipsis))].rstrip() + ellipsis


def select(names: list) -> tuple[list[str], list[str]]:
    """``(known, unknown)`` from the configured ``names``: known ones deduplicated in the order given."""
    known: list[str] = []
    unknown: list[str] = []
    for name in names:
        label = str(name)
        if label in SEGMENTS:
            if label not in known:
                known.append(label)
        elif label not in unknown:
            unknown.append(label)
    return known, unknown


def merged(name: str, given: dict, defaults: dict, problems: list[str], style: bool = False) -> dict:
    """``defaults`` with the entries of ``given`` laid over them; each bad entry is added to ``problems``."""
    result = dict(defaults)
    for key, value in given.items():
        if key not in defaults:
            problems.append(f"'{name}' has no entry {key!r} (known: {', '.join(defaults)})")
        elif not isinstance(value, str):
            problems.append(f"'{name}.{key}' must be text, not {value!r}")
        elif style:
            try:
                styled_line((" ", value))
            except ValueError as error:
                problems.append(f"'{name}.{key}': {error}")
            else:
                result[key] = value
        else:
            result[key] = value
    return result


def configure(settings) -> dict:
    """The settings as a plain dict with ``labels``, ``glyphs`` and ``styles`` laid over their defaults and
    ``left`` / ``right`` the selected segment names.

    Raises:
        ValueError: ``statusline_kit settings: …`` with one sentence per problem and its fix.
    """
    problems: list[str] = []
    config = dict(settings)
    config["labels"] = merged("labels", settings["labels"], LABELS, problems)
    config["glyphs"] = merged("glyphs", settings["glyphs"], GLYPHS, problems)
    config["styles"] = merged("styles", settings["styles"], STYLES, problems, style=True)
    for side in ("left", "right"):
        known, unknown = select(settings[f"segments_{side}"])
        for old in [n for n in unknown if n in CORE_SEGMENTS]:
            unknown.remove(old)
            problems.append(
                f"'segments_{side}' lists {old!r}, which the kit no longer draws (minimal's own status line "
                "or another item covers it); remove it"
            )
        if unknown:
            problems.append(
                f"unknown segment{'s' if len(unknown) > 1 else ''} {', '.join(repr(n) for n in unknown)} in "
                f"'segments_{side}' (known: {', '.join(SEGMENTS)})"
            )
        config[side] = known
    if not (config["left"] or config["right"]) and not any("segments_" in p for p in problems):
        problems.append(f"'segments_left' and 'segments_right' are both empty; list one of {', '.join(SEGMENTS)}")
    if problems:
        raise ValueError(f"statusline_kit settings: {'; '.join(problems)}")
    return config


def format_tokens(count: int) -> str:
    """``count`` tokens as ``950``, ``12.3k`` or ``1.2M``."""
    if count < 1000:
        return str(count)
    if count < 999_950:
        return f"{count / 1000:.1f}k"
    return f"{count / 1_000_000:.1f}M"


def _typed(message: dict) -> bool:
    """Whether a user message holds text the user typed (not only tool results)."""
    content = message.get("content")
    if isinstance(content, str):
        return bool(content.strip())
    if isinstance(content, list):
        return any(isinstance(b, dict) and b.get("type") == "text" and str(b.get("text", "")).strip() for b in content)
    return False


class Digest:
    """What the segments need from the messages, kept up to date by reading only those added since the last look.

    ``turns`` counts the user's typed messages (not those holding only tool results) and ``input`` / ``output`` sum
    the replies' usage. A shorter list, or one whose last-seen message is not the same object any more (``/new``, a
    rewind), is read again from the start.
    """

    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self.count = 0
        self.last: object = None
        self.turns = 0
        self.input = 0
        self.output = 0

    def update(self, messages: list) -> "Digest":
        if self.count > len(messages) or (self.count and messages[self.count - 1] is not self.last):
            self.reset()
        for message in messages[self.count :]:
            if not isinstance(message, dict):
                continue
            if message.get("role") == "user":
                self.turns += _typed(message)
            elif message.get("role") == "assistant" and isinstance(message.get("usage"), dict):
                self.input += int(message["usage"].get("input_tokens") or 0)
                self.output += int(message["usage"].get("output_tokens") or 0)
        self.count = len(messages)
        self.last = messages[-1] if messages else None
        return self


def segment(name: str, facts: dict, config: dict) -> list | None:
    """Pieces of the segment ``name`` for ``facts`` (see :func:`facts_of`), or None when it has nothing to show."""
    labels, glyphs, styles = config["labels"], config["glyphs"], config["styles"]
    digest = facts["digest"]
    if name == "title":
        title = clip(clean(facts["title"]), config["title_width"], glyphs["ellipsis"])
        return [(title, styles["title"])] if title else None
    if name == "turns":
        turns = digest.turns
        word = labels["turn"] if turns == 1 else labels["turns"]
        return [(f"{turns} {word}".rstrip(), styles["turns"])] if turns else None
    if name == "usage":
        if not (digest.input or digest.output):
            return None
        up, down = glyphs["up"], glyphs["down"]
        return [(f"{up}{format_tokens(digest.input)} {down}{format_tokens(digest.output)}", styles["usage"])]
    raise ValueError(f"unknown segment {name!r}")


def build_line(names: list[str], facts: dict, config: dict) -> list | None:
    """Pieces of one side's segment for ``names`` (already :func:`select`-ed), joined by the separator; None if none."""
    pieces: list = []
    for name in names:
        part = segment(name, facts, config)
        if part:
            if pieces:
                pieces.append((f" {config['separator']} ", config["styles"]["separator"]))
            pieces.extend(part)
    return pieces or None


def facts_of(ctx, digest: Digest, names: list[str]) -> dict:
    """What the segments ``names`` are drawn from, taken from ``ctx`` (its messages read into ``digest``)."""
    info = ctx.session_info() if "title" in names else None
    return {
        "title": (info.title or info.preview.splitlines()[0] if info and (info.title or info.preview) else ""),
        "digest": digest.update(ctx.messages),
    }


def register(minimal):
    settings = minimal.declare_settings(DEFAULTS, SCHEMA)
    if not settings["enabled"]:
        return
    config = configure(settings)
    digest = Digest()
    for side, name in (("left", "statusline_kit"), ("right", "statusline_kit_right")):
        if config[side]:
            minimal.register_status(
                name,
                lambda ctx, names=config[side]: build_line(names, facts_of(ctx, digest, names), config),
                side=side,
                order=config["order"],
            )
