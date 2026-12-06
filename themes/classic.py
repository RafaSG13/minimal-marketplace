"""Classic: a neutral dark editor palette with a blue accent, and its light counterpart. Install it with ``/ext``.

Override a colour without editing this file, per theme:
``/ext settings themes/classic overrides '{"dark": {"accent": "#ff8800"}}'``
(``extensions.settings.themes/classic.overrides`` in settings.json: theme name -> colour name -> ``#rrggbb``). The shipped
palettes pass ``scripts/check_items.py``' contrast gate; overrides are yours to keep readable.
"""

import re

__version__ = "1.0"
__api__ = "2.3"
__tags__ = ["theme"]

THEMES = {
    "dark": {
        "dark": True,
        "background": "#1e2228",
        "foreground": "#c8ccd4",
        "accent": "#61afef",
        "surface": "#262a31",
        "panel": "#30353e",
        "secondary": "#56b6c2",
        "success": "#98c379",
        "warning": "#e5c07b",
        "error": "#e06c75",
        "muted": "#9399a5",
        "dim": "#848c9a",
        "border": "#3a3f4b",
        "focus": "#61afef",
        "user_bg": "#2a2f38",
        "pending_bg": "#232832",
        "success_bg": "#22262d",
        "error_bg": "#33262b",
        "code": "#c678dd",
        "model": "#c678dd",
        "path": "#56b6c2",
        "status_bg": "#1a1d22",
        "git_clean": "#98c379",
        "git_dirty": "#e5c07b",
        "selection": "#3e4451",
        "diff_added": "#98c379",
        "diff_removed": "#e06c75",
    },
    "light": {
        "dark": False,
        "background": "#ffffff",
        "foreground": "#1f2328",
        "accent": "#0969da",
        "surface": "#f6f8fa",
        "panel": "#e8ecf0",
        "secondary": "#1b7c83",
        "success": "#1a7f37",
        "warning": "#9a6700",
        "error": "#cf222e",
        "muted": "#59636e",
        "dim": "#6c7682",
        "border": "#d0d7de",
        "focus": "#0969da",
        "user_bg": "#f0f3f6",
        "pending_bg": "#f1f6fd",
        "success_bg": "#f6f8fa",
        "error_bg": "#ffebe9",
        "code": "#8250df",
        "model": "#8250df",
        "path": "#1b7c83",
        "status_bg": "#f6f8fa",
        "git_clean": "#1a7f37",
        "git_dirty": "#9a6700",
        "selection": "#b6e3ff",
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
                "description": "colours to change, per theme: an object of theme name (dark, light) -> colour name -> "
                '#rrggbb, e.g. {"dark": {"accent": "#ff8800"}}'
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
        raise ValueError(f"extensions.settings.themes/classic.overrides: {'; '.join(bad)}")
