"""GitHub: the dark and light GitHub palettes. Install it with ``/ext``.

Override a colour without editing this file, per theme:
``/ext settings themes/github overrides '{"github_dark": {"accent": "#ff8800"}}'``
(``extensions.settings.themes/github.overrides`` in settings.json: theme name -> colour name -> ``#rrggbb``). The shipped
palettes pass ``scripts/check_items.py``' contrast gate; overrides are yours to keep readable.
"""

import re

__version__ = "1.0"
__api__ = "2.3"
__tags__ = ["theme"]

THEMES = {
    "github_dark": {
        "dark": True,
        "background": "#0d1117",
        "foreground": "#e6edf3",
        "accent": "#4493f8",
        "surface": "#151b23",
        "panel": "#212830",
        "secondary": "#a371f7",
        "success": "#3fb950",
        "warning": "#d29922",
        "error": "#f85149",
        "muted": "#9198a1",
        "dim": "#757d87",
        "border": "#3d444d",
        "focus": "#1f6feb",
        "user_bg": "#171c22",
        "pending_bg": "#151b23",
        "success_bg": "#12211c",
        "error_bg": "#24171c",
        "code": "#ff7b72",
        "model": "#d2a8ff",
        "path": "#79c0ff",
        "status_bg": "#010409",
        "git_clean": "#3fb950",
        "git_dirty": "#d29922",
        "selection": "#1f3a5f",
        "diff_added": "#3fb950",
        "diff_removed": "#f85149",
    },
    "github_light": {
        "dark": False,
        "background": "#ffffff",
        "foreground": "#1f2328",
        "accent": "#0550ae",
        "surface": "#f6f8fa",
        "panel": "#eaeef2",
        "secondary": "#8250df",
        "success": "#1a7f37",
        "warning": "#9a6700",
        "error": "#cf222e",
        "muted": "#59636e",
        "dim": "#6e7781",
        "border": "#d1d9e0",
        "focus": "#0969da",
        "user_bg": "#f3f4f4",
        "pending_bg": "#f6f8fa",
        "success_bg": "#e8f2eb",
        "error_bg": "#fae8ea",
        "code": "#8250df",
        "model": "#bc4c00",
        "path": "#0969da",
        "status_bg": "#f6f8fa",
        "git_clean": "#1a7f37",
        "git_dirty": "#9a6700",
        "selection": "#ddf4ff",
        "diff_added": "#1a7f37",
        "diff_removed": "#cf222e",
    },
}
"""The palettes by theme name: ``dark`` plus ``background``, ``foreground``, ``accent`` and every optional colour."""


HEX = re.compile(r"#[0-9a-fA-F]{6}")


def register(minimal):
    settings = minimal.declare_settings(
        {"overrides": {}},
        {
            "overrides": {
                "description": "colours to change, per theme: an object of theme name (github_dark, github_light) -> colour name -> "
                '#rrggbb, e.g. {"github_dark": {"accent": "#ff8800"}}'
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
        raise ValueError(f"extensions.settings.themes/github.overrides: {'; '.join(bad)}")
