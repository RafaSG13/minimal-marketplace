"""Creator: lets the model write, check, version, list, remove and catalogue extensions, tools, widgets and themes (/create).

Its skeletons and ``ext_api`` teach API 3 (typed settings, ``read_only`` tools, panels of components, views, keys, and
folders with a ``ui.tsx``), and ``ext_check`` also lints what ``minimal ext check`` cannot: the marketplace
``__tags__``, an ``__api__`` older than the features used, calls API 3.0 removed, settings declared without a schema,
components the ``ui.tsx`` does not export. Settings (``/ext settings creator``): ``check_timeout`` (seconds),
``default_scope`` (where ``ext_new`` writes), ``lint`` (the extra checks), ``prompt`` (the system-prompt note) and
``guide`` (the conventions in ``ext_api``).
"""

import ast
import inspect
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import minimal.api
from minimal.api import API_VERSION

__version__ = "1.5"
__api__ = "3"
__tags__ = ["workflow"]

NAME_RE = re.compile(r"[a-z0-9][a-z0-9_]*")
"""Valid item names (always ``fullmatch``): what the marketplace and the loader accept."""

CATEGORIES = {"extension": "extensions", "tool": "tools", "widget": "widgets", "theme": "themes"}
"""Item kind to marketplace category; ``extensions`` items live directly in the extensions folder."""

SUBFOLDERS = ("themes", "tools", "widgets")
"""The category folders inside an extensions folder."""

CHECK_TIMEOUT = 120
"""Seconds ``ext_check`` waits for ``minimal ext check``."""

VERSION_RE = re.compile(r'^__version__\s*=\s*"(\d+)\.(\d+)"', re.M)
"""The top-level ``__version__`` that ``ext_bump`` rewrites."""

EXTENSION_TEMPLATE = '''"""__NAME__: one line saying what it does."""

__version__ = "1.0"
__api__ = "3"
__tags__ = ["workflow"]

DEFAULTS = {"enabled": True, "message": "__NAME__: {turns} turns finished since the last reload", "key": ""}

SCHEMA = {
    "enabled": {"description": "Count turns; false registers nothing."},
    "message": {"description": "What /__NAME__ prints; {turns} is the number of turns."},
    "key": {"description": "Key that runs /__NAME__ (for example ctrl+o); empty: no key."},
}


def register(minimal):
    settings = minimal.declare_settings(DEFAULTS, SCHEMA)
    if not settings["enabled"]:
        return
    turns = 0

    @minimal.on("turn_end")
    def count(event):
        nonlocal turns
        turns += 1

    def show(args, ctx):
        print(settings["message"].replace("{turns}", str(turns)))

    minimal.register_command("__NAME__", show, description="show how many turns finished")
    if settings["key"]:
        minimal.register_keybinding(settings["key"], lambda ctx: show("", ctx), "show turns", name="__NAME__")
'''

TOOL_TEMPLATE = '''"""__NAME__ tool: one line saying what the model gets from it."""

__version__ = "1.0"
__api__ = "3"
__tags__ = ["workflow"]

DEFAULTS = {"max_chars": 2000}

SCHEMA = {"max_chars": {"description": "Longest text the tool accepts.", "min": 1, "max": 100000}}


def register(minimal):
    settings = minimal.declare_settings(DEFAULTS, SCHEMA)

    def run(input, ctx):
        text = str(input.get("text", "")).strip()
        if not text:
            raise ValueError("__NAME__ needs a non-empty text")
        if len(text) > settings["max_chars"]:
            raise ValueError(f"__NAME__: text is over {settings['max_chars']} characters (setting max_chars); send less")
        return text.upper()

    minimal.register_tool(
        name="__NAME__",
        run=run,
        read_only=True,  # changes nothing and is thread-safe: several calls in one reply run side by side
        description="Return `text` in upper case. Replace this with what the tool does and when to call it.",
        input_schema={
            "type": "object",
            "properties": {"text": {"type": "string", "description": "The text to convert"}},
            "required": ["text"],
        },
    )
'''

