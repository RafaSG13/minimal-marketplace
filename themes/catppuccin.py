"""Catppuccin: Mocha (dark) and Latte (light), soft pastel palettes with a mauve accent. Install it with ``/ext``.

Override a colour without editing this file, per theme:
``/ext settings themes/catppuccin overrides '{"catppuccin": {"accent": "#ff8800"}}'``
(``extensions.settings.themes/catppuccin.overrides`` in settings.json: theme name -> colour name -> ``#rrggbb``). The shipped
palettes pass ``scripts/check_items.py``' contrast gate; overrides are yours to keep readable.
"""

import re

__version__ = "2.0"
__api__ = "2.3"
__tags__ = ["theme"]

THEMES = {
    "catppuccin": {
        "dark": True,
        "background": "#1e1e2e",
        "foreground": "#cdd6f4",
        "accent": "#cba6f7",
        "surface": "#272738",
        "panel": "#303042",
        "secondary": "#89b4fa",
        "success": "#a6e3a1",
        "warning": "#f9e2af",
        "error": "#f38ba8",
        "muted": "#9399b2",
        "dim": "#84889c",
        "border": "#45475a",
        "focus": "#b4befe",
        "user_bg": "#2a2b3c",
        "pending_bg": "#272738",
        "success_bg": "#2a3038",
        "error_bg": "#382b3d",
        "code": "#f5c2e7",
        "model": "#fab387",
        "path": "#94e2d5",
        "status_bg": "#181825",
        "git_clean": "#a6e3a1",
        "git_dirty": "#f9e2af",
        "selection": "#45475a",
        "diff_added": "#a6e3a1",
        "diff_removed": "#f38ba8",
    },
    "catppuccin_latte": {
        "dark": False,
        "background": "#eff1f5",
        "foreground": "#4c4f69",
        "accent": "#8839ef",
        "surface": "#e7e9ee",
        "panel": "#dfe1e7",
        "secondary": "#1e66f5",
        "success": "#2a7a19",
        "warning": "#9a5b00",
        "error": "#d20f39",
        "muted": "#5d6071",
        "dim": "#686b7e",
        "border": "#bcc0cc",
        "focus": "#657cfd",
        "user_bg": "#e4e6eb",
        "pending_bg": "#e7e9ee",
        "success_bg": "#dbe5df",
        "error_bg": "#ecd6de",
        "code": "#c51e98",
        "model": "#bc4501",
        "path": "#0e7a80",
        "status_bg": "#e6e9ef",
        "git_clean": "#2a7a19",
        "git_dirty": "#9a5b00",
        "selection": "#ccd0da",
        "diff_added": "#2a7a19",
        "diff_removed": "#d20f39",
    },
}
"""The palettes by theme name: ``dark`` plus ``background``, ``foreground``, ``accent`` and every optional colour."""


HEX = re.compile(r"#[0-9a-fA-F]{6}")


def register(minimal):
    settings = minimal.declare_settings(
        {"overrides": {}},
        {
            "overrides": {
                "description": "colours to change, per theme: an object of theme name (catppuccin, catppuccin_latte) -> colour name -> "
                '#rrggbb, e.g. {"catppuccin": {"accent": "#ff8800"}}'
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
        raise ValueError(f"extensions.settings.themes/catppuccin.overrides: {'; '.join(bad)}")
