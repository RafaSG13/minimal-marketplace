"""creator: the tools' confirm/read_only flags, the name rule, where files may be written, the lint vocabulary and the
environment ``ext_check`` hands to the process that loads an item.

The skeletons (files, and the folder with a ``ui.tsx``), ``ext_list``, ``ext_catalogue_row``, ``/create`` and the lint's
api, schema, removed-call and ``ui.tsx`` rules are covered here too.
"""

from __future__ import annotations

import inspect
import os
import subprocess
import sys
import unittest
from unittest import mock

from minimal.api import ui
from minimal.extensions import loader, marketplace

from support import ROOT, ItemTest

ITEM = "extensions/creator.py"
KEYS = ("ANTHROPIC_API_KEY", "OPENAI_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY", "BRAVE_API_KEY")
README_ROW_TOOL = "| `tools/{name}` | `tools/{name}.py` | "
BAD_NAME = "invalid name {!r}: use lowercase letters, digits and _, not starting with _"


class CreatorTest(ItemTest):
    def setUp(self):
        super().setUp()
        self.home = self.tmp / "userhome"
        self.project = self.tmp / "project"
        self.home.mkdir()
        self.project.mkdir()
        patcher = mock.patch.dict(os.environ, {"HOME": str(self.home)})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.app = self.make_app(ITEM, [], cwd=self.project)
        self.module = sys.modules[loader.module_name(ROOT / ITEM)]
        self.global_root = self.home / ".minimal" / "extensions"
        self.project_root = self.project / ".minimal" / "extensions"

    def call(self, tool, **input):
        return self.app.registry.tools[tool].run(input, self.app.context)

    def files(self):
        return sorted(p for p in self.tmp.rglob("*") if p.is_file() and p.suffix == ".py" and "extensions" in p.parts)

    def test_flags_mutating_tools_confirm_and_name_their_target_and_pure_reads_are_read_only(self):
        tools = self.app.registry.tools
        for name, subject in (("ext_new", "name"), ("ext_bump", "path"), ("ext_remove", "path")):
            self.assertIs(tools[name].confirm, True, name)
            self.assertFalse(tools[name].read_only, name)
            self.assertEqual(tools[name].subject_key, subject, name)
        for name in ("ext_template", "ext_api", "ext_list", "ext_catalogue_row"):
            self.assertIs(tools[name].read_only, True, name)
            self.assertFalse(tools[name].confirm, name)
        # it loads the checked item, which runs its code: not a read-only tool
        self.assertFalse(tools["ext_check"].read_only)

    def test_the_guide_has_every_component_with_its_arguments_and_nothing_that_was_removed(self):
        guide = self.module.GUIDE
        for name, fn in inspect.getmembers(ui, inspect.isfunction):
            if name.startswith("_") or fn.__module__ != ui.__name__ or name == "component_of":
                continue
            with self.subTest(name):
                listed = guide.partition(f"ui.{name}(")[2].partition(")")[0]
                params = inspect.signature(fn).parameters.values()
                wanted = [f"*{p.name}" if p.kind is p.VAR_POSITIONAL else p.name for p in params]
                if name == "text":
                    wanted = ["lines"]
                self.assertEqual([part.partition("=")[0].strip() for part in listed.split(",")], wanted)
        taught = [guide, self.module.PROMPT, *(self.call("ext_template", kind=kind) for kind in self.module.CATEGORIES)]
        for gone in ("Textual", "register_widget", "register_css", "ui.screen", '"2.'):
            self.assertFalse([text for text in taught if gone in text], gone)

    def test_the_lint_names_the_api_a_feature_needs(self):
        source = '"""x"""\n__api__ = "3"\n__tags__ = ["ui"]\ndef register(minimal):\n    minimal.report_problem("x")\n'
        self.assertEqual(self.module.lint(source), ([], []))
        with mock.patch.dict(self.module.FEATURES, {"report_problem": (3, 1)}):
            [problem], _ = self.module.lint(source)
            self.assertEqual(
                problem, '__api__ is "3" but the code uses API 3.1 features (report_problem): set __api__ = "3.1"'
            )
            self.assertEqual(self.module.lint(source.replace('"3"', '"3.1"')), ([], []))

    def test_ext_check_fails_on_calls_api_3_removed_even_where_loading_does_not_reach_them(self):
        self.write(
            "old.py",
            '"""Old."""\n__version__ = "1.0"\n__api__ = "3"\n__tags__ = ["ui"]\n\n\ndef register(minimal):\n'
            '    @minimal.command(description="x")\n    def show(args, ctx):\n'
            "        from textual.screen import Screen\n\n"
            "        ctx.ui.screen(Screen)\n        ctx.focus_composer()\n",
        )
        with self.assertRaises(RuntimeError) as caught:
            self.call("ext_check", path="old.py")
        report = str(caught.exception)
        self.assertIn("LINT ui.screen was removed in API 3.0: use ctx.ui.view", report)
        self.assertIn("LINT ctx.focus_composer was removed", report)
        self.assertIn("note minimal does not draw with Textual", report)

    def test_ext_new_with_ui_writes_a_folder_that_passes_the_check_and_loads(self):
        said = self.call("ext_new", name="demo", kind="widget", ui=True)
        folder = self.global_root / "widgets" / "demo"
        self.assertIn(f"Created {folder} (__init__.py, ui.tsx).", said)
        self.assertEqual(sorted(p.name for p in folder.iterdir()), ["__init__.py", "ui.tsx"])
        self.assertFalse([p for p in folder.iterdir() if "__NAME__" in p.read_text()])
        report = self.call("ext_check", path=str(folder))
        self.assertEqual(report.splitlines(), ["ok   widgets/demo 1.0"])

        (self.project / "b.txt").write_text("")
        (self.project / "a.txt").write_text("")
        app = self.make_app(str(folder), [], cwd=self.project, session_id="s2")
        drawn = app.registry.panels["demo"].render(app.context)
        self.assertEqual((drawn.props["name"], drawn.props["props"]), ("Files", {"names": ["a.txt", "b.txt"]}))
        drafts = []
        ui_type = type(app.context.ui)
        with (
            mock.patch.object(ui_type, "set_draft", lambda self, text, *, append=False: drafts.append(text)),
            mock.patch.object(ui_type, "view", lambda self, render, title="": "b.txt"),
        ):
            drawn.on_event(app.context, "a.txt")
            app.registry.commands["demo"].run("", app.context)
        self.assertEqual(drafts, ["@a.txt ", "@b.txt "])

    def test_ui_is_for_widgets_and_a_name_is_a_file_or_a_folder_but_not_both(self):
        for tool in ("ext_new", "ext_template"):
            with self.assertRaisesRegex(ValueError, "^ui goes with kind 'widget' only$"):
                self.call(tool, name="demo", kind="tool", ui=True)
        self.assertEqual(self.files(), [])
        folder = self.global_root / "widgets" / "demo"
        self.call("ext_new", name="demo", kind="widget", ui=True)
        for with_ui in (True, False):
            with self.assertRaisesRegex(ValueError, f"^{folder} exists; edit it instead$"):
                self.call("ext_new", name="demo", kind="widget", ui=with_ui)
        self.call("ext_new", name="plain", kind="widget")
        with self.assertRaisesRegex(ValueError, r"plain\.py exists; edit it instead$"):
            self.call("ext_new", name="plain", kind="widget", ui=True)
        shown = self.call("ext_template", kind="widget", ui=True)
        self.assertIn("=== __init__.py ===\n", shown)
        self.assertIn("=== ui.tsx ===\n", shown)

    def test_ext_check_compares_the_components_of_a_folder_with_its_ui_file(self):
        self.call("ext_new", name="demo", kind="widget", ui=True)
        folder = self.global_root / "widgets" / "demo"
        interface = folder / "ui.tsx"
        good = interface.read_text()
        interface.write_text('import { Box } from "ink"\n' + good.replace("function Files", "function Folders"))
        with self.assertRaises(RuntimeError) as caught:
            self.call("ext_check", path=str(folder))
        self.assertIn("LINT ui.tsx does not export the component 'Files'", str(caught.exception))
        self.assertIn("LINT ui.tsx imports 'ink'", str(caught.exception))
        for exported in ("const Shown = () => null\nexport { Shown as Files }\n", 'export * from "./files.tsx"\n'):
            interface.write_text(exported)
            self.assertNotIn("LINT", self.call("ext_check", path=str(folder)))
        interface.unlink()
        with self.assertRaisesRegex(RuntimeError, "LINT component 'Files' needs a folder with a ui.tsx"):
            self.call("ext_check", path=str(folder))

    def test_the_lint_reads_the_other_modules_of_a_folder(self):
        package = self.project / "pkg"
        package.mkdir()
        (package / "__init__.py").write_text(
            '"""Pkg."""\n__version__ = "1.0"\n__api__ = "3"\n__tags__ = ["ui"]\n\n\ndef register(minimal):\n    pass\n'
        )
        (package / "screens.py").write_text("def show(ctx):\n    ctx.ui.screen(None)\n")
        with self.assertRaisesRegex(RuntimeError, "LINT ui.screen was removed"):
            self.call("ext_check", path="pkg")

    def test_the_widget_skeleton_draws_components_and_its_button_works(self):
        self.call("ext_new", name="demo", kind="widget")
        path = self.global_root / "widgets" / "demo.py"
        app = self.make_app(str(path), [], extra=(ROOT / ITEM,), cwd=self.project, session_id="s2")
        drawn = app.registry.panels["demo"].render(app.context)
        self.assertEqual(drawn.kind, "column")
        [button] = [child for child in drawn.children if child.kind == "button"]
        shown = []
        with mock.patch.object(type(app.context.ui), "overlay", lambda self, text, title="": shown.append(text)):
            button.on_event(app.context)
        self.assertIn("/create  ask the model", shown[0])

    def test_ext_new_only_writes_a_name_that_fits_the_rule_and_only_below_the_extensions_folder(self):
        for name in ("../evil", "evil/../../x", "a/b", "Evil", "_hidden", ".hidden", "my-tool", "two words", "", None, 5, "x\n"):
            with self.subTest(name=name), self.assertRaises(ValueError) as caught:
                self.call("ext_new", name=name, kind="tool")
            self.assertEqual(str(caught.exception), BAD_NAME.format(name))
        self.assertEqual(self.files(), [])
        self.assertIn("Created", self.call("ext_new", name="a1_b2", kind="tool"))
        self.assertEqual(self.files(), [self.global_root / "tools" / "a1_b2.py"])

    def test_ext_new_scope_and_kind_errors_name_the_choices(self):
        with self.assertRaisesRegex(ValueError, "^scope must be 'global' or 'project'$"):
            self.call("ext_new", name="demo", kind="tool", scope="everywhere")
        for kind in ("plugin", None, ["tool"]):  # an unhashable kind is an error message, not a TypeError
            with self.subTest(kind=kind), self.assertRaises(ValueError) as caught:
                self.call("ext_new", name="demo", kind=kind)
            self.assertEqual(str(caught.exception), f"unknown kind {kind!r}; use one of: extension, tool, widget, theme")
        self.assertEqual(self.files(), [])

    def test_ext_new_scope_defaults_to_the_setting_and_the_project_scope_writes_inside_the_project(self):
        self.call("ext_new", name="local_one", kind="extension", scope="project")
        self.assertEqual(self.files(), [self.project_root / "local_one.py"])
        app = self.make_app(ITEM, [], cwd=self.project, settings={"default_scope": "project"}, session_id="s2")
        app.registry.tools["ext_new"].run({"name": "local_two", "kind": "theme"}, app.context)
        self.assertEqual(self.files(), [self.project_root / "local_one.py", self.project_root / "themes" / "local_two.py"])

    def test_ext_new_never_overwrites_and_says_so(self):
        self.call("ext_new", name="demo", kind="tool")
        target = self.global_root / "tools" / "demo.py"
        target.write_text('"""mine"""\n')
        with self.assertRaisesRegex(ValueError, f"^{target} exists; edit it instead$"):
            self.call("ext_new", name="demo", kind="tool")
        self.assertEqual(target.read_text(), '"""mine"""\n')

    def test_ext_remove_refuses_everything_outside_the_two_extension_folders_with_the_reason(self):
        self.call("ext_new", name="demo", kind="tool", scope="project")
        keep = [self.tmp / "outside.py", self.home / "notes.py", self.project / "app.py"]
        for path in keep:
            path.write_text('"""keep"""\n')
        for refused in (*map(str, keep), "../outside.py", str(self.global_root), str(self.project_root / "tools"), "."):
            with self.subTest(path=refused), self.assertRaises(ValueError) as caught:
                self.call("ext_remove", path=refused)
            self.assertRegex(
                str(caught.exception),
                r"^only extensions under ~/\.minimal/extensions or \./\.minimal/extensions can be removed; .+ is not one$",
            )
        self.assertTrue(all(path.exists() for path in keep))
        self.assertIn("Removed", self.call("ext_remove", path=".minimal/extensions/tools/demo.py"))
        self.assertEqual(self.files(), [])

    def test_ext_bump_changes_only_the_version_line(self):
        target = self.project / "item.py"
        target.write_text('"""Item."""\n\n__version__ = "1.9"\n__api__ = "2.3"\n')
        self.assertEqual(self.call("ext_bump", path="item.py"), "1.9 -> 1.10")
        self.assertEqual(self.call("ext_bump", path="item.py", part="major"), "1.10 -> 2.0")
        self.assertEqual(target.read_text(), '"""Item."""\n\n__version__ = "2.0"\n__api__ = "2.3"\n')
        with self.assertRaisesRegex(ValueError, "^part must be 'minor' or 'major'$"):
            self.call("ext_bump", path="item.py", part="patch")

    def test_ext_check_hands_the_checker_no_api_keys_and_keeps_the_rest_of_the_environment(self):
        item = self.project / "item.py"
        item.write_text('"""Item."""\n')
        secrets = {key: f"secret-{key}" for key in KEYS}
        done = subprocess.CompletedProcess([], 0, stdout="ok item", stderr="")
        with (
            mock.patch.dict(os.environ, {**secrets, "KEEP_ME": "yes"}),
            mock.patch("subprocess.run", return_value=done) as run,
        ):
            self.call("ext_check", path="item.py")
        argv, env = run.call_args.args[0], run.call_args.kwargs["env"]
        self.assertEqual(argv, [sys.executable, "-m", "minimal", "ext", "check", str(item)])
        self.assertEqual([key for key in KEYS if key in env], [])
        self.assertEqual(env["KEEP_ME"], "yes")
        self.assertNotIn("shell", run.call_args.kwargs)

    def test_ext_check_errors_say_what_failed_and_what_to_change(self):
        with self.assertRaisesRegex(ValueError, f"^{self.project / 'nope.py'} does not exist$"):
            self.call("ext_check", path="nope.py")
        bad = self.project / "bad.py"
        bad.write_text("def register(minimal:\n")
        with self.assertRaises(RuntimeError) as caught:
            self.call("ext_check", path="bad.py")
        self.assertIn("bad", str(caught.exception))
        slow = subprocess.TimeoutExpired("x", 1)
        with mock.patch("subprocess.run", side_effect=slow), self.assertRaisesRegex(
            RuntimeError, "^ext check timed out after 120s; raise the check_timeout setting if the item is slow to load$"
        ):
            self.call("ext_check", path="bad.py")

    def test_the_lint_accepts_every_tag_the_marketplace_gate_accepts(self):
        sys.path.insert(0, str(ROOT / "scripts"))
        self.addCleanup(sys.path.remove, str(ROOT / "scripts"))
        import check_items

        self.assertEqual(set(self.module.TAGS), set(check_items.TAGS))
        for tag in check_items.TAGS:
            source = f'"""x"""\n__version__ = "1.0"\n__api__ = "3"\n__tags__ = [{tag!r}]\n'
            self.assertEqual(self.module.lint(source)[0], [], tag)
        problems, _ = self.module.lint('"""x"""\n__tags__ = ["nonsense"]\n')
        self.assertEqual(len(problems), 1)
        self.assertIn("github", problems[0])  # the message lists the vocabulary to pick from

    def test_a_check_of_a_file_with_a_new_tag_passes_end_to_end(self):
        item = self.project / "gh_item.py"
        item.write_text(
            '"""Reads PRs."""\n__version__ = "1.0"\n__api__ = "3"\n__tags__ = ["github"]\n\n\n'
            "def register(minimal):\n    pass\n"
        )
        report = self.call("ext_check", path="gh_item.py")
        self.assertNotIn("LINT", report)

    def write(self, name, source):
        path = self.project / name
        path.write_text(source)
        return path

    def test_ext_new_writes_a_valid_skeleton_of_each_kind_and_never_overwrites(self):
        expected = {
            "extension": self.global_root / "demo.py",
            "tool": self.global_root / "tools" / "demo.py",
            "widget": self.global_root / "widgets" / "demo.py",
            "theme": self.global_root / "themes" / "demo.py",
        }
        for kind, path in expected.items():
            self.assertIn(str(path), self.call("ext_new", name="demo", kind=kind))
            lines, ok = marketplace.check([path])
            self.assertTrue(ok, lines)
            self.assertIn('"demo', path.read_text())  # the name replaced __NAME__
            self.assertNotIn("__NAME__", path.read_text())
            with self.assertRaisesRegex(ValueError, "exists; edit it instead"):
                self.call("ext_new", name="demo", kind=kind)

    def test_ext_template_returns_the_skeleton_without_touching_disk(self):
        source = self.call("ext_template", kind="tool")
        self.assertIn("__NAME__", source)
        self.assertIn("register_tool", source)
        self.assertFalse(self.global_root.exists())
        with self.assertRaisesRegex(ValueError, "unknown kind"):
            self.call("ext_template", kind="bogus")

    def test_ext_check_passes_a_valid_file_and_raises_with_the_reason_for_a_broken_one(self):
        self.call("ext_new", name="good", kind="theme")
        self.assertIn("ok", self.call("ext_check", path=str(self.global_root / "themes" / "good.py")))
        self.write("broken.py", '"""Broken."""\n\n__version__ = "1.0"\n\n\ndef register(minimal):\n    pass\n')
        with self.assertRaisesRegex(RuntimeError, "__api__"):
            self.call("ext_check", path="broken.py")  # relative paths are the project's

    def test_ext_api_starts_with_the_version_then_the_conventions_then_the_source(self):
        out = self.call("ext_api")
        head, _, rest = out.partition("\n")
        self.assertRegex(head, r"^# minimal extension API 3\.\d+$")
        self.assertTrue(rest.startswith("# Writing for API 3 "), rest[:40])
        self.assertIn("declare_settings(DEFAULTS, SCHEMA)", rest)
        self.assertIn("data_dir()", rest)
        self.assertIn("read_only=True", rest)
        self.assertLess(rest.index("declare_settings"), rest.index("API_VERSION"))

    def test_ext_list_shows_created_items_of_both_scopes_and_skips_private_names(self):
        self.assertEqual(self.call("ext_list"), "No extensions found.")
        self.call("ext_new", name="demo", kind="extension")
        self.call("ext_new", name="shiny", kind="theme", scope="project")
        (self.global_root / "_helper.py").write_text('"""Private."""\n')
        lines = self.call("ext_list").splitlines()
        self.assertEqual(len(lines), 2, lines)
        self.assertTrue(lines[0].startswith("global extensions/demo 1.0 — demo: one line saying what it does."), lines)
        self.assertTrue(lines[1].startswith("project themes/shiny 1.0 — shiny: a dark theme"), lines)
        self.assertEqual(self.call("ext_list", scope="global").count("\n"), 0)
        self.assertTrue(self.call("ext_list", scope="project").startswith("project themes/shiny"))

    def test_ext_bump_raises_the_version_and_refuses_a_file_without_one(self):
        self.call("ext_new", name="demo", kind="tool")
        path = self.global_root / "tools" / "demo.py"
        self.assertEqual(self.call("ext_bump", path=str(path)), "1.0 -> 1.1")
        self.assertIn('__version__ = "1.1"', path.read_text())
        self.assertEqual(self.call("ext_bump", path=str(path), part="major"), "1.1 -> 2.0")
        self.assertEqual(self.call("ext_bump", path=str(path)), "2.0 -> 2.1")
        bare = self.write("bare.py", '"""No version."""\n')
        with self.assertRaisesRegex(ValueError, "__version__"):
            self.call("ext_bump", path=str(bare))

    def test_ext_bump_edits_a_packages_init(self):
        package = self.global_root / "pkg"
        package.mkdir(parents=True)
        (package / "__init__.py").write_text('"""A package."""\n__version__ = "3.9"\n')
        self.assertEqual(self.call("ext_bump", path=str(package)), "3.9 -> 3.10")

    def test_ext_remove_deletes_a_project_package_and_a_global_file_and_nothing_else(self):
        self.call("ext_new", name="demo", kind="tool")
        package = self.project_root / "pkg"
        package.mkdir(parents=True)
        (package / "__init__.py").write_text('"""A package."""\n')
        self.assertIn("Removed", self.call("ext_remove", path=str(self.global_root / "tools" / "demo.py")))
        self.assertFalse((self.global_root / "tools" / "demo.py").exists())
        self.assertIn("Removed", self.call("ext_remove", path=".minimal/extensions/pkg"))
        self.assertFalse(package.exists())
        self.assertTrue(self.global_root.exists())

    def test_ext_catalogue_row_names_the_id_the_path_and_the_description(self):
        self.call("ext_new", name="demo", kind="tool")
        row = self.call("ext_catalogue_row", path=str(self.global_root / "tools" / "demo.py"))
        self.assertTrue(row.startswith(README_ROW_TOOL.format(name="demo")), row)
        self.assertTrue(row.endswith("one line saying what the model gets from it. |"), row)
        self.call("ext_new", name="plain", kind="extension")
        row = self.call("ext_catalogue_row", path=str(self.global_root / "plain.py"))
        self.assertTrue(row.startswith("| `plain` | `extensions/plain.py` | "), row)
        package = self.project / "pkg"
        package.mkdir()
        (package / "__init__.py").write_text('"""A package."""\n')
        self.assertEqual(self.call("ext_catalogue_row", path="pkg"), "| `pkg` | `extensions/pkg/` | A package. |")

    def test_create_command_queues_a_message_and_rejects_a_bad_kind(self):
        queued = []
        context = self.app.context
        with mock.patch.object(type(context), "queue_user_message", lambda self, text: queued.append(text)):
            self.app.registry.commands["create"].run("tool word_count counts words", context)
            self.app.registry.commands["create"].run("theme sunset", context)
        self.assertEqual(
            queued,
            [
                "Create a minimal tool named word_count: counts words. Follow the creator workflow.",
                "Create a minimal theme named sunset: ask me what it should do. Follow the creator workflow.",
            ],
        )
        with self.assertRaisesRegex(ValueError, "unknown kind"):
            self.app.registry.commands["create"].run("bogus x", context)
        with self.assertRaisesRegex(ValueError, "usage: /create"):
            self.app.registry.commands["create"].run("tool", context)

    def test_skeletons_teach_settings_and_pass_the_lint_without_a_note(self):
        for kind in ("extension", "tool", "widget"):
            with self.subTest(kind):
                source = self.call("ext_template", kind=kind)
                self.assertIn("declare_settings(DEFAULTS, SCHEMA)", source)
                self.assertIn("__tags__", source)
        self.assertIn("read_only=True", self.call("ext_template", kind="tool"))
        widget = self.call("ext_template", kind="widget")
        self.assertIn("collapsible=True", widget)
        self.assertIn("order=settings", widget)
        self.assertIn("title=settings", widget)
        self.assertIn("register_keybinding", self.call("ext_template", kind="extension"))
        self.assertIn('__tags__ = ["theme"]', self.call("ext_template", kind="theme"))
        for kind, folder in {"extension": "", "tool": "tools/", "widget": "widgets/", "theme": "themes/"}.items():
            self.call("ext_new", name="demo", kind=kind)
            report = self.call("ext_check", path=str(self.global_root / f"{folder}demo.py"))
            self.assertEqual([x for x in report.splitlines() if x.startswith(("note", "LINT"))], [], report)

    def test_the_skeleton_settings_are_listed_validated_and_change_the_behaviour(self):
        self.call("ext_new", name="demo", kind="tool")
        tool_file = self.global_root / "tools" / "demo.py"
        app = self.make_app(str(tool_file), [], cwd=self.project, session_id="s2")
        tool = app.registry.tools["demo"]
        self.assertTrue(tool.read_only)
        self.assertEqual(tool.run({"text": "abc"}, app.context), "ABC")
        with self.assertRaisesRegex(ValueError, "over 2000 characters .setting max_chars"):
            tool.run({"text": "x" * 2001}, app.context)

    def test_ext_check_fails_on_unknown_tags_and_on_api_2(self):
        self.write(
            "tagged.py",
            '"""Tagged."""\n__version__ = "1.0"\n__api__ = "3"\n__tags__ = ["gadgets"]\n\n\n'
            "def register(minimal):\n    pass\n",
        )
        with self.assertRaisesRegex(RuntimeError, "LINT __tags__ must be a list of marketplace tags .git ui safety"):
            self.call("ext_check", path="tagged.py")
        self.write(
            "old.py",
            '"""Old."""\n__version__ = "1.0"\n__api__ = "2"\n__tags__ = ["ui"]\n\n\n'
            "def register(minimal):\n"
            '    minimal.register_panel("p", lambda ctx: "x", title="P")\n',
        )
        with self.assertRaisesRegex(RuntimeError, "FAIL extensions/old: .*API"):
            self.call("ext_check", path="old.py")

    def test_ext_check_adds_notes_for_missing_metadata_and_unschemed_settings(self):
        self.write(
            "plain.py",
            '"""Plain."""\n__version__ = "1.0"\n__api__ = "3"\n\n\n'
            "def register(minimal):\n"
            '    minimal.declare_settings({"a": 1})\n'
            '    minimal.register_tool(name="t", run=lambda i, c: "x")\n'
            '    minimal.register_panel("p", lambda ctx: "x")\n',
        )
        report = self.call("ext_check", path="plain.py")
        for needle in (
            "note add __tags__",
            "note declare_settings has no schema",
            "note a tool says neither read_only=True",
            "note register_panel has no title=",
        ):
            self.assertIn(needle, report)

    def test_lint_setting_turns_the_extra_checks_off(self):
        app = self.make_app(ITEM, [], cwd=self.project, settings={"lint": False}, session_id="s2")
        self.write(
            "old.py",
            '"""Old."""\n__version__ = "1.0"\n__api__ = "3"\n__tags__ = ["nope"]\n\n\n'
            "def register(minimal):\n    pass\n",
        )
        report = app.registry.tools["ext_check"].run({"path": "old.py"}, app.context)
        self.assertNotIn("LINT", report)

    def test_check_timeout_and_prompt_are_settings(self):
        app = self.make_app(ITEM, [], cwd=self.project, settings={"check_timeout": 7, "prompt": ""}, session_id="s2")
        self.assertNotIn("ext_search first", app.context.system_prompt())
        self.assertIn("ext_search first", self.app.context.system_prompt())
        with mock.patch("subprocess.run", side_effect=subprocess.TimeoutExpired("x", 7)) as run:
            with self.assertRaisesRegex(RuntimeError, "timed out after 7s; raise the check_timeout setting"):
                app.registry.tools["ext_check"].run({"path": "."}, app.context)
        self.assertEqual(run.call_args.kwargs["timeout"], 7)

    def test_bad_settings_are_load_errors_with_the_name(self):
        for settings in ({"default_scope": "everywhere"}, {"check_timeout": 0}, {"lint": "yes"}):
            with self.subTest(settings):
                _, errors = self.load(ITEM, **settings)
                self.assertEqual(len(errors), 1, errors)
                self.assertIn(f"creator.{next(iter(settings))}", errors[0])


if __name__ == "__main__":
    unittest.main()