WIDGET_TEMPLATE = '''"""__NAME__: a sidebar panel with the project folder, the model and how full its context is."""

from pathlib import Path

from minimal.api import WIDGET_AREAS, ui

__version__ = "1.0"
__api__ = "3"
__tags__ = ["ui"]

DEFAULTS = {"enabled": True, "title": "__NAME__", "area": "sidebar", "order": 0}

SCHEMA = {
    "enabled": {"description": "Show the panel; false registers nothing."},
    "title": {"description": "Heading above the panel (empty: no heading)."},
    "area": {"description": "Where the panel goes by default (/ui move changes it).", "enum": list(WIDGET_AREAS)},
    "order": {"description": "Position among the panels of the area (lower first).", "min": -100, "max": 100},
}


def register(minimal):
    settings = minimal.declare_settings(DEFAULTS, SCHEMA)
    if not settings["enabled"]:
        return

    def commands(ctx):
        ctx.ui.overlay("\\n".join(f"/{name}  {text}" for name, text in sorted(ctx.commands().items())), "commands")

    @minimal.panel(
        "__NAME__",
        area=settings["area"],
        order=settings["order"],
        title=settings["title"] or None,
        collapsible=True,
    )
    def panel(ctx):
        used, window = ctx.context_tokens or 0, ctx.context_window
        return ui.column(
            (Path(ctx.cwd).name, "bold $accent"),
            (f"{ctx.provider_name} · {ctx.model}", "muted"),
            ui.progress(used, window, f"{used * 100 // window}%") if window else None,
            ui.button("Commands", commands),
        )
'''

INTERFACE_TEMPLATE = {
    "__init__.py": '''"""__NAME__: the files of the project folder, in a panel and a view; picking one mentions it."""

import os

from minimal.api import WIDGET_AREAS

__version__ = "1.0"
__api__ = "3"
__tags__ = ["ui"]

DEFAULTS = {"enabled": True, "title": "__NAME__", "area": "sidebar", "order": 0, "rows": 12}

SCHEMA = {
    "enabled": {"description": "Show the panel and add /__NAME__; false registers nothing."},
    "title": {"description": "Heading above the panel (empty: no heading)."},
    "area": {"description": "Where the panel goes by default (/ui move changes it).", "enum": list(WIDGET_AREAS)},
    "order": {"description": "Position among the panels of the area (lower first).", "min": -100, "max": 100},
    "rows": {"description": "Most files in the panel; /__NAME__ has them all.", "min": 1, "max": 200},
}


def files(ctx):
    with os.scandir(ctx.cwd) as entries:
        return sorted(entry.name for entry in entries if entry.is_file())


def mention(ctx, name):
    ctx.ui.set_draft(f"@{name} ", append=True)


def register(minimal):
    settings = minimal.declare_settings(DEFAULTS, SCHEMA)
    if not settings["enabled"]:
        return

    @minimal.panel(
        "__NAME__",
        area=settings["area"],
        order=settings["order"],
        title=settings["title"] or None,
        collapsible=True,
    )
    def panel(ctx):
        return minimal.component("Files", {"names": files(ctx)[: settings["rows"]]}, mention)

    @minimal.command("__NAME__", description="pick a file of the project folder to mention")
    def pick(args, ctx):
        name = ctx.ui.view(lambda ctx: minimal.component("Files", {"names": files(ctx)}), "__NAME__")
        if name:  # None: closed with Esc
            mention(ctx, name)
''',
    "ui.tsx": """/** A list of files. A click picks one; in a view, also the arrows and enter. */
import { type Drawn, isKey, useColors, useKeys } from "minimal/ui"
import { useState } from "react"

export function Files({ names, height, send, close }: Drawn<{ names: string[] }>) {
  const color = useColors()
  const [selected, select] = useState(0)
  const at = Math.min(selected, names.length - 1)
  const pick = (name?: string) => {
    if (name === undefined) return
    send(name) // in the panel: Python's on_event(ctx, name)
    close(name) // in the view: what ctx.ui.view returns
  }
  useKeys((key) => {
    if (isKey(key, "up")) select(Math.max(0, at - 1))
    else if (isKey(key, "down")) select(Math.min(names.length - 1, at + 1))
    else if (isKey(key, "enter")) pick(names[at])
    else return false
    return true
  })
  const inView = height !== undefined
  const first = inView ? Math.max(0, at - height + 1) : 0
  const shown = names.slice(first, inView ? first + height : undefined)
  if (!shown.length) return <text fg={color("dim")}>no files</text>
  return (
    <box>
      {shown.map((name, i) => {
        const on = inView && first + i === at
        const fg = color(on ? "accent" : "foreground")
        return (
          <text key={name} wrapMode="none" truncate fg={fg} onMouseDown={() => pick(name)}>
            {on ? "▸ " : "  "}{name}
          </text>
        )
      })}
    </box>
  )
}
""",
}
"""The skeleton of a widget that is a folder with a ``ui.tsx``: the source of each file."""

THEME_TEMPLATE = '''"""__NAME__: a dark theme; only background, foreground and accent are required."""

__version__ = "1.0"
__api__ = "3"
__tags__ = ["theme"]


def register(minimal):
    minimal.register_theme("__NAME__", dark=True, background="#1e2228", foreground="#c8ccd4", accent="#61afef")
'''

