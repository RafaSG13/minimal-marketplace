"""help_overlay: /keys lists live bindings and commands without side effects; bad settings warn instead of failing the load."""

import contextlib
import io
import json
import importlib.util
import unittest
from types import SimpleNamespace

from support import ROOT, ItemTest

ITEM = "extensions/help_overlay.py"

HELPER = '''
__version__ = "1.0"
__api__ = "2.3"


def register(minimal):
    minimal.register_command("evil", lambda args, ctx: None, description="bad\\x1b]0;t\\x07\\nline2")
    minimal.register_command("quiet", lambda args, ctx: None, description="stays out")
    minimal.register_keybinding("ctrl+shift+h", lambda ctx: None, "helper action", name="act")
'''


def load_module(path):
    spec = importlib.util.spec_from_file_location(path.stem, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class HelpOverlayTest(ItemTest):
    def setUp(self):
        super().setUp()
        self.module = load_module(ROOT / ITEM)

    def app(self, **settings):
        helper = self.tmp / "helper.py"
        helper.write_text(HELPER)
        return self.make_app(ITEM, [], extra=[helper], settings=settings or None)

    def keys(self, app, line="/keys"):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            app.run_command(line)
        return out.getvalue()

    def test_lists_the_live_keybindings_with_their_owner_and_the_commands(self):
        app = self.app()
        text = self.keys(app)
        self.assertIn("Keys\n", text)
        self.assertRegex(text, r"Ctrl\+Shift\+H +helper action \[helper\]")
        self.assertIn("Ctrl+Q", text)  # an extra key the UI handles itself
        self.assertIn("/keys", text)
        self.assertRegex(text, r"/quiet +stays out")  # other extensions' commands come from the live registry
        self.assertEqual(text, self.keys(app, "/shortcuts"))  # the alias is the same command

    def test_reading_the_listing_changes_nothing(self):
        app = self.app()
        before = (sorted(app.registry.commands), list(app.registry.keybindings), self.keys(app))
        self.keys(app)
        self.assertEqual((sorted(app.registry.commands), list(app.registry.keybindings), self.keys(app)), before)

    def test_text_from_other_extensions_cannot_inject_escape_sequences(self):
        text = self.keys(self.app())
        self.assertNotIn("\x1b", text)
        self.assertNotIn("\x07", text)
        self.assertRegex(text, r"/evil +bad \]0;t line2")

    def test_text_filters_by_key_name_or_description_and_reports_no_match(self):
        app = self.app()
        text = self.keys(app, "/keys helper")
        self.assertIn("helper action", text)
        self.assertNotIn("/quiet", text)
        self.assertEqual(
            self.keys(app, "/keys zzzz").strip(),
            "Nothing matches 'zzzz'. Run the command without text to list everything.",
        )

    def test_hide_commands_and_width_settings(self):
        text = self.keys(self.app(hide_commands=["/quiet", "evil"], width=20))
        self.assertNotIn("/quiet", text)
        self.assertNotIn("/evil", text)
        self.assertTrue(all(len(line) < 60 for line in text.splitlines() if line.startswith("  /")))

    def test_bad_extra_keys_warn_and_the_default_keys_are_listed(self):
        app = self.make_app(ITEM, [], settings={"extra_keys": [["only one"]]})
        (problem,) = app.extension_problems
        self.assertEqual(
            problem,
            "help_overlay: extensions.settings.help_overlay.extra_keys: extra_keys entries must be [key, text] pairs, "
            "not ['only one']; the default keys are listed until you fix it",
        )
        self.assertIn("Ctrl+Q", self.keys(app))

    def test_an_empty_command_name_warns_and_falls_back_to_keys(self):
        app = self.make_app(ITEM, [], settings={"command": "  /  "})
        (problem,) = app.extension_problems
        self.assertIn("extensions.settings.help_overlay.command must not be empty; /keys is used until you fix it", problem)
        self.assertIn("keys", app.registry.commands)

    def test_disabled_registers_nothing(self):
        self.assertNotIn("keys", self.make_app(ITEM, [], settings={"enabled": False}).registry.commands)

    def test_commands_are_sorted_aligned_and_come_after_the_keys(self):
        text = self.module.format_help({"zeta": "last", "alpha": "first one", "mid": ""}, [("Enter", "Send")])
        self.assertLess(text.index("Keys"), text.index("Commands"))
        rows = text[text.index("Commands") :].splitlines()[1:]
        self.assertEqual([row.split()[0] for row in rows], ["/alpha", "/mid", "/zeta"])
        self.assertEqual(rows[0].index("first"), rows[2].index("last"))
        self.assertEqual(rows[1], "  /mid")

    def test_control_characters_and_long_descriptions_are_neutralised_in_the_listing(self):
        text = self.module.format_help({"x\x1b[31m": "evil\x1b]0;t\x07\nline2", "y": "w" * 500}, [("a\x1b", "b\x07")])
        self.assertNotIn("\x1b", text)
        self.assertNotIn("\x07", text)
        self.assertIn("evil ]0;t line2", text)
        self.assertTrue(all(len(line) < 120 for line in text.splitlines()))
        self.assertIn("…", text)

    def test_width_cuts_descriptions(self):
        text = self.module.format_help({"y": "w" * 100}, width=30)
        self.assertEqual(len(text.splitlines()[1].split()[1]), 30)

    def test_filter_drops_empty_sections(self):
        commands = {"model": "pick a model", "exit": "quit"}
        text = self.module.format_help(commands, [("Enter", "Send")], query="MODEL")
        self.assertIn("/model", text)
        self.assertNotIn("/exit", text)
        self.assertNotIn("Keys", text)
        self.assertIn("Nothing matches 'zzz'", self.module.format_help(commands, query="zzz"))

    def test_keys_follow_the_users_remapping(self):
        (self.tmp / "settings.json").write_text(json.dumps({"ui": {"keys": {"toggle_sidebar": "ctrl+o"}}}))
        text = self.keys(self.make_app(ITEM, []))
        self.assertIn("Shift+Tab", text)
        self.assertIn("Ctrl+O", text)
        self.assertNotIn("Ctrl+B", text)
        self.assertIn("Ctrl+P", text)  # an extra key
        self.assertIn("/keys", text)

    def test_extension_keybindings_are_listed_with_their_owner_and_built_ins_by_action(self):
        rows = self.module.binding_rows(
            [
                SimpleNamespace(key="ctrl+o", action="stats:stats", description="show stats", source="stats"),
                SimpleNamespace(key="shift+tab", action="cycle_mode", description="", source="built-in"),
            ]
        )
        self.assertEqual(rows, [("Ctrl+O", "show stats [stats]"), ("Shift+Tab", "cycle_mode")])

    def test_settings_choose_extra_keys_titles_hidden_commands_name_and_alias(self):
        app = self.make_app(
            ITEM,
            [],
            settings={
                "command": "help2",
                "alias": "",
                "extra_keys": [["Ctrl+X", "my own"]],
                "keys_title": "Atajos",
                "commands_title": "Comandos",
                "hide_commands": ["/exit"],
                "width": 30,
            },
        )
        self.assertNotIn("keys", app.registry.commands)
        self.assertNotIn("shortcuts", app.registry.commands)
        text = self.keys(app, "/help2")
        self.assertIn("Atajos", text)
        self.assertIn("Comandos", text)
        self.assertIn("Ctrl+X", text)
        self.assertNotIn("Ctrl+P", text)
        self.assertNotIn("/exit", text)
        self.assertTrue(all(len(line) < 70 for line in text.splitlines()))

    def test_sections_can_be_turned_off(self):
        app = self.make_app(ITEM, [], settings={"show_keys": False})
        self.assertNotIn("Keys", self.keys(app))
        app = self.make_app(ITEM, [], settings={"show_commands": False}, session_id="s2")
        self.assertNotIn("Commands", self.keys(app))

    def test_a_width_out_of_range_is_a_load_error(self):
        _, errors = self.load(ITEM, width=5)
        self.assertIn("width", errors[0])


if __name__ == "__main__":
    unittest.main()
