"""Rose Pine: the dark Rose Pine and its light Dawn variant, muted and cosy. Install it with ``/ext``.

Override a colour without editing this file, per theme:
``/ext settings themes/rose_pine overrides '{"rose_pine": {"accent": "#ff8800"}}'``
(``extensions.settings.themes/rose_pine.overrides`` in settings.json: theme name -> colour name -> ``#rrggbb``). The shipped
palettes pass ``scripts/check_items.py``' contrast gate; overrides are yours to keep readable.
"""

import re

__version__ = "2.0"
__api__ = "2.3"
__tags__ = ["theme"]

THEMES = {
    "rose_pine": {
        "dark": True,
        "background": "#191724",
        "foreground": "#e0def4",
        "accent": "#ebbcba",
        "surface": "#1f1d2e",
        "panel": "#26233a",
        "secondary": "#c4a7e7",
        "success": "#9ccfd8",
        "warning": "#f6c177",
        "error": "#eb6f92",
        "muted": "#908caa",
        "dim": "#827f97",
        "border": "#403d52",
        "focus": "#524f67",
        "user_bg": "#22202e",
        "pending_bg": "#1f1d2e",
        "success_bg": "#262936",
        "error_bg": "#2e1f2f",
        "code": "#f6c177",
        "model": "#c4a7e7",
        "path": "#9ccfd8",
        "status_bg": "#16141f",
        "git_clean": "#9ccfd8",
        "git_dirty": "#f6c177",
        "selection": "#403d52",
        "diff_added": "#9ccfd8",
        "diff_removed": "#eb6f92",
    },
    "rose_pine_dawn": {
        "dark": False,
        "background": "#faf4ed",
        "foreground": "#575279",
        "accent": "#286983",
        "surface": "#fffaf3",
        "panel": "#f2e9e1",
        "secondary": "#907aa9",
        "success": "#467881",
        "warning": "#986622",
        "error": "#a45a6f",
        "muted": "#6f6b87",
        "dim": "#726e7c",
        "border": "#dfdad9",
        "focus": "#cecacd",
        "user_bg": "#f1ebe7",
        "pending_bg": "#fffaf3",
        "success_bg": "#e8e7e2",
        "error_bg": "#f1e4e0",
        "code": "#9d5f5c",
        "model": "#7a6890",
        "path": "#56949f",
        "status_bg": "#f4ede8",
        "git_clean": "#467881",
        "git_dirty": "#986622",
        "selection": "#dfdad9",
        "diff_added": "#467881",
        "diff_removed": "#a45a6f",
    },
}
"""The palettes by theme name: ``dark`` plus ``background``, ``foreground``, ``accent`` and every optional colour."""


HEX = re.compile(r"#[0-9a-fA-F]{6}")


def register(minimal):
    settings = minimal.declare_settings(
        {"overrides": {}},
        {
            "overrides": {
                "description": "colours to change, per theme: an object of theme name (rose_pine, rose_pine_dawn) -> colour name -> "
                '#rrggbb, e.g. {"rose_pine": {"accent": "#ff8800"}}'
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
        raise ValueError(f"extensions.settings.themes/rose_pine.overrides: {'; '.join(bad)}")