TEMPLATES = {
    "extension": EXTENSION_TEMPLATE,
    "tool": TOOL_TEMPLATE,
    "widget": WIDGET_TEMPLATE,
    "theme": THEME_TEMPLATE,
}
"""The skeleton of each kind, with ``__NAME__`` where the name goes."""

PROMPT = (
    "To create or change an extension, tool, widget or theme: ext_search first, ext_list to see what is installed, "
    "ext_new (or ext_template), edit, ext_check, ext_bump on every change, reload_extensions, then ext_catalogue_row "
    "and ext_publish if asked. Read ext_api for the API and the conventions (every knob a typed setting with a schema, "
    "read_only tools when safe, __tags__, panels made of minimal.api.ui, a ui.tsx only for what those cannot draw); "
    "keep state in minimal.data_dir(). ext_remove deletes an extension you created."
)

SECRET_ENV = ("ANTHROPIC_API_KEY", "OPENAI_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY", "BRAVE_API_KEY")
"""Variables ``ext_check`` withholds from the process that loads the checked item."""

# --- vendored tags ---
TAGS = (
    "git",
    "ui",
    "safety",
    "context",
    "agents",
    "provider",
    "theme",
    "diagnostics",
    "workflow",
    "docker",
    "files",
    "github",
    "search",
    "integration",
    "sandbox",
)
"""The marketplace's ``__tags__``."""
# --- end vendored tags ---

FEATURES = {"minimal.component": (3, 0), "minimal.panel": (3, 0), "ui.view": (3, 0)}
"""Calls and the API that added them: an item using one declares at least that ``__api__``. What 2.x had is in 3.0."""

REMOVED = {
    "register_widget": "a panel of minimal.api.ui components, or a folder with a ui.tsx",
    "register_css": "minimal.register_theme",
    "ui.screen": "ctx.ui.view",
    "ctx.widget": "ctx.invalidate() to redraw the panels",
    "ctx.focus_widget": "ctx.ui.view, which has the keyboard",
    "ctx.focus_composer": "nothing: the prompt has the keyboard whenever no view or dialog is open",
}
"""Calls API 3.0 no longer has, and what to use instead."""

INTERFACE_IMPORT = re.compile(r"""^import\b[^"';]*["']([^"']+)["']""", re.M)
"""An import of a ``ui.tsx``; group 1 is the module."""

INTERFACE_MODULES = re.compile(r"react(/.*)?|minimal/ui|@opentui/(core|react)|\.\.?/.*")
"""What a ``ui.tsx`` may import (``fullmatch``)."""

EXPORT = re.compile(r"^export\s+(?:async\s+)?(?:function|const|let|class)\s+(\w+)", re.M)
EXPORT_LIST = re.compile(r"^export\s*\{([^}]*)\}", re.M)
EXPORT_ALL = re.compile(r"^export\s*\*", re.M)

