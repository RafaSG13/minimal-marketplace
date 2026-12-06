"""Model picker: /model opens a filterable list of the models your provider really offers.

Built on ``ctx.ui.pick``: type to filter, Enter selects, Esc cancels. The list is fetched live from the current
provider's API (``ctx.models()``, which falls back to the default model). Favourites are pinned on top, models matching
``hide`` are left out. `/model <number|name>` runs the built-in command as before; Tab after `/model ` completes the
names the picker last listed.

Settings gone since 3.0 (the list is minimal's own dialog now): ``area``, ``order``, ``max_height`` and ``hint``.
"""

from __future__ import annotations

import re

__version__ = "4.0"
__api__ = "2.4"
__tags__ = ["provider", "ui"]

SORTS = ("provider", "alpha")
"""``provider`` keeps the order the provider lists; ``alpha`` sorts by name."""

COMPLETIONS = 50
"""Most names ``/model <Tab>`` offers."""


def clean(text: object) -> str:
    """``text`` as one printable line: control characters become spaces."""
    return " ".join("".join(ch if ch.isprintable() else " " for ch in str(text)).split())


def compile_hide(patterns) -> list[re.Pattern[str]]:
    """The ``hide`` setting as compiled regexes.

    Raises:
        ValueError: naming the pattern that is not a string or not a valid regular expression.
    """
    found = []
    for pattern in patterns:
        if not isinstance(pattern, str):
            raise ValueError(f"model_picker: hide entries must be strings, not {pattern!r}")
        try:
            found.append(re.compile(pattern))
        except re.error as error:
            raise ValueError(f"model_picker: hide pattern {pattern!r} is not a valid regex: {error}") from None
    return found


def arrange(models: list[str], current: str, favourites: list[str], hide: list[re.Pattern[str]], sort: str) -> list[str]:
    """The names to list: ``hide``-matching ones dropped (never the current model or a favourite), favourites first
    (in the order of the ``favourites`` setting), the rest in provider order or sorted."""
    names = [clean(name) for name in dict.fromkeys(models)]
    if sort == "alpha":
        names.sort(key=str.lower)
    pinned = [name for name in favourites if name in names]
    rest = [
        name
        for name in names
        if name not in pinned and (name == current or not any(pattern.search(name) for pattern in hide))
    ]
    return [*pinned, *rest]


def narrow(names: list[str], needle: str) -> list[str]:
    """The ``names`` containing ``needle`` (case-insensitive)."""
    needle = needle.lower()
    return [name for name in names if needle in name.lower()] if needle else list(names)


def items(names: list[str], current: str, settings) -> list[tuple[str, str, str]]:
    """``(name, label, detail)`` rows for ``ctx.ui.pick``: the current model and favourites marked, the current one
    followed by ``current_label``."""
    current_marker, star = settings["current_marker"], settings["favourite_marker"]
    favourites = settings["favourites"]
    rows = []
    for name in names:
        label = ""
        if current_marker:
            label += (current_marker if name == current else " " * len(current_marker)) + " "
        if star and favourites:
            label += (star if name in favourites else " " * len(star)) + " "
        rows.append((name, label + name, settings["current_label"] if name == current else ""))
    return rows


def register(minimal) -> None:
    settings = minimal.declare_settings(
        {
            "enabled": True,
            "title": "Model · {provider}",
            "filter": True,
            "sort": "provider",
            "current_marker": "●",
            "current_label": "(current)",
            "favourite_marker": "★",
            "favourites": [],
            "hide": [],
        },
        {
            "enabled": {"description": "Replace /model with the picker. False leaves the built-in /model."},
            "title": {"description": "Heading of the list; {provider} is the current provider's name. \"\" for none."},
            "filter": {"description": "Show the filter box: typing narrows the list."},
            "sort": {"description": "Order of the models: as the provider lists them, or alphabetical.", "enum": list(SORTS)},
            "current_marker": {"description": "Marker before the current model; \"\" for none."},
            "current_label": {"description": "Text after the current model; \"\" for none."},
            "favourite_marker": {"description": "Marker before a favourite model; \"\" for none."},
            "favourites": {"description": "Model names pinned on top of the list, in this order, when the provider offers them."},
            "hide": {
                "description": "Regular expressions: models whose name matches are left out (the current one never is)."
            },
        },
    )
    if not settings["enabled"]:
        return
    hide = compile_hide(settings["hide"])  # fail at load, not when the picker opens
    favourites = [str(name) for name in settings["favourites"]]
    known: list[str] = []  # names the picker last listed, for /model <Tab>: complete() runs on the UI thread, no API

    def complete(args: str, ctx) -> list[str]:
        if args.isdigit():
            return []
        names = arrange([*favourites, *known, ctx.model or ""], ctx.model or "", favourites, hide, settings["sort"])
        return [name for name in narrow([n for n in names if n], args.strip())][:COMPLETIONS]

    def run(args: str, ctx) -> None:
        if args:  # direct set: the built-in /model
            ctx.run_command(f"/model {args}".rstrip(), builtin=True)
            return
        models = ctx.models()
        known[:] = models
        names = arrange(models, ctx.model, favourites, hide, settings["sort"])
        title = settings["title"].replace("{provider}", clean(ctx.provider_name))
        choice = ctx.ui.pick(title, items(names, ctx.model, settings), filter=settings["filter"])
        if choice is None:
            print(f"Model unchanged: {ctx.model}")
        else:
            ctx.set_model(choice)
            print(f"Model: {ctx.model}")

    minimal.register_command(
        "model", run, "pick the model from a list, or set it: /model [number|name]", complete=complete
    )
