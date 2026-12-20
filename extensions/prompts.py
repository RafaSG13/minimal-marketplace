"""Prompt templates: `/p <name> [args]` sends a saved prompt, with your arguments filled in. Install it with `/ext`.

A template is a Markdown file ``<name>.md`` under ``~/.minimal/prompts/`` or, in a trusted project, ``.minimal/prompts/``
(a project template wins over a global one of the same name). It may start with a frontmatter block that gives the
one-line description shown in the list::

    ---
    description: Review a file with care.
    ---
    Review $1 carefully. Also check: $ARGUMENTS

``$ARGUMENTS`` is replaced by everything typed after the name, ``$1`` to ``$9`` by the words typed (quotes group
words; a missing one becomes empty). ``/p`` opens a filterable list of the templates with a preview, ``/p <name>
args`` sends one at once; a template that uses a placeholder asks for the arguments when you pick it from the list.
The text is queued as your next message, so a ``/command`` in it runs as a command. Nothing is written to disk.
Settings (``/ext settings prompts``): ``global_dir`` and ``project_dir``.

Install it with ``/ext``.
"""

import os
import re
import shlex
from pathlib import Path

__version__ = "1.0"
__api__ = "2.6"
__tags__ = ["workflow"]

DEFAULTS = {"global_dir": "~/.minimal/prompts", "project_dir": ".minimal/prompts"}

SCHEMA = {
    "global_dir": {"description": "Folder of your prompt templates (<name>.md files); ~ is expanded."},
    "project_dir": {"description": "Folder of a trusted project's prompt templates, relative to the working folder."},
}

NAME = re.compile(r"[a-z0-9][a-z0-9_-]*")
PLACEHOLDER = re.compile(r"\$(ARGUMENTS|[1-9])")


def parse_template(path):
    """``(description, body)`` of the template file at ``path``; ``ValueError`` saying what is wrong with it."""
    text = Path(path).read_text(encoding="utf-8", errors="replace")
    lines = text.splitlines()
    description = ""
    if lines and lines[0].strip() == "---":
        try:
            end = next(i for i in range(1, len(lines)) if lines[i].strip() == "---")
        except StopIteration:
            raise ValueError("the frontmatter block is not closed with ---") from None
        for line in lines[1:end]:
            key, sep, value = line.partition(":")
            if sep and key.strip() == "description":
                description = value.strip().strip("\"'")
        lines = lines[end + 1 :]
    return description, "\n".join(lines).strip("\n")


def expand(text, args):
    """``text`` with ``$ARGUMENTS`` replaced by ``args`` and ``$1``..``$9`` by its words (empty when missing)."""
    try:
        words = shlex.split(args)
    except ValueError:
        words = args.split()

    def fill(match):
        key = match.group(1)
        if key == "ARGUMENTS":
            return args
        index = int(key) - 1
        return words[index] if index < len(words) else ""

    return PLACEHOLDER.sub(fill, text)


def scan(folder):
    """``({name: (description, body, path)}, [problem texts])`` of the templates in ``folder``."""
    found, problems = {}, []
    try:
        children = sorted(os.listdir(folder))
    except OSError:
        return found, problems
    for child in children:
        path = Path(folder, child)
        if path.suffix != ".md" or not path.is_file():
            continue
        if not NAME.fullmatch(path.stem):
            problems.append(f"{path}: the name must be lowercase letters, digits, _ and -; skipped")
            continue
        try:
            description, body = parse_template(path)
        except (ValueError, OSError) as e:
            problems.append(f"{path}: {e}; skipped")
            continue
        found[path.stem] = (description, body, path)
    return found, problems


def register(minimal):
    settings = minimal.declare_settings(DEFAULTS, SCHEMA)
    reported = set()
    cache = {}

    def report(problems):
        for problem in problems:
            if problem not in reported:
                reported.add(problem)
                minimal.report_problem(problem)

    def folders(ctx):
        """The template folders in force, global first; the project's only while the project is trusted."""
        out = [Path(os.path.expanduser(settings["global_dir"]))]
        if ctx.project_trusted:
            out.append(Path(ctx.cwd, settings["project_dir"]))
        return out

    def templates(ctx):
        """``{name: (description, body, path)}``: project templates over global ones; cached until a file changes."""
        merged = {}
        for folder in folders(ctx):
            try:
                stamp = tuple((c, os.stat(Path(folder, c)).st_mtime_ns) for c in sorted(os.listdir(folder)) if c.endswith(".md"))
            except OSError:
                stamp = ()
            key = str(folder)
            if key not in cache or cache[key][0] != stamp:
                found, problems = scan(folder)
                report(problems)
                cache[key] = (stamp, found)
            merged.update(cache[key][1])
        return merged

    def complete(args, ctx):
        return [name for name in sorted(templates(ctx)) if name.startswith(args)] if " " not in args else []

    def prompt_command(args, ctx):
        found = templates(ctx)
        name, _, rest = args.strip().partition(" ")
        rest = rest.strip()
        if not name:
            if not found:
                return f"No prompts. Put <name>.md files in {os.path.expanduser(settings['global_dir'])} (or, in a trusted project, {settings['project_dir']})."
            rows = [(n, n, d) if d else (n, n) for n, (d, _, _) in sorted(found.items())]
            name = ctx.ui.pick("Prompts", rows, preview=lambda value: found[value][1])
            if name is None:
                return None
        elif name not in found:
            where = ", ".join(str(f) for f in folders(ctx))
            return f"no prompt {name!r}; /p lists them (folders: {where})"
        body = found[name][1]
        if not rest and PLACEHOLDER.search(body):
            rest = ctx.ui.ask_text(f"Arguments for {name}")
            if rest is None:
                return None
        text = expand(body, rest).strip()
        if not text:
            return f"prompt {name!r} is empty"
        ctx.queue_user_message(text)
        return None

    minimal.register_command("p", prompt_command, description="send a saved prompt: /p [name] [args]", complete=complete)

    report(scan(Path(os.path.expanduser(settings["global_dir"])))[1])