GUIDE = '''# Writing for API 3 (the rules the marketplace follows)

Header: a one-line module docstring, `__version__ = "1.0"` (bump it on every change: minor when additive, major when a
setting, command or behaviour was renamed or removed), `__api__ = "3"` (`"3.N"` only for something 3.N added; 2.x is
refused), `__tags__` from: git ui safety context agents provider theme diagnostics workflow docker files github search
integration sandbox.

Settings: every user-facing knob (limit, pattern, message, threshold, glyph, enable/disable) is a validated setting whose
default is what the item does without any:

    DEFAULTS = {"enabled": True, "rows": 12}
    SCHEMA = {
        "enabled": {"description": "Show the panel; false registers nothing."},
        "rows": {"description": "Most rows listed.", "min": 1, "max": 200},   # also: "enum": [...]
    }
    settings = minimal.declare_settings(DEFAULTS, SCHEMA)    # read-only mapping; /ext settings <id> lists them

A value outside the schema is a load error naming `extensions.settings.<id>.<key>`; the default stays. Settings a schema
cannot check (patterns, formats) are validated in `register` or at use: raise ValueError saying what is wrong and how
to fix it, never crash on them.

Tools: `minimal.register_tool(name=, run=, description=, input_schema=, confirm=False, read_only=False)`; `run(input, ctx)`
returns text (or text/image blocks) and raises ValueError with the fix for bad input. `read_only=True` only when the
tool changes nothing and is thread-safe: a run of such calls in one reply executes concurrently; `read_only` and
`confirm` may be functions `(input, ctx) -> bool` for a tool that reads for some inputs and writes for others, and
`subject_key="field"` names the input field a permission rule matches. During long work call
`ctx.progress("one line")` (and `ctx.progress(None)` after). Other ctx helpers: `ctx.notify(text, kind)`,
`ctx.complete_text(prompt)` for a one-shot model answer, `ctx.usage`, `ctx.context_window`, `ctx.max_turns`,
`ctx.reasoning_effort`, `ctx.git()`, `ctx.keybindings()`, `ctx.fork()`/`ctx.truncate(i)`, `ctx.session_info()`. Report a
non-fatal problem at load with `minimal.report_problem(text)`; `minimal.set_command_wrapper(fn)` rewrites the argv of
every `bash` call (sandboxes).

State: `register` writes and spawns nothing; call `minimal.data_dir()` (and read your files) on first use, and write
state atomically (a temp file, then `os.replace`).

UI, the first of these that is enough:

1. Ask or show: `ctx.ui.ask`, `choose`, `ask_text`, `pick(title, [(value, label, detail)], preview=)` (filtered list),
   `overlay(text, title)` (scrollable text); all take `timeout=` seconds.
2. A panel: `@minimal.panel("name", area=, order=, title="HEADING", collapsible=True, interval=0)` on `render(ctx)`
   (`register_panel(name, render, ...)` is the same). Areas: header (in place of the logo) top bottom sidebar left
   footer. It returns `None` (hidden), lines (a line is a string, `(text, style)` or a list of those) or a component of
   `from minimal.api import ui`:

       ui.column(*children)  ui.row(*children)  ui.text(lines)  ui.markdown(source)  ui.code(source, path="", start=1)
       ui.diff(unified, path="")  ui.progress(value, total=1.0, label="", style="accent")  ui.table(rows, header=False)
       ui.chart(values, label="", style="accent")  ui.button(label, on_click, key="")
       ui.grid(cells, columns, on_click=None, key="grid")

   Children may be lines or `None`. `on_click(ctx)` (`on_click(ctx, index)` in a grid) runs on a thread of its own, also
   during a turn; then the panel is redrawn. Buttons with the same label need a `key` each. Keep render fast;
   `ctx.invalidate()` redraws after a change. Styles: `bold`, `muted`, `dim`, `success`, `warning`, `error`, `$name`
   theme colours (`$accent`, `$code`), `#rrggbb`.
3. The whole screen: `ctx.ui.view(render, title, interval=0)` in a command shows what a panel can return until Esc.
   It raises RuntimeError under `minimal -p`.
4. A widget that is a folder, `__init__.py` and `ui.tsx` (`ext_new`/`ext_template` with `ui=true`), only for what 2 and
   3 cannot do: keys in a view, animation, a layout of its own. Python owns data and decisions, `ui.tsx` only draws.
   `minimal.component("Name", props, on_event, key="")`, returned like any component, draws what `ui.tsx` exports as
   `Name`; `props` are JSON. It also gets `send(value)` (runs `on_event(ctx, value)`), `close(value)` (ends the view,
   which returns `value`; nothing in a panel), `width` and `height` (undefined in a panel). Import only `react`,
   `@opentui/core` types, the folder's files and `minimal/ui`: `Button({label, press})`, `Card({title, right})`,
   `Lines({lines})`, `Pieces({line})`, `Spinner({fg})`, `Source`, `useColors()("accent")`, `useClock(fps, running)`,
   `useSyntax()`, `useKeys((key) => used)` (views only), `isKey(key, "ctrl+x")`, types `Drawn<Props>` and `Styled`.
   Elements: `<box>` `<text>` `<span>` (in a text) `<scrollbox>` `<input>`; text goes inside `<text>`. ext_check does
   not compile `ui.tsx`: after the reload, have the user confirm that it draws.

Also `minimal.register_status(name, render)` (status line) and `minimal.register_renderer(kind, render)` for
`fence:<language>`, `blockquote:alert` or `tool:<name>`: `render(ctx, block)` returns what a panel can, without clicks.

Keys: `minimal.register_keybinding("ctrl+o", run, "description", name="x")` or `@minimal.keybinding("ctrl+o", ...)`;
`run(ctx)` may use `ctx.ui`. Make the key a setting so the user can change or drop it.

Metadata that helps users: `__depends__` / `__conflicts__` (other item ids), `__dependencies__` (pip requirements).

Check with ext_check (it also lints the rules above), then ext_bump, reload_extensions.
'''
"""The conventions of API 3, returned by ``ext_api`` before the source."""

DEFAULTS = {"check_timeout": CHECK_TIMEOUT, "default_scope": "global", "lint": True, "prompt": PROMPT, "guide": True}

SCHEMA = {
    "check_timeout": {"description": "Seconds ext_check waits for `minimal ext check`.", "min": 1, "max": 1800},
    "default_scope": {"description": "Where ext_new writes when the model gives no scope.", "enum": ["global", "project"]},
    "lint": {"description": "Make ext_check also lint tags, api/feature mismatches, settings schemas and ui.tsx."},
    "prompt": {"description": "System-prompt note about the creator workflow (empty: none)."},
    "guide": {"description": "Put the API 3 conventions before the source in ext_api's answer."},
}


