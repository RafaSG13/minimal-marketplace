"""Profiles: save the `ui.*` settings and the theme under a name and switch between them with /profile.

`/profile save <name>` stores the effective `ui.*` settings (sidebar, density, widgets, keys, ...) and the current theme
in a file of the extension's global data folder; `/profile <name>` writes them back to `~/.minimal/settings.json` and
switches the theme; `/profile list` and `/profile delete <name>` manage them. Two profiles are built in: `focus` (no
sidebar) and `default` (every `ui.*` key unset, so minimal's own defaults apply); they cannot be overwritten or deleted.
Settings (`/ext settings profiles`) choose whether the theme is part of a profile.
"""

__version__ = "1.0"
__api__ = "2.4"
__tags__ = ["ui", "workflow"]

import contextlib
import json
import os
import re
import tempfile
from pathlib import Path

UI_KEYS = (
    "ui.composer_max_lines",
    "ui.density",
    "ui.history_size",
    "ui.keys",
    "ui.mention_max_chars",
    "ui.notify",
    "ui.notify_after",
    "ui.placeholder",
    "ui.preview_lines",
    "ui.prompt_glyph",
    "ui.sidebar",
    "ui.sidebar_width",
    "ui.status",
    "ui.widgets",
    "ui.css",
)
"""The settings a profile holds: every `ui.*` key of docs/settings.md. `ui.css` is global-only, which is where a
profile is applied."""

BUILTIN = {
    "focus": {"settings": {"ui.sidebar": "hidden"}, "theme": None},
    "default": {"settings": {key: None for key in UI_KEYS}, "theme": None},
}
"""`focus` changes only the sidebar; `default` deletes every `ui.*` key from the global file. A `None` value
deletes the key; a key a profile does not mention is left alone."""

BUILTIN_TEXT = {"focus": "no sidebar", "default": "every ui.* setting unset"}
SUBCOMMANDS = ("save", "list", "delete")
NAME = re.compile(r"[a-z0-9][a-z0-9_-]{0,31}")
USAGE = "usage: /profile <name> | /profile save <name> | /profile list | /profile delete <name>"

DEFAULTS = {"enabled": True, "theme": True}
SCHEMA = {
    "enabled": {"description": "Register /profile; false registers nothing."},
    "theme": {"description": "Store the current theme in a saved profile and switch to it when the profile is applied."},
}


# --- vendored clean ---
def clean(text, width=None):
    """``text`` as one printable line (control characters become spaces), cut with ``…`` beyond ``width``."""
    out = " ".join("".join(ch if ch.isprintable() else " " for ch in str(text)).split())
    return out if width is None or len(out) <= width else out[: max(width - 1, 0)].rstrip() + "…"
# --- end vendored clean ---


def check_name(name):
    """The profile name, or a ``ValueError`` saying what a name looks like."""
    if not NAME.fullmatch(name):
        raise ValueError(
            f"{clean(name, 40)!r} is not a profile name: use 1-32 lowercase letters, digits, - or _, starting with a "
            "letter or digit (e.g. /profile save work)"
        )
    if name in SUBCOMMANDS:
        raise ValueError(f"{name!r} is a /profile subcommand: choose another name")
    return name


