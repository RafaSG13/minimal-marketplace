"""Solarized: the dark and light variants of Ethan Schoonover's palette. Install it with ``/ext``.

Override a colour without editing this file, per theme:
``/ext settings themes/solarized overrides '{"solarized_dark": {"accent": "#ff8800"}}'``
(``extensions.settings.themes/solarized.overrides`` in settings.json: theme name -> colour name -> ``#rrggbb``). The shipped
palettes pass ``scripts/check_items.py``' contrast gate; overrides are yours to keep readable.
"""

import re

__version__ = "1.0"
__api__ = "2.3"
__tags__ = ["theme"]

THEMES = {
    "solarized_dark": {
        "dark": True,
        "background": "#002b36",
        "foreground": "#eee8d5",
        "accent": "#3794d6",
        "surface": "#073642",
        "panel": "#0d4250",
        "secondary": "#2aa198",
        "success": "#859900",
        "warning": "#b58900",
        "error": "#e56563",
        "muted": "#839496",
        "dim": "#7e9097",
        "border": "#586e75",
        "focus": "#268bd2",
        "user_bg": "#0b343d",
        "pending_bg": "#073642",
        "success_bg": "#0d3630",
        "error_bg": "#16303a",
        "code": "#dd629e",
        "model": "#8488cd",
        "path": "#2aa198",
        "status_bg": "#00212b",
        "git_clean": "#859900",
        "git_dirty": "#b58900",
        "selection": "#094454",
        "diff_added": "#859900",
        "diff_removed": "#e56563",
    },
    "solarized_light": {
        "dark": False,
        "background": "#fdf6e3",
        "foreground": "#073642",
        "accent": "#2076b2",
        "surface": "#eee8d5",
        "panel": "#e4ddc8",
        "secondary": "#2aa198",
        "success": "#687700",
        "warning": "#8f6c00",
        "error": "#d5302e",
        "muted": "#586e75",
        "dim": "#5f747b",
        "border": "#93a1a1",
        "focus": "#268bd2",
        "user_bg": "#f0ecda",
        "pending_bg": "#eee8d5",
        "success_bg": "#eee9cc",
        "error_bg": "#f9e2d0",
        "code": "#c8337c",
        "model": "#666ab8",
        "path": "#2aa198",
        "status_bg": "#eee8d5",
        "git_clean": "#687700",
        "git_dirty": "#8f6c00",
        "selection": "#e4ddc8",
        "diff_added": "#687700",
        "diff_removed": "#d5302e",
    },
}
"""The palettes by theme name: ``dark`` plus ``background``, ``foreground``, ``accent`` and every optional colour."""


HEX = re.compile(r"#[0-9a-fA-F]{6}")


def register(minimal):
    settings = minimal.declare_settings(
        {"overrides": {}},
        {
            "overrides": {
                "description": "colours to change, per theme: an object of theme name (solarized_dark, solarized_light) -> colour name -> "
                '#rrggbb, e.g. {"solarized_dark": {"accent": "#ff8800"}}'
            }
        },
    )
    bad = []
    changes = {}
    for name, colors in settings["overrides"].items():
        if name not in THEMES:
            bad.append(f"unknown theme {str(name)[:40]!r} (use {', '.join(THEMES)})")
        elif not isinstance(colors, dict):
            bad.append(f"{str(name)[:40]} must be an object of colour -> #rrggbb")
        else:
            changes[name] = colors
    palettes = {name: dict(palette) for name, palette in THEMES.items()}
    for name, colors in changes.items():
        for key, value in colors.items():
            if key == "dark" or key not in palettes[name]:
                bad.append(f"{name}: unknown colour {str(key)[:40]!r}")
            elif not (isinstance(value, str) and HEX.fullmatch(value)):
                bad.append(f"{name}: {key} must be #rrggbb, got {str(value)[:40]!r}")
            else:
                palettes[name][key] = value.lower()
    for name, palette in palettes.items():
        minimal.register_theme(name, **palette)
    if bad:  # the themes are registered with the valid overrides; the load error names the rest
        raise ValueError(f"extensions.settings.themes/solarized.overrides: {'; '.join(bad)}")