def _kind(kind):
    if not isinstance(kind, str) or kind not in CATEGORIES:
        raise ValueError(f"unknown kind {kind!r}; use one of: {', '.join(CATEGORIES)}")
    return kind


def _name(name):
    if not isinstance(name, str) or not NAME_RE.fullmatch(name):
        raise ValueError(f"invalid name {name!r}: use lowercase letters, digits and _, not starting with _")
    return name


def _roots(cwd):
    """The two extensions folders: ``(scope, path)`` for the global one and the project's."""
    return [("global", Path.home() / ".minimal" / "extensions"), ("project", Path(cwd) / ".minimal" / "extensions")]


def _resolve(path, cwd):
    return Path(cwd, Path(path).expanduser())


def _entry_file(path):
    """The module holding an item's metadata: the file, or a package's ``__init__.py``."""
    return path / "__init__.py" if path.is_dir() else path


def _category_of(path):
    return path.parent.name if path.parent.name in SUBFOLDERS else "extensions"


def _description(entry):
    """First docstring line of ``entry``; ``""`` if unreadable or none."""
    try:
        doc = ast.get_docstring(ast.parse(entry.read_text(encoding="utf-8")))
    except (OSError, SyntaxError, ValueError):
        return ""
    return doc.strip().splitlines()[0] if doc and doc.strip() else ""


def _version(entry):
    """``__version__`` of ``entry``; ``"?"`` if unreadable or none."""
    try:
        tree = ast.parse(entry.read_text(encoding="utf-8"))
    except (OSError, SyntaxError, ValueError):
        return "?"
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "__version__" for t in node.targets):
            if isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
                return node.value.value
    return "?"


def _items(folder):
    """The items directly in ``folder``: ``(category, path)``, files and packages, without ``_`` or ``.`` names."""
    found = []
    for category, base in [("extensions", folder), *[(sub, folder / sub) for sub in SUBFOLDERS]]:
        if not base.is_dir():
            continue
        for path in sorted(base.iterdir()):
            if path.name.startswith(("_", ".")):
                continue
            if category == "extensions" and path.name in SUBFOLDERS:
                continue
            if (path.is_file() and path.suffix == ".py") or (path.is_dir() and (path / "__init__.py").is_file()):
                found.append((category, path))
    return found


def _api_tuple(text):
    """``"2.3"`` as ``(2, 3)``; ``None`` if it is not ``major[.minor]``."""
    parts = str(text).split(".")
    if len(parts) > 2 or not all(part.isdigit() for part in parts):
        return None
    return int(parts[0]), int(parts[1]) if len(parts) == 2 else 0


def _constants(tree, *names):
    """The values of the top-level assignments to ``names`` (``ast.literal_eval``; missing or unreadable ones left out)."""
    found = {}
    for node in tree.body:
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id in names:
                    try:
                        found[target.id] = ast.literal_eval(node.value)
                    except ValueError:
                        pass
    return found


def _called(func, names):
    """The one of ``names`` (``ui.view``) that the called ``func`` (``ctx.ui.view``) ends with; ``None`` if none."""
    dotted = f".{ast.unparse(func)}"
    return next((name for name in names if dotted.endswith(f".{name}")), None)


def _exports(interface):
    """The names a ``ui.tsx`` exports; ``None`` if it re-exports another file's, which are not read."""
    if EXPORT_ALL.search(interface):
        return None
    listed = (part for names in EXPORT_LIST.findall(interface) for part in names.split(",") if part.strip())
    return {*EXPORT.findall(interface), *(part.split()[-1] for part in listed)}