def _write(path, data):
    """Write ``data`` as JSON to ``path`` through a temporary file in the same folder and ``os.replace``."""
    fd, temp = tempfile.mkstemp(dir=path.parent, prefix=f"{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(data, handle, indent=2)
        os.replace(temp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(temp)
        raise


class Profiles:
    def __init__(self, settings, folder):
        self.settings = settings
        self._folder = folder
        self._dir = None

    def _folder_path(self):
        """The profiles' folder, asked on first use only: ``minimal.data_dir`` creates it and ``register`` must not
        write anything."""
        if self._dir is None:
            self._dir = Path(self._folder())
        return self._dir

    def _path(self, name):
        return self._folder_path() / f"{name}.json"

    def _load(self, name):
        """The profile ``name`` as ``{"settings": {...}, "theme": str | None}``; ``ValueError`` if it does not exist or
        its file is damaged."""
        if name in BUILTIN:
            return BUILTIN[name]
        path = self._path(name)
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            raise ValueError(f"no profile {name!r}; /profile list shows them, /profile save {name} creates it") from None
        except (OSError, ValueError) as e:
            raise ValueError(f"profile {name!r} cannot be read from {path} ({e}); delete it with /profile delete {name}") from None
        values = data.get("settings") if isinstance(data, dict) else None
        theme = data.get("theme") if isinstance(data, dict) else None
        if not isinstance(values, dict) or not (theme is None or isinstance(theme, str)):
            raise ValueError(f"profile {name!r} ({path}) is not a profile file; delete it with /profile delete {name}")
        return {"settings": values, "theme": theme}

    def save(self, name, ctx):
        check_name(name)
        if name in BUILTIN:
            raise ValueError(f"{name!r} is built in and cannot be overwritten: choose another name")
        values = {key: ctx.settings.get(key) for key in UI_KEYS}
        theme = ctx.theme.name if self.settings["theme"] else None
        path = self._path(name)
        existed = path.exists()
        _write(path, {"settings": values, "theme": theme})
        set_keys = sum(v is not None for v in values.values())
        print(f"{'Replaced' if existed else 'Saved'} profile {name}: {set_keys} ui setting(s)" + (f", theme {clean(theme)}" if theme else ""))

    def apply(self, name, ctx):
        if name not in BUILTIN:
            check_name(name)
        profile = self._load(name)
        changes = {key: value for key, value in profile["settings"].items() if key in UI_KEYS}
        for key in profile["settings"]:
            if key not in UI_KEYS:
                print(f"Skipped {clean(key, 40)}: not a ui setting this version of profiles manages")
        ctx.settings.update(changes, scope="global")
        print(f"Applied profile {name}: {sum(v is not None for v in changes.values())} ui setting(s) set, "
              f"{sum(v is None for v in changes.values())} unset")
        theme = profile["theme"]
        if theme and self.settings["theme"]:
            if ctx.set_theme(theme):
                print(f"Theme: {clean(theme)}")
            else:
                print(f"Theme {clean(theme)!r} was not applied: it is not installed, or this terminal has no themes. "
                      "/theme lists the installed ones")

    def delete(self, name, ctx):
        check_name(name)
        if name in BUILTIN:
            raise ValueError(f"{name!r} is built in and cannot be deleted")
        path = self._path(name)
        try:
            path.unlink()
        except FileNotFoundError:
            raise ValueError(f"no profile {name!r}; /profile list shows them") from None
        print(f"Deleted profile {name}")

    def names(self):
        """The saved profiles' names, sorted (none when the folder does not exist yet)."""
        try:
            found = [p.stem for p in self._folder_path().glob("*.json") if NAME.fullmatch(p.stem) and p.stem not in BUILTIN]
        except OSError:
            return []
        return sorted(found)

    def list(self, ctx):
        for name, text in BUILTIN_TEXT.items():
            print(f"  {name:<14} built-in: {text}")
        for name in self.names():
            try:
                profile = self._load(name)
            except ValueError as e:
                print(f"  {name:<14} damaged: {clean(e)}")
                continue
            count = sum(v is not None for v in profile["settings"].values())
            print(f"  {name:<14} {count} ui setting(s)" + (f", theme {clean(profile['theme'])}" if profile["theme"] else ""))

    def run(self, args, ctx):
        words = args.split()
        try:
            if not words:
                print(USAGE)
                self.list(ctx)
            elif words[0] == "list" and len(words) == 1:
                self.list(ctx)
            elif words[0] in ("save", "delete"):
                if len(words) != 2:
                    raise ValueError(f"/profile {words[0]} needs one name; {USAGE}")
                getattr(self, words[0])(words[1], ctx)
            elif len(words) == 1:
                self.apply(words[0], ctx)
            else:
                raise ValueError(USAGE)
        except ValueError as e:
            print(f"Error: {e}")
        except OSError as e:
            print(f"Error: profile files could not be read or written ({e}); check the permissions of the folder")

    def complete(self, args, ctx):
        words = args.split(" ")
        if len(words) == 1:
            pool = [*SUBCOMMANDS, *BUILTIN, *self.names()]
            return [w for w in pool if w.startswith(args)]
        if len(words) == 2 and words[0] == "delete":
            return [f"delete {n}" for n in self.names() if n.startswith(words[1])]
        return []


def register(minimal):
    settings = minimal.declare_settings(DEFAULTS, SCHEMA)
    if not settings["enabled"]:
        return
    profiles = Profiles(settings, lambda: minimal.data_dir("global"))
    minimal.register_command(
        "profile",
        profiles.run,
        description="switch ui settings and theme: /profile <name>, save <name>, list, delete <name>",
        complete=profiles.complete,
    )
