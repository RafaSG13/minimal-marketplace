"""Terminal title: names the terminal window or tab from a template (default "minimal: <project> [idle|working]") and restores it on exit.

The title goes through ``ctx.ui.set_terminal_title`` (API 2.6): minimal saves the terminal's own title on the first
call and gives it back on exit. The title is refreshed on session start and switch, on every turn start and end and on
a mode change; when the template shows ``{branch}`` a 3-second timer also notices a branch that changed between turns.
"""

from __future__ import annotations

import string
import threading
from pathlib import Path

__version__ = "2.0"
__api__ = "2.6"
__tags__ = ["ui"]

NAME = "term_title"

PLACEHOLDERS = ("prefix", "project", "state", "branch", "model", "provider", "mode", "cwd")
"""The names a ``template`` may use: ``{project}`` is the working directory's folder, ``{branch}`` the git branch
(empty outside a repository), ``{mode}`` the current mode (empty for none), ``{cwd}`` the full path."""

DEFAULTS = {
    "enabled": True,
    "template": "{prefix}: {project} [{state}]",
    "prefix": "minimal",
    "idle": "idle",
    "working": "working",
    "max_length": 100,
}

SCHEMA = {
    "enabled": {"description": "Set the terminal title. False registers nothing and never touches the title."},
    "template": {
        "description": (
            "The title, with placeholders " + ", ".join("{" + name + "}" for name in PLACEHOLDERS)
            + ". Example: {prefix}: {project}@{branch} {model} [{state}]. Empty parts leave their text blank."
        )
    },
    "prefix": {"description": "Text of the {prefix} placeholder."},
    "idle": {"description": "Text of the {state} placeholder between turns."},
    "working": {"description": "Text of the {state} placeholder while a turn runs."},
    "max_length": {
        "description": "Characters of the title; a longer one loses the end of {project}, then of the whole title.",
        "min": 10,
        "max": 500,
    },
}

REFRESH_SECONDS = 3.0
"""How often the branch is looked at between events, when the template uses ``{branch}``."""


# --- vendored clean ---
def clean(text, width=None):
    """``text`` as one printable line (control characters become spaces), cut with ``…`` beyond ``width``."""
    out = " ".join("".join(ch if ch.isprintable() else " " for ch in str(text)).split())
    return out if width is None or len(out) <= width else out[: max(width - 1, 0)].rstrip() + "…"
# --- end vendored clean ---


def check_template(template: str) -> None:
    """Raise ``ValueError`` if ``template`` is not a format string over ``PLACEHOLDERS``."""
    try:
        fields = [field for _, field, _, _ in string.Formatter().parse(template) if field is not None]
    except ValueError as error:
        raise ValueError(f"term_title: template is not valid: {error}") from None
    for field in fields:
        if field not in PLACEHOLDERS:
            raise ValueError(f"term_title: template uses {{{field}}}; use only {', '.join(PLACEHOLDERS)}")


def build_title(template: str, values: dict[str, str], max_length: int = 100) -> str:
    """``template`` filled with ``values`` (each cleaned of control characters), cut to ``max_length``.

    A title over the limit first shortens the project, so what follows it (the state) survives; if that is not
    enough the end of the whole title is cut.
    """
    values = {name: clean(values.get(name, "")) for name in PLACEHOLDERS}
    title = clean(template.format(**values))
    excess = len(title) - max_length
    project = values["project"]
    if excess > 0 and len(project) > 1:
        values["project"] = project[: max(1, len(project) - excess - 1)] + "…"
        title = clean(template.format(**values))
    if len(title) > max_length:
        title = title[: max_length - 1] + "…"
    return title


class Title:
    """Sets the title when it changes; minimal itself saves the terminal's title and gives it back on exit."""

    def __init__(self, settings) -> None:
        self.settings = settings
        self.shown = ""
        self.branch: str | None = None
        self.state = "idle"
        self.lock = threading.Lock()

    def values(self, ctx) -> dict[str, str]:
        """What the template's placeholders stand for right now."""
        settings = self.settings
        git = ctx.git() if "{branch}" in settings["template"] else None
        self.branch = (git.branch or "") if git else ""
        return {
            "prefix": settings["prefix"],
            "project": Path(ctx.cwd).name or ctx.cwd,
            "state": settings[self.state],
            "branch": self.branch,
            "model": ctx.model or "",
            "provider": ctx.provider_name or "",
            "mode": ctx.mode or "",
            "cwd": ctx.cwd,
        }

    def show(self, ctx, state: str | None = None) -> None:
        """Set the title for ``state`` (``"idle"`` or ``"working"``; ``None``: the last one) if it changed."""
        with self.lock:
            if state is not None:
                self.state = state
            title = build_title(self.settings["template"], self.values(ctx), self.settings["max_length"])
            if title != self.shown and ctx.ui.set_terminal_title(title):
                self.shown = title

    def branch_changed(self, ctx) -> bool:
        """Whether the git branch is not the one the title shows."""
        git = ctx.git()
        return ((git.branch or "") if git else "") != self.branch

    def restore(self, ctx) -> None:
        """Give the terminal's own title back."""
        with self.lock:
            self.shown = ""
            ctx.ui.set_terminal_title(None)


def register(minimal):
    settings = minimal.declare_settings(DEFAULTS, SCHEMA)
    if not settings["enabled"]:
        return
    try:
        check_template(settings["template"])
    except ValueError as exc:
        reason = str(exc).removeprefix("term_title: ")
        minimal.report_problem(
            f"extensions.settings.term_title.template: {reason}; the default template {DEFAULTS['template']!r} is used until you fix it"
        )
        settings = {**settings, "template": DEFAULTS["template"]}
    title = Title(settings)
    stopping = threading.Event()
    timer: list[threading.Timer] = []

    def poll():
        """Look at the git branch every ``REFRESH_SECONDS`` and set the title when it changed; re-arms itself."""
        if stopping.is_set():
            return
        ctx = minimal.ctx
        try:
            if ctx is not None and title.branch_changed(ctx):
                title.show(ctx)
        except Exception:
            pass  # a repository that cannot be read right now: the next tick tries again
        arm()

    def arm():
        if stopping.is_set():
            return
        timer[:] = [threading.Timer(REFRESH_SECONDS, poll)]
        timer[0].daemon = True
        timer[0].start()

    def session_start(event):
        title.show(event["ctx"], "idle")
        if not timer and "{branch}" in settings["template"]:
            arm()

    def stop():
        stopping.set()
        for t in timer:
            t.cancel()
        ctx = minimal.ctx
        if ctx is not None:
            title.restore(ctx)

    minimal.on("session_start", session_start)
    minimal.on("session_switch", lambda event: title.show(event["ctx"]))
    minimal.on("turn_start", lambda event: title.show(event["ctx"], "working"))
    minimal.on("turn_end", lambda event: None if event["nested"] else title.show(event["ctx"], "idle"))
    minimal.on("mode_change", lambda event: title.show(event["ctx"]))
    minimal.on("shutdown", lambda event: title.restore(event["ctx"]))
    minimal.on_dispose(stop)