def lint(source, *modules, interface=None):
    """``(problems, notes)`` for an item's source: problems fail or break a marketplace rule, notes are advice.

    ``modules`` are the sources of a folder's other Python files and ``interface`` is its ``ui.tsx``.

    Problems: ``__tags__`` that is not a list of marketplace tags, an ``__api__`` lower than the :data:`FEATURES` the
    code uses, calls in :data:`REMOVED`, components that no ``ui.tsx`` exports, and imports a ``ui.tsx`` cannot have.
    Notes: ``declare_settings`` without a schema, panels without ``title``, tools that say neither ``read_only`` nor
    ``confirm``, and Textual.
    """
    try:
        trees = [ast.parse(text) for text in (source, *modules)]
    except SyntaxError as e:
        return [f"syntax error at line {e.lineno} ({(e.text or '').strip()}): {e.msg}"], []
    problems, notes = [], []
    meta = _constants(trees[0], "__api__", "__tags__")
    if "__tags__" in meta:
        tags = meta["__tags__"]
        bad = [tag for tag in tags if tag not in TAGS] if isinstance(tags, list) else None
        if bad is None or bad:
            problems.append(f"__tags__ must be a list of marketplace tags ({' '.join(TAGS)}); got {tags!r}")
    else:
        notes.append(f"add __tags__ = [...] with tags from: {' '.join(TAGS)}")
    exports = set() if interface is None else _exports(interface)
    used = set()
    for node in (node for tree in trees for node in ast.walk(tree)):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            imported = [node.module or ""] if isinstance(node, ast.ImportFrom) else [alias.name for alias in node.names]
            if any(name.split(".")[0] == "textual" for name in imported):
                notes.append("minimal does not draw with Textual: use minimal.api.ui, or a folder with a ui.tsx")
            continue
        if not isinstance(node, ast.Call):
            continue
        if removed := _called(node.func, REMOVED):
            problems.append(f"{removed} was removed in API 3.0: use {REMOVED[removed]}")
        feature = _called(node.func, FEATURES)
        if feature:
            used.add(feature)
        if feature == "minimal.component" and node.args and isinstance(node.args[0], ast.Constant):
            name = node.args[0].value
            if interface is None:
                problems.append(f"component {name!r} needs a folder with a ui.tsx next to its __init__.py")
            elif exports is not None and name not in exports:
                problems.append(f"ui.tsx does not export the component {name!r}")
        func = node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", "")
        keywords = {k.arg for k in node.keywords}
        if func == "declare_settings":
            if len(node.args) < 2 and "schema" not in keywords:
                notes.append("declare_settings has no schema: describe and bound each setting with SCHEMA")
        elif func in ("register_tool", "tool"):
            if not keywords & {"read_only", "confirm"}:
                notes.append("a tool says neither read_only=True (changes nothing, thread-safe) nor confirm: say which")
        elif func == "register_panel" or feature == "minimal.panel":
            if "title" not in keywords:
                notes.append(f"{func} has no title=: give panels a heading the user can collapse")
    for module in INTERFACE_IMPORT.findall(interface or ""):
        if not INTERFACE_MODULES.fullmatch(module):
            problems.append(f"ui.tsx imports {module!r}: use only react, minimal/ui, @opentui/core and its own files")
    api = _api_tuple(meta.get("__api__", ""))
    newer = sorted(feature for feature in used if api is not None and FEATURES[feature] > api)
    if newer:
        needed = ".".join(map(str, max(FEATURES[feature] for feature in newer)))
        problems.append(
            f'__api__ is "{meta["__api__"]}" but the code uses API {needed} features ({", ".join(newer)}): '
            f'set __api__ = "{needed}"'
        )
    return list(dict.fromkeys(problems)), list(dict.fromkeys(notes))


def _lint_item(path):
    """:func:`lint` of the item at ``path``, a file or a folder."""
    entry = _entry_file(path)
    modules, interface = [], None
    if path.is_dir():
        skipped = {"__pycache__", "node_modules"}
        modules = [
            file.read_text(encoding="utf-8")
            for file in sorted(path.rglob("*.py"))
            if file != entry and not skipped & set(file.relative_to(path).parts)
        ]
        if (path / "ui.tsx").is_file():
            interface = (path / "ui.tsx").read_text(encoding="utf-8")
    return lint(entry.read_text(encoding="utf-8"), *modules, interface=interface)


def _skeleton(input):
    """What ``kind`` and ``ui`` ask for: the source of a file, or of each file of a folder by name."""
    kind = _kind(input.get("kind"))
    if not input.get("ui"):
        return TEMPLATES[kind]
    if kind != "widget":
        raise ValueError("ui goes with kind 'widget' only")
    return INTERFACE_TEMPLATE


def ext_new(input, ctx, settings=DEFAULTS):
    """Write a skeleton extension, tool, widget or theme into the extensions folder: a file, or a folder with ``ui``."""
    kind, name, scope = _kind(input.get("kind")), _name(input.get("name")), input.get("scope", settings["default_scope"])
    skeleton = _skeleton(input)
    if scope not in ("global", "project"):
        raise ValueError("scope must be 'global' or 'project'")
    root = dict(_roots(ctx.cwd))[scope]
    category = CATEGORIES[kind]
    folder = (root if category == "extensions" else root / category) / name
    file = folder.with_name(f"{name}.py")
    for path in (file, folder):  # minimal refuses a name that is both
        if path.exists():
            raise ValueError(f"{path} exists; edit it instead")
    if isinstance(skeleton, str):
        created, files = str(file), {file: skeleton}
    else:
        created = f"{folder} ({', '.join(skeleton)})"
        files = {folder / part: source for part, source in skeleton.items()}
    file.parent.mkdir(parents=True, exist_ok=True)
    for path, source in files.items():
        path.parent.mkdir(exist_ok=True)
        path.write_text(source.replace("__NAME__", name), encoding="utf-8")
    return f"Created {created}. Edit it, run ext_check, then reload_extensions."


