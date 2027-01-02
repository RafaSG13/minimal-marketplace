<p align="center">
  <img src="https://raw.githubusercontent.com/RafaSG13/Minimal/main/assets/brand/banner-marketplace.svg?sanitize=true" alt="minimal marketplace" width="100%">
</p>

<p align="center">
  <a href="https://github.com/RafaSG13/minimal-marketplace/actions/workflows/check.yml"><img src="https://img.shields.io/github/actions/workflow/status/RafaSG13/minimal-marketplace/check.yml?branch=main&style=flat-square&label=check&labelColor=111111&color=3a3a3a" alt="Check status"></a>
  <a href="https://pypi.org/project/mnml-agent/"><img src="https://img.shields.io/pypi/v/mnml-agent?style=flat-square&label=minimal&labelColor=111111&color=3a3a3a" alt="minimal on PyPI"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-3a3a3a?style=flat-square&labelColor=111111" alt="MIT License"></a>
</p>

# minimal-marketplace

Extensions, tools, widgets and themes for [minimal](https://github.com/RafaSG13/Minimal), the terminal coding-agent harness. This is minimal's default marketplace: `/ext` lists it out of the box.

Requires minimal 2.0 or later: the catalogue targets extension API 3.0. An item written for a newer API than your minimal provides is not offered as is: `/ext` installs the newest older version of it that your minimal can run, so an older minimal gets the newest version written for its API. Themes also take per-colour `overrides`.

## Layout

The repository is flat: one top-level folder per item category.

```
extensions/    general extensions
themes/        colour themes
tools/         tools for the model
widgets/       interface components, panels and header logos
```

Each category holds `<name>.py` files or `<name>/` package folders. `/ext` lists these four folders and installs into `~/.minimal/extensions/` (extensions) or its `themes/`, `tools/` and `widgets/` subfolders, or the same under a project's `./.minimal/extensions/`.

## Use

Install minimal, terminal UI included:

```bash
uv tool install mnml-agent
uv tool install 'mnml-agent[all]'   # also Gemini and OpenAI-compatible servers
```

Then run `minimal` and, inside it:

```
/ext                         pick a marketplace and a category, then tick items to install, update or remove
/ext list                    installed items, by scope and category
/ext search <query> [category]  search every marketplace by name, description or tag
/ext publish <path> [name]   propose a file or package folder: pushes a publish/<name>-<timestamp> branch and opens a pull request
/theme [name]                switch to an installed theme
```

Each item can go into your global folder (`~/.minimal/extensions/`, every project) or the current project's (`./.minimal/extensions/`, loaded after `/trust`). Before installing globally, minimal shows a static scan of what the code can do and asks. If an item declares third-party packages, `/ext` offers to install them into minimal's Python.

## Catalogue

The paths below are the marketplace folders.

### Extensions

| Item | Path | What it does |
| ---- | ---- | ------------ |
| `agents` | `extensions/agents.py` | Named agents from Markdown files: `<name>.md` under `~/.minimal/agents/` (and a trusted project's `.minimal/agents/`, which wins) with a `description` and optional `tools`, `model`, `provider`, `reasoning_effort` and `max_turns`; the body is added to its prompt. The model hands them one or more tasks with the tool `agent`; tasks whose agents only read run side by side. Brings `explore`, a read-only code searcher. `/agent` lists them, `/agent <name> <task>` asks for one. |
| `checkpoints` | `extensions/checkpoints.py` | Records your working tree (untracked files included, your index and HEAD untouched) as a git ref before every message; `/undo` restores the files and cuts the conversation back to before that message, `/rewind` picks an older checkpoint, and files created since are deleted only after you confirm. |
| `claude_subscription` | `extensions/claude_subscription.py` | The `claude` provider: a Claude Pro/Max subscription through a browser login instead of an API key (`minimal --login claude`). Thinking and pictures work as with `anthropic`, and it knows the `claude-` context windows; default model and windows are settings. Moves a login kept by an older minimal. |
| `compact` | `extensions/compact.py` | Summarises the history into a new session when the context reaches a threshold (a token count or a fraction of the model's window), also in the middle of a long turn; adds `/compact`. Exchanges kept, summary prompt, model, reasoning effort and toasts are settings; `auto` false leaves only `/compact`. |
| `cost_budget` | `extensions/cost_budget.py` | Session budget in USD: prices each model response (the `usage` price table plus your `prices`), warns once at `warn_at` of the limit and stops further model requests when it is reached; `/budget [<usd>\|off]` shows the spend and changes the limit for the session. Models without a price are not counted and are named. |
| `creator` | `extensions/creator.py` | Has the model create extensions, tools, widgets and themes: API 3 skeletons (settings with schema, panels of components, a folder with `ui.tsx`), the API source and conventions, validation with a lint for API and tags, version bumps, removal, a catalogue row for publishing, and `/create <kind> <name> [description]`. |
| `crystallize` | `extensions/crystallize.py` | Turns commands the model runs again and again into tools, and the calls you deny into `AGENTS.md` rules (`/crystallize`); thresholds, rules file and wording are settings; the generated tools ask before they run (allow them in `permissions.allow` to skip). |
| `hooks` | `extensions/hooks.py` | Runs your shell commands on events: the `hooks` setting lists `{event, command, match?, timeout?}` entries for `tool_call`, `tool_result`, `turn_start`, `turn_end` and `session_start`. A command gets the event as JSON on stdin and `MINIMAL_EVENT`, `MINIMAL_SESSION_ID` and `MINIMAL_TOOL` in its environment, and runs through `ctx.run_process` (so `sandbox` applies). A `tool_call` hook is a guard that fails closed: exit 0 allows, anything else (or a timeout) blocks and tells the model the last line of stderr; the other events only warn. A project's hooks apply after `/trust`. `/hooks` lists them and how each last ended. |
| `ledger` | `extensions/ledger.py` | A sidebar panel of the heaviest tool results in the context, flagging stale reads; `/prune` drops the ones you pick and continues in a new session. |
| `lenses` | `extensions/lenses.py` | Shortens long `bash` output (passing Python test lines, repeated lines, head and tail) and keeps the full text in `.minimal/outputs/`; limits, your own `rules`, saved folder and notes are settings, and `/lenses on\|off` or a key switch it. |
| `lsp` | `extensions/lsp.py` | The tool `lsp(action, path, line, column)`: diagnostics, definition, references, hover and a symbol outline from a language server (pyright, typescript-language-server, gopls, rust-analyzer, or your own), and the file's new errors appended to every `edit`/`write` result within a time budget (never blocks or fails the edit). Servers start on first use, one per language and project root; severity, limits and timeouts are settings. |
| `mcp` | `extensions/mcp.py` | Uses the tools of Model Context Protocol servers (a `command` over stdio, or the `url` of a remote one over Streamable HTTP, with `${ENV}` tokens in its `headers`; no OAuth login) as `mcp__<server>__<tool>`: tool lists are cached so loading starts nothing, a server starts on its first call, a crashed one restarts once, every tool asks first unless the server is `trust_hints` and marks it read-only; `/mcp` lists servers, `/mcp refresh` lists them again. Servers are a deep-merged setting; a project's apply after `/trust`. A server's tools are registered as soon as its first discovery ends, no `/reload` needed. |
| `mermaid` | `extensions/mermaid.py` | Draws `mermaid` code blocks in replies as diagrams. Needs `termaid` (offered on install). |
| `modes` | `extensions/modes.py` | Plan and build modes: investigate read-only and end with a numbered plan, approve it at the gate when you switch to build, and optionally start in a chosen mode (`/mode`, `Shift+Tab`). |
| `pr_review` | `extensions/pr_review.py` | `/review [<pr-number> \| <base>..<head> \| --staged]` and the tool `review_changes`: one reviewer agent per lens (correctness, security, tests, maintainability) and diff chunk, limited to read-only tools; findings are checked against the diff's hunks, de-duplicated, sorted by severity and saved as a Markdown report, and for a pull request it offers to post them as a review. It spends model tokens; lenses, parallelism, chunk size, model and posting are settings. Needs `git`, and `gh` for pull requests. |
| `profiles` | `extensions/profiles.py` | `/profile save <name>` stores the current `ui.*` settings and theme in `data_dir("global")`; `/profile <name>` applies them with `ctx.settings.update(…, scope="global")` and `ctx.set_theme`; `/profile list`, `/profile delete <name>`; built-ins `focus` (no sidebar) and `default` (every `ui.*` key unset). |
| `prompts` | `extensions/prompts.py` | Prompt templates: `<name>.md` files under `~/.minimal/prompts/` (and a trusted project's `.minimal/prompts/`, which wins), with an optional `description:` frontmatter. `/p` picks one from a filterable list with a preview, `/p <name> [args]` sends it; `$ARGUMENTS` and `$1`..`$9` are filled from your arguments, which it asks for when you pick a template that uses them. |
| `providers` | `extensions/providers.py` | The providers `ollama`, `lm_studio` (local, no key) and `openrouter` (`OPENROUTER_API_KEY`) over `openai_compatible`; base URL and default model of each, and which to register, are settings. A local server that is not running fails with how to start it instead of a bare connection error, and an Ollama model that is not pulled says to run `ollama pull`. Needs the `openai` extra. |
| `retry` | `extensions/retry.py` | Retries model requests that fail with rate limits, overloads or network errors. minimal retries transient errors by default since 0.11; this adds fallback providers, extra statuses and match texts, and a live countdown next to the working indicator. |
| `scope_fence` | `extensions/scope_fence.py` | Blocks edits outside the paths you declare, or over a diff budget (`/fence`); messages, exemptions and the budget are settings, with an optional status-line segment and key. |
| `sandbox` | `extensions/sandbox.py` | Runs every `bash` call of the model in an OS sandbox through minimal's command wrapper: reads everywhere except `deny_read` (`~/.ssh`, `~/.aws`, `~/.config/gh`, minimal's keys), writes only in the project, the temp folder and `extra_write`, network off unless `network = "allow"`. Backends `sandbox-exec` (macOS), `bwrap` (Linux) and `docker` (explicit); with none installed bash is refused, never run unsandboxed. `/sandbox` shows the policy, `/sandbox test` proves it. It covers the model's `bash` and every `ctx.run_process` call (API 2.6); the `read`, `write` and `edit` tools and long-lived servers started by `lsp` and `mcp` stay outside it. |
| `sessions` | `extensions/sessions.py` | `/sessions` replaces minimal's plain list with a filterable `ctx.ui.pick` of this project's sessions (title, date, messages, fork parent) and a side pane with the first and last message; typing filters titles and first messages, Enter resumes the session (`/resume <id>`). Two rows at the end show the fork tree and export the highlighted session as Markdown; `/sessions tree`, `/sessions export [id] [path] [--force]`, `/sessions list` and `--all` (every project) do the same from the command line. |
| `skills` | `extensions/skills.py` | Skills: `<name>/SKILL.md` folders under `~/.minimal/skills/` (and a trusted project's `.minimal/skills/`) listed in the system prompt by name and description and loaded by the model with the `skill` tool; `/skills` lists or shows them. Invalid skills are skipped with a warning. |
| `term_title` | `extensions/term_title.py` | Names your terminal window or tab `minimal: <project> [idle\|working]` and puts the old title back on exit (it also notices a branch change between turns). |
| `theme_builder` | `extensions/theme_builder.py` | `/theme_builder <name> <#rrggbb> [dark\|light]` builds a full theme from one accent colour and keeps it across restarts; contrast and hue are settings, and `list`, `delete` and `export` manage the saved themes. |
| `tripwire` | `extensions/tripwire.py` | Re-runs your invariant commands (from `/tripwire` or the `commands` setting) after file changes and tells the model which call broke them; shows progress and can notify when one starts failing. |
| `tui_tools` | `extensions/tui_tools.py` | Runs terminal UIs inside minimal: `/lazygit`, `/lazydocker`, `/yazi`, `/btop`, `/k9s`, `/gh-dash`, `/tig`, `/gitui`, `/lazysql`, `/harlequin`, `/rainfrog`, `/posting`, `/atac`, `/oxker`, `/trippy`, `/bottom`, `/atuin`, `/glow`, `/fzf` (those found on PATH) and your own tools; `/tui` lists them with install hints, says what a git tool changed and puts the files yazi or fzf picked in your message box (`chooser_to_draft`); `/edit` (and an `editor_key`) edits your message in `$EDITOR`; `tell_model` tells the model once that you committed or switched branch, or which files you picked; a key can run a tool directly and a project can add tools. |
| `worklog` | `extensions/worklog.py` | A `plan` checklist and a `note` backlog of loose ends in one panel, kept per project; `/worklog` (alias `/ends`) shows the plan and closes the finished loose ends; panel, glyphs, styles, limits and wording are settings. |

### Tools

| Item | Path | What it does |
| ---- | ---- | ------------ |
| `tools/ask_user` | `tools/ask_user.py` | Lets the model ask you a clarifying question (free text or pick one option) instead of guessing; the option limit and the no-answer text are settings. |
| `tools/ast_grep` | `tools/ast_grep.py` | Structural code search and rewrite through `ast-grep`: `ast_grep_search` (read-only; patterns like `console.log($ARG)`) and `ast_grep_rewrite` (previews the diff; `apply=true` writes and asks first). Limits and timeout are settings. Needs `ast-grep` (`brew install ast-grep`). |
| `tools/background` | `tools/background.py` | Long-running programs for the model: `bg_start` starts a dev server, watcher or build and returns at once or when its output matches `until`; `bg` lists them, reads the end of a log and stops one with everything it started. One program per call and no shell, so a permission rule cannot cover a second command; `sandbox` applies. Panel and `/bg [logs\|stop <id>]`. Everything stops on `/reload` and exit. |
| `tools/delegate` | `tools/delegate.py` | Hands a self-contained task to a fresh agent and returns only its final message; tool allow-list, model, reasoning effort, turn limit and role name, progress while it runs, optionally read-only so several delegates overlap, an optional `cwd` folder; fails with its status instead of hanging. Replaces `tools/subagent`. |
| `tools/docker` | `tools/docker.py` | Docker tools for the model: `docker_ps`, `docker_images`, `docker_logs` (tail, since, regex filter), `docker_inspect`, `docker_stats` and the read-only compose actions (parallel, no prompt), and `docker_exec`, `docker_container` (start/stop/restart) and compose up/down/restart/build (they ask first; no `rm`, `kill`, `down -v`). Output clipping, timeout and log length are settings. Needs Docker. |
| `tools/fs` | `tools/fs.py` | Filesystem tools for the model: `fs_tree`, `fs_stat`, `fs_read_many`, `fs_find` (read-only, parallel) and `fs_mkdir`, `fs_move`, `fs_copy`, `fs_delete` (they ask first; a delete goes to a trash folder you can restore from). Paths stay inside the working folder unless `allow_outside`; output limits, ignored folders and trash are settings. |
| `tools/gh` | `tools/gh.py` | GitHub tools through the `gh` CLI: `gh_pr_view`, `gh_pr_diff` (one file's section on request), `gh_pr_list`, `gh_pr_checks`, `gh_issue_view`, `gh_issue_list`, `gh_run_view` (read-only, parallel) and `gh_pr_comment`, `gh_issue_comment`, `gh_pr_review`, `gh_pr_create` (they ask first; bodies go on stdin). `repo` targets another repository. Needs `gh` signed in. |
| `tools/git` | `tools/git.py` | Git tools for the model: `git_status`, `git_diff`, `git_log`, `git_show`, `git_blame`, `git_branch` (read-only, parallel, no prompt) and `git_add`, `git_commit`, `git_switch` (they ask first; no amend, no `--no-verify`, no history rewriting). Output clipping, timeout, log length, a commit trailer and `mutations` (false removes the three writers) are settings. Needs `git`. |
| `tools/repo_map` | `tools/repo_map.py` | `repo_map`: a compact map of the codebase for the model (each source file with its classes, functions and line numbers; Python by `ast`, JS/TS, Go, Rust, Java and Ruby by regular expression), with `focus` paths first and a size cut. No dependencies; read-only. |
| `tools/run_tests` | `tools/run_tests.py` | `run_tests`: detects pytest, unittest, npm/yarn/pnpm, go or cargo (with `uv run` when there is a lockfile) and returns the exit status, the parsed failing tests and the end of the output; asks first. `command`, timeout and limits are settings. |
| `tools/web` | `tools/web.py` | Searches the web with Brave Search (`web_search`) and reads a page as Markdown, JSON or text (`web_fetch`); one set of timeout, size and User-Agent settings. |
| `tools/worktrees` | `tools/worktrees.py` | `worktree_task`: runs a task in a fresh agent inside its own git worktree and branch `minimal/<name>` (under `.minimal/worktrees/`, kept out of `git status`), commits its changes there and leaves the merge to you; `/worktrees` lists the worktrees and `/worktrees remove <name>` deletes one with its branch. |

### Themes

Install them from `/ext` → Themes and switch with `/theme`.

| Item | Path | What it does |
| ---- | ---- | ------------ |
| `themes/accessible_themes` | `themes/accessible_themes.py` | High-contrast dark and light themes, every text colour at least 4.5:1 (WCAG AA); per-colour `overrides`. |
| `themes/amber` | `themes/amber.py` | Dark palette with a yellow accent. |
| `themes/ayu_mirage` | `themes/ayu_mirage.py` | Ayu Mirage: the soft slate-blue Ayu dark theme with an orange accent. |
| `themes/catppuccin` | `themes/catppuccin.py` | Catppuccin: Mocha, a soft pastel dark theme with a mauve accent, and Latte, the light flavour (`catppuccin`, `catppuccin_latte`). |
| `themes/classic` | `themes/classic.py` | Classic: a neutral editor palette with a blue accent, dark and light (`dark`, `light`). |
| `themes/cyberpunk` | `themes/cyberpunk.py` | Near-black violet with neon pink and cyan. |
| `themes/dracula` | `themes/dracula.py` | The classic purple-and-pink dark theme. |
| `themes/everforest` | `themes/everforest.py` | Everforest: comfortable green-tinted dark theme with warm, low-glare colours. |
| `themes/forest` | `themes/forest.py` | Calm dark green with moss and sage tones. |
| `themes/github` | `themes/github.py` | GitHub: the github.com dark and light palettes with a blue accent (`github_dark`, `github_light`). |
| `themes/gruvbox` | `themes/gruvbox.py` | Retro dark theme with warm, earthy colours and a yellow accent. |
| `themes/kanagawa` | `themes/kanagawa.py` | Kanagawa: dark theme inspired by Hokusai's Great Wave, with ink and wave tones. |
| `themes/monokai` | `themes/monokai.py` | Monokai: the vivid Sublime Text dark theme with a green accent. |
| `themes/nord` | `themes/nord.py` | Arctic, north-bluish dark theme. |
| `themes/one_dark` | `themes/one_dark.py` | One Dark: Atom's classic dark theme with a cyan accent. |
| `themes/rose_pine` | `themes/rose_pine.py` | Rosé Pine: a soft dark theme with muted pastels and a rose accent, and Dawn, the light variant on warm parchment (`rose_pine`, `rose_pine_dawn`). |
| `themes/solarized` | `themes/solarized.py` | Solarized: Ethan Schoonover's precision palette, dark and light, with a blue accent (`solarized_dark`, `solarized_light`). |
| `themes/tokyo_night` | `themes/tokyo_night.py` | Deep blue-violet dark theme inspired by Tokyo city lights. |

### Widgets

| Item | Path | What it does |
| ---- | ---- | ------------ |
| `widgets/agent_monitor` | `widgets/agent_monitor/` | Live agent tree in the sidebar (status, model, calls, elapsed), an Activity section (each turn's tool calls as marks, calls per tool as bars) and `/agents` to inspect any agent and interrupt a running one. |
| `widgets/callouts` | `widgets/callouts.py` | Renders GitHub alert blockquotes (`> [!NOTE]`, `[!WARNING]`, …) as coloured callouts. |
| `widgets/changes` | `widgets/changes.py` | One sidebar panel for the session's changes: files read, edited and written with +/− and a diff bar, the coloured diff of this turn's `edit`/`write` calls, and files other tools changed (`bash`, `fs_*`, `git_*`…) picked up from the git state at turn end; `/diff` opens the whole diff in an overlay. |
| `widgets/errors_panel` | `widgets/errors_panel.py` | A sidebar panel with the session's last tool and provider errors, repeat counts, and `/errors clear`. |
| `widgets/git_panel` | `widgets/git_panel.py` | Branch, ahead/behind, staged/unstaged/untracked counts and per-file diff stats, with the project name on top (`show_project`); every part, glyph and style is a setting. Replaces `widgets/project_badge`. |
| `widgets/logo` | `widgets/logo/` | A pixel-art M and the minimal wordmark in the welcome header, optionally with a gradient flowing across it (`animate`); text, colours, alignment and shadow are settings. Replaces `widgets/animated_logo`. |
| `widgets/model_picker` | `widgets/model_picker.py` | `/model` opens a filterable list of the models your provider really offers; favourites, hidden models and sort are settings. |
| `widgets/statusline_kit` | `widgets/statusline_kit.py` | Extra status-line segments (session title, turns, token usage), their order and side, with your own labels, glyphs and styles. |
| `widgets/transcript_minimap` | `widgets/transcript_minimap.py` | One coloured cell per message; click one to scroll to it. |
| `widgets/usage` | `widgets/usage.py` | One panel with the context gauge and prompt-cache hit rate, an input-token sparkline and the session's token totals, plus a `cost` status segment; each request is priced from the model that answered it, and the price table is the `prices` setting. |

### Retired

Each has a last version that only says it is retired. Remove it with `/ext`.

| Item | Path | Instead |
| ---- | ---- | ------- |
| `widgets/style_pack` | `widgets/style_pack.py` | minimal 2.0 draws the gutters, the rounded prompt and the indent of replies itself. |

## Writing an item

### Layout

An item lives in `<category>/`. Each item is either a single `<name>.py` file or a package folder `<name>/` with an `__init__.py` plus helper modules (relative imports such as `from .helpers import X` work). There is no index: each item carries its own metadata. Only the four category folders hold items; anything else next to them (`README.md`, `LICENSE`, `.github/`) does not.

| Category      | Holds                                                        | Installed into (global, or `./.minimal/extensions/…` per project) |
|---------------|--------------------------------------------------------------|-------------------------------------------------|
| `extensions/` | general extensions (commands, providers, hooks, …)           | `~/.minimal/extensions/`                        |
| `themes/`     | colour themes (`minimal.register_theme`)                     | `~/.minimal/extensions/themes/`                 |
| `tools/`      | tools for the model (`minimal.register_tool`)                | `~/.minimal/extensions/tools/`                  |
| `widgets/`    | interface components, panels and header logos (`minimal.register_panel`, `minimal.component`, `minimal.register_logo`) | `~/.minimal/extensions/widgets/` |

Installing keeps the category folder: `widgets/callouts.py` becomes `~/.minimal/extensions/widgets/callouts.py`, id `widgets/callouts`.

```
widgets/
  usage.py                a single-file item
  my_panel/               a package item
    __init__.py           docstring, __version__, __api__, register(minimal)
    render.py             helper module
    ui.tsx                React components, only if it needs them
```

The category only groups items: any item may register anything. A folder and a file with the same name (`x.py` and `x/`) must not both exist in one category.

### Metadata

- **Name:** the file or folder name. Lowercase letters, digits and `_`, not starting with `_`. Unique within its folder. The extension id is `<name>` in `extensions/`, else `<category>/<name>` (e.g. `widgets/usage`).
- **Description:** the first line of the module docstring (required; `__init__.py` for packages).
- **Version:** a top-level `__version__ = "1.0"` string (required). Bump it on every change so installed copies are offered the update.
- **API:** a top-level `__api__ = "3"` string (required): the [minimal API version](https://github.com/RafaSG13/Minimal/blob/main/docs/extensions.md#api-versions) the item is written for. `"3"` runs on any 3.x, `"3.1"` on 3.1 or a later 3.x. minimal does not load an item without it, or one written for another major version, and `/ext` does not install it.
- **Dependencies:** an optional top-level `__dependencies__ = ["termaid>=0.12"]` listing the third-party packages the item imports. `/ext` offers to install the missing ones, and CI installs them before checking the item.
- **Tags:** an optional top-level `__tags__ = ["git", "ui"]`: keywords that `/ext search` and the model's `ext_search` match besides the name and description. Use only these: `git`, `ui`, `safety`, `context`, `agents`, `provider`, `theme`, `diagnostics`, `workflow`, `docker`, `files`, `github`, `search`, `integration`, `sandbox` (CI rejects any other).
- The item must define a top-level `register(minimal)` function. Import only from `minimal.api`; everything else in minimal is internal.
- **Retiring:** a retired item keeps its path and ships one last version: a new `__version__`, `__api__ = "3"`, the docstring `Retired: <reason>. Remove it with /ext.`, and a `register` whose only statement is `minimal.report_problem("<id> is retired: <reason>. Remove it with /ext.")`. Its catalogue row moves to a `### Retired` table after the catalogue (add the section if there is none). CI checks all of it.
- **Shared code:** a block copied into several items sits between `# --- vendored <name> ---` and `# --- end vendored <name> ---` and must equal `scripts/vendored/<name>.py` byte for byte; CI compares them.

A theme needs only `background`, `foreground` and `accent`; minimal derives the other colours:

```python
"""Ocean: deep blue dark theme."""

__version__ = "1.0"
__api__ = "3"


def register(minimal):
    minimal.register_theme("ocean", dark=True, background="#0b1622", foreground="#d0e4f5", accent="#4fc3f7")
```

See minimal's [`extensions/example.py`](https://github.com/RafaSG13/Minimal/blob/main/extensions/example.py) for tools, commands, event hooks and panels, and its [extension guide](https://github.com/RafaSG13/Minimal/blob/main/docs/extensions.md) for the full API.

### Panels and `ui.tsx`

A panel is Python: `@minimal.panel()` on a function that returns styled text or the components of `minimal.api.ui` (tables, charts, progress bars, buttons, grids, Markdown, code, diffs). Use that first. An item that needs more is a package folder with a `ui.tsx`, whose exported React components it returns with `minimal.component(name, props, on_event)`:

- Python keeps the data and decides; `ui.tsx` only draws its props and calls `send(value)`.
- It imports `react`, `minimal/ui` and the folder's own `.ts` and `.tsx` files, nothing from npm. There is no build step.
- `/trust` and the scan before a global install read it like the Python files.

A complete example is in the [extension guide](https://github.com/RafaSG13/Minimal/blob/main/docs/extensions.md#drawing-with-react-uitsx); here, [`widgets/agent_monitor`](widgets/agent_monitor/) has a full-screen view with keys and [`widgets/logo`](widgets/logo/) an animated header. To check the types as CI does, run `npm install` in `ui/` of a [minimal](https://github.com/RafaSG13/Minimal) checkout and `python3 scripts/check_tsx.py <folder>` in the checkout.

### Settings

An item can declare user-tunable settings with defaults:

```python
def register(minimal):
    settings = minimal.declare_settings({"limit": 200_000, "warn": 0.5})
```

Users override them in `settings.json` under `extensions.settings.<id>`:

```json
{ "extensions": { "settings": { "widgets/my_panel": { "limit": 1000000 } } } }
```

Unknown keys and values of the wrong type are reported on reload and the default is kept.

### Good practice

- **Keep state out of the repository.** Save an item's own files under `minimal.data_dir()`, a private folder per project outside the working tree. A file under the project's `.minimal/` can be committed, so a repository could ship it pre-filled.
- **Clean up.** Stop the threads, timers and subprocesses you start in an `minimal.on_dispose(fn)` callback; otherwise every `/reload` leaks them.
- **Fail clearly.** Errors raised by a tool go back to the model as an error result, so say what went wrong and how to fix it.

## Contributing

Before opening a pull request, validate every item from the repository root:

```
minimal ext check --install-deps .
```

It installs the packages the items declare in `__dependencies__`, loads each item of every category folder without a terminal and prints `ok`, `WARN` (an optional module is missing) or `FAIL` per item; it exits non-zero on any `FAIL`. CI runs the same check on every pull request, with minimal's current `main`, so an item that the next minimal API would break fails here before that minimal is released.

Publishing never pushes to `main`; items are added by merging the pull request. Without push access to this repository, fork it and set `MINIMAL_MARKETPLACE` to your fork's URL before `/ext publish`. `/ext publish` puts the item under the category of the folder it comes from (`~/.minimal/extensions/themes/ocean.py` → `themes/`), else in `extensions/`. When you add an item, add its row to the [catalogue](#catalogue) in the same pull request. By contributing an item you agree to license it under the MIT License below.

## License

Licensed under the [MIT License](LICENSE).