def ext_template(input, ctx):
    """The skeleton of a kind, with ``__NAME__`` where the name goes; writes nothing."""
    skeleton = _skeleton(input)
    if isinstance(skeleton, str):
        return skeleton
    return "\n".join(f"=== {part} ===\n{source}" for part, source in skeleton.items())


def ext_check(input, ctx, settings=DEFAULTS):
    """Run ``minimal ext check`` on a file or folder, then :func:`lint` it; return the report."""
    path = _resolve(input["path"], ctx.cwd)
    if not path.exists():
        raise ValueError(f"{path} does not exist")
    timeout = settings["check_timeout"]
    try:
        result = subprocess.run(
            [sys.executable, "-m", "minimal", "ext", "check", str(path)],
            capture_output=True,
            text=True,
            timeout=timeout,
            cwd=ctx.cwd,
            env={key: value for key, value in os.environ.items() if key not in SECRET_ENV},
        )
    except subprocess.TimeoutExpired:
        raise RuntimeError(
            f"ext check timed out after {timeout}s; raise the check_timeout setting if the item is slow to load"
        ) from None
    if result.returncode != 0:
        raise RuntimeError((result.stdout + result.stderr).strip() or f"ext check exited with {result.returncode}")
    report = result.stdout.strip()
    if not settings["lint"] or not _entry_file(path).is_file():
        return report
    problems, notes = _lint_item(path)
    lines = [f"LINT {problem}" for problem in problems] + [f"note {note}" for note in notes]
    if problems:
        raise RuntimeError("\n".join([report, *lines]))
    return "\n".join([report, *lines])


def ext_api(input, ctx, settings=DEFAULTS):
    """The conventions of API 3 and the source of ``minimal.api``, the authoritative API, headed by its version."""
    guide = GUIDE + "\n" if settings["guide"] else ""
    return f"# minimal extension API {API_VERSION}\n{guide}" + inspect.getsource(minimal.api)


def ext_list(input, ctx):
    """One line per extension, tool, widget and theme in the global and project extensions folders."""
    scope = input.get("scope", "all")
    if scope not in ("global", "project", "all"):
        raise ValueError("scope must be 'global', 'project' or 'all'")
    lines = []
    for where, root in _roots(ctx.cwd):
        if scope not in (where, "all"):
            continue
        for category, path in _items(root):
            name = path.stem if path.is_file() else path.name
            entry = _entry_file(path)
            lines.append(f"{where} {category}/{name} {_version(entry)} — {_description(entry)} {path}")
    return "\n".join(lines) or "No extensions found."


def ext_bump(input, ctx):
    """Raise the top-level ``__version__`` of an item (minor by default) and return ``old -> new``."""
    part = input.get("part", "minor")
    if part not in ("minor", "major"):
        raise ValueError("part must be 'minor' or 'major'")
    path = _resolve(input["path"], ctx.cwd)
    entry = _entry_file(path)
    if not entry.is_file():
        raise ValueError(f"{entry} does not exist")
    source = entry.read_text(encoding="utf-8")
    match = VERSION_RE.search(source)
    if match is None:
        raise ValueError('set __version__ = "1.0" first')
    major, minor = int(match.group(1)), int(match.group(2))
    old = f"{major}.{minor}"
    new = f"{major + 1}.0" if part == "major" else f"{major}.{minor + 1}"
    entry.write_text(source[: match.start()] + f'__version__ = "{new}"' + source[match.end() :], encoding="utf-8")
    return f"{old} -> {new}"


def ext_remove(input, ctx):
    """Delete an extension file or package folder from the global or project extensions folder."""
    path = _resolve(input["path"], ctx.cwd).resolve()
    if not path.name.startswith((".", "_")):
        for _, root in _roots(ctx.cwd):
            root = root.resolve()
            is_item = (path.parent == root and path.name not in SUBFOLDERS) or (
                path.parent.parent == root and path.parent.name in SUBFOLDERS
            )
            if is_item:
                if not path.exists():
                    raise ValueError(f"{path} does not exist")
                if path.is_dir():
                    shutil.rmtree(path)
                else:
                    path.unlink()
                return f"Removed {path}. Call reload_extensions."
    raise ValueError(
        f"only extensions under ~/.minimal/extensions or ./.minimal/extensions can be removed; {path} is not one"
    )


def ext_catalogue_row(input, ctx):
    """The marketplace README catalogue row for an item about to be published."""
    path = _resolve(input["path"], ctx.cwd)
    if not path.exists():
        raise ValueError(f"{path} does not exist")
    name = path.name if path.is_dir() else path.stem
    category = _category_of(path)
    description = _description(_entry_file(path))
    if not description:
        raise ValueError(f"{path}: add a module docstring; its first line is the description")
    ident = name if category == "extensions" else f"{category}/{name}"
    location = f"{category}/{name}/" if path.is_dir() else f"{category}/{name}.py"
    return f"| `{ident}` | `{location}` | {description} |"


def create(args, ctx):
    """/create <kind> <name> [description…]: ask the model to build one."""
    words = args.split(None, 2)
    if len(words) < 2:
        raise ValueError(f"usage: /create <{'|'.join(CATEGORIES)}> <name> [description…]")
    kind, name = _kind(words[0]), _name(words[1])
    description = words[2] if len(words) > 2 else "ask me what it should do"
    ctx.queue_user_message(f"Create a minimal {kind} named {name}: {description}. Follow the creator workflow.")


def register(minimal):
    settings = minimal.declare_settings(DEFAULTS, SCHEMA)
    kinds = {"type": "string", "enum": list(CATEGORIES), "description": "What to create"}
    ui = {"type": "boolean", "description": "For a widget minimal.api.ui cannot draw: a folder with a ui.tsx (React)"}
    path = {"type": "string", "description": "A file or package folder, relative to the project or absolute"}
    minimal.register_tool(
        name="ext_new",
        run=lambda input, ctx: ext_new(input, ctx, settings),
        description="Create a skeleton extension, tool, widget or theme in ~/.minimal/extensions (or the project's). "
        "Refuses to overwrite.",
        input_schema={
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "Lowercase letters, digits and _"},
                "kind": kinds,
                "ui": ui,
                "scope": {"type": "string", "enum": ["global", "project"], "description": f"Default: {settings['default_scope']}"},
            },
            "required": ["name", "kind"],
        },
        confirm=True,
        subject_key="name",
    )
    minimal.register_tool(
        name="ext_template",
        run=ext_template,
        read_only=True,
        description="Return the skeleton source of an extension, tool, widget or theme without writing anything.",
        input_schema={"type": "object", "properties": {"kind": kinds, "ui": ui}, "required": ["kind"]},
    )
    minimal.register_tool(
        name="ext_check",
        run=lambda input, ctx: ext_check(input, ctx, settings),
        read_only=False,  # it loads the checked item, which runs that item's code
        description="Validate an extension file or folder (`minimal ext check`, which loads the item and so runs its "
        "code; then a lint of tags, __api__, settings schemas, removed calls and ui.tsx, which it does not compile); "
        "an error result lists the problems, `note` lines are advice.",
        input_schema={"type": "object", "properties": {"path": path}, "required": ["path"]},
    )
    minimal.register_tool(
        name="ext_api",
        run=lambda input, ctx: ext_api(input, ctx, settings),
        read_only=True,
        description="Return the conventions of the current API (settings, tools, panels, components, views, ui.tsx, "
        "keys) and the source of minimal.api: the authoritative public API for extensions.",
        input_schema={"type": "object", "properties": {}},
    )
    minimal.register_tool(
        name="ext_list",
        run=ext_list,
        read_only=True,
        description="List the installed extensions, tools, widgets and themes: scope, id, version, description, path.",
        input_schema={
            "type": "object",
            "properties": {"scope": {"type": "string", "enum": ["global", "project", "all"], "description": "Default: all"}},
        },
    )
    minimal.register_tool(
        name="ext_bump",
        run=ext_bump,
        description="Raise an item's __version__ (minor by default). Do it on every change.",
        input_schema={
            "type": "object",
            "properties": {"path": path, "part": {"type": "string", "enum": ["minor", "major"]}},
            "required": ["path"],
        },
        confirm=True,
        subject_key="path",
    )
    minimal.register_tool(
        name="ext_remove",
        run=ext_remove,
        description="Delete an extension file or package folder from ~/.minimal/extensions or ./.minimal/extensions "
        "(refuses anything else, unlike `rm`).",
        input_schema={"type": "object", "properties": {"path": path}, "required": ["path"]},
        confirm=True,
        subject_key="path",
    )
    minimal.register_tool(
        name="ext_catalogue_row",
        run=ext_catalogue_row,
        read_only=True,
        description="Return the marketplace README catalogue row for an item about to be published.",
        input_schema={"type": "object", "properties": {"path": path}, "required": ["path"]},
    )
    minimal.register_command("create", create, description="ask the model to create an extension, tool, widget or theme")
    if settings["prompt"]:
        minimal.append_system_prompt(settings["prompt"])
