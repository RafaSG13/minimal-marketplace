"""theme_builder: names, colours, the saved file, export and the readable-contrast guarantee.

The item is a user command with no model tools, so there is nothing to confirm: ``/theme_builder`` is typed by the user.
"""

import contextlib
import importlib.util
import io
import json
import sys
import unittest
from unittest import mock

from pathlib import Path

from minimal import config
from minimal.extensions import loader, marketplace
from minimal.extensions.loader import load_extensions
from minimal.extensions.registry import THEME_COLORS, Registry

from support import ROOT, ItemTest

ITEM = "extensions/theme_builder.py"

TEXT_COLORS = (
    "foreground", "accent", "secondary", "success", "warning", "error", "muted", "code", "model", "path",
    "git_clean", "git_dirty", "diff_added", "diff_removed",
)  # fmt: skip


def rgb(color):
    return tuple(int(color[i : i + 2], 16) for i in (1, 3, 5))


def luminance(color):
    """WCAG relative luminance, written out here independently of the item under test."""
    r, g, b = (c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in (v / 255 for v in rgb(color)))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def ratio(a, b):
    hi, lo = sorted((luminance(a), luminance(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def user_settings(ext_id, values):
    layer = config.Layer("global", Path("settings.json"), {"extensions.settings": {ext_id: values}})
    return config.Settings(layers=(layer,))


def load_one(tmp, path, settings=None):
    registry = Registry()
    _, errors = load_extensions(registry, str(tmp), settings or config.Settings(), extra=[path])
    return registry, errors


class ThemeBuilderTest(ItemTest):
    def setUp(self):
        super().setUp()
        self.folder = self.tmp / "home" / "data" / "global" / "theme_builder"
        self.saved = self.folder / "themes.json"
        self.reloads = 0

    def start(self, **settings):
        registry, errors = self.load(ITEM, **settings)
        self.assertEqual(errors, [])
        self.module = sys.modules[loader.module_name(ROOT / ITEM)]
        self.registry = registry
        return registry

    def run_command(self, args):
        """Run ``/theme_builder args``; returns what it printed."""

        def reload():
            self.reloads += 1
            return "reloaded"

        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.registry.commands["theme_builder"].run(args, self.ctx(reload=reload))
        return out.getvalue()

    def test_the_item_adds_a_command_and_no_model_tool(self):
        self.start()
        self.assertEqual(set(self.registry.commands), {"theme_builder"})
        self.assertEqual([name for name in self.registry.tools if "theme" in name], [])  # only built-in tools exist
        self.assertEqual([p for p in self.folder.rglob("*") if p.is_file()], [])  # loading writes no file

    def test_building_saves_the_theme_reloads_once_and_the_next_load_registers_it(self):
        self.start()
        out = self.run_command("ocean #4fc3f7 dark --error #ff6b6b")
        self.assertIn("Theme 'ocean' (dark) saved", out)
        self.assertIn(f"kept across restarts in {self.saved}", out)
        self.assertEqual(self.reloads, 1)
        self.assertEqual(json.loads(self.saved.read_text()), {"ocean": {"accent": "#4fc3f7", "mode": "dark", "error": "#ff6b6b"}})

        registry = self.start()
        theme = registry.themes["ocean"]
        self.assertTrue(theme.dark)
        self.assertEqual(theme.colors["accent"], "#4fc3f7")

    def test_every_text_colour_is_readable_on_the_panel_even_for_an_accent_that_is_not(self):
        self.start()
        for mode, accent in (("dark", "#101010"), ("light", "#f5f5f5"), ("dark", "#4fc3f7"), ("light", "#ff00ff")):
            with self.subTest(mode=mode, accent=accent):
                theme = self.module.build_theme(accent, mode)
                panel = self.module.parse_hex(theme["panel"])
                for name in ("foreground", "accent", "secondary", "success", "warning", "error", "muted", "code", "path"):
                    self.assertGreaterEqual(self.module.contrast(self.module.parse_hex(theme[name]), panel), 4.5, name)
        out = self.run_command("ink #101010 dark")
        self.assertRegex(out, r"saved \(accent adjusted to #[0-9a-f]{6} for readability\)")

    def test_the_contrast_settings_change_every_saved_theme_at_the_next_load(self):
        self.start()
        self.run_command("ocean #4fc3f7 dark")
        default = self.start().themes["ocean"].colors
        raised = self.start(text_ratio=9.0, dim_ratio=6.0).themes["ocean"].colors

        def ratio(colors, name):
            return self.module.contrast(self.module.parse_hex(colors[name]), self.module.parse_hex(colors["panel"]))

        self.assertGreater(ratio(raised, "secondary"), max(8.9, ratio(default, "secondary")))
        self.assertGreaterEqual(ratio(raised, "dim"), 6.0)

    def test_out_of_range_settings_are_load_errors_naming_the_key(self):
        _, errors = self.load(ITEM, text_ratio=1.0)
        self.assertEqual(len(errors), 1, errors)
        self.assertIn("theme_builder.text_ratio", errors[0])

    def test_names_that_could_escape_the_folder_or_clash_are_refused_and_nothing_is_written(self):
        self.start()
        for name, needle in (
            ("../evil", "theme name '../evil' must be lowercase letters, digits, - or _ (up to 32); usage: /theme_builder"),
            ("a/b", "must be lowercase letters, digits"),
            ("Ocean", "must be lowercase letters, digits"),
            ("_hidden", "must be lowercase letters, digits"),
            ("x" * 33, "must be lowercase letters, digits"),
            ("minimal", "the built-in theme 'minimal' cannot be replaced; choose another name"),
        ):
            with self.subTest(name=name):
                with self.assertRaises(ValueError) as caught:
                    self.run_command(f"{name} #4fc3f7 dark")
                self.assertIn(needle, str(caught.exception))
        with self.assertRaisesRegex(ValueError, "'delete' is a /theme_builder subcommand and cannot name a theme"):
            self.module.check_name("delete")  # typed as a command, "delete ..." is the subcommand
        self.assertFalse(self.saved.exists())
        self.assertEqual(self.reloads, 0)

    def test_malformed_arguments_say_how_to_write_them(self):
        self.start()
        for args, needle in (
            ("ocean zzz", "'zzz' is not a hex colour; write it as #rrggbb, e.g. #4fc3f7"),
            ("ocean #4fc3f7 purple", "mode must be dark or light, not 'purple'"),
            ("ocean #4fc3f7 dark --secondary", "--secondary needs a colour, e.g. --secondary #ff9e64"),
            ("ocean #4fc3f7 --bogus #fff", "unknown option '--bogus'; use --secondary, --success, --warning, --error"),
            ("ocean", "usage: /theme_builder <name> <accent #rrggbb>"),
            ("", "usage: /theme_builder <name> <accent #rrggbb>"),
            ("list extra", "usage: /theme_builder"),
        ):
            with self.subTest(args=args), self.assertRaises(ValueError) as caught:
                self.run_command(args)
            self.assertIn(needle, str(caught.exception))
        self.assertFalse(self.saved.exists())

    def test_three_digit_colours_and_equals_options_are_accepted_and_normalised(self):
        self.start()
        self.run_command("tiny #4af light --warning=#f80")
        self.assertEqual(
            json.loads(self.saved.read_text()), {"tiny": {"accent": "#44aaff", "mode": "light", "warning": "#ff8800"}}
        )

    def test_list_delete_and_the_unknown_name_error(self):
        self.start()
        self.assertIn("No saved themes.", self.run_command("list"))
        self.run_command("ocean #4fc3f7 dark")
        self.run_command("sand #d9a066 light --error #cc0000")
        self.assertEqual(
            self.run_command("list").splitlines(), ["ocean: #4fc3f7 dark", "sand: #d9a066 light --error #cc0000"]
        )
        with self.assertRaisesRegex(ValueError, r"no saved theme 'nope' \(ocean, sand\); see /theme_builder list"):
            self.run_command("delete nope")
        reloads = self.reloads
        self.assertIn("Theme 'ocean' deleted.", self.run_command("delete ocean"))
        self.assertEqual(self.reloads, reloads + 1)
        self.assertEqual(list(json.loads(self.saved.read_text())), ["sand"])
        self.assertNotIn("ocean", self.start().themes)

    def test_building_again_with_the_same_name_replaces_the_theme(self):
        self.start()
        self.run_command("ocean #4fc3f7 dark")
        self.run_command("ocean #ff0000 light")
        self.assertEqual(json.loads(self.saved.read_text()), {"ocean": {"accent": "#ff0000", "mode": "light"}})

    def test_export_writes_a_standalone_valid_theme_only_inside_the_data_folder(self):
        self.start()
        self.run_command("deep-sea #4fc3f7 dark")
        out = self.run_command("export deep-sea")
        target = self.folder / "export" / "themes" / "deep_sea.py"
        self.assertIn(f"Theme 'deep-sea' exported to {target}", out)
        lines, ok = marketplace.check([target])
        self.assertTrue(ok, lines)
        self.assertIn('NAME = "deep-sea"', target.read_text())
        written = {p for p in self.tmp.rglob("*") if p.is_file() and p.suffix == ".py" and "export" in p.parts}
        self.assertEqual(written, {target})
        with self.assertRaisesRegex(ValueError, "no saved theme 'ocean'"):
            self.run_command("export ocean")

    def test_a_corrupt_saved_file_does_not_stop_loading_but_every_command_names_it(self):
        self.folder.mkdir(parents=True)
        self.saved.write_text("{broken")
        self.start()  # loading shows the other themes, not an error
        self.assertEqual(self.registry.themes, {})
        for args in ("list", "ocean #4fc3f7 dark", "delete x"):
            with self.subTest(args=args), self.assertRaisesRegex(
                ValueError, rf"{self.saved} is unreadable .*fix it or delete it to forget the saved themes"
            ):
                self.run_command(args)
        self.assertEqual(self.saved.read_text(), "{broken")  # not overwritten

    def test_an_entry_with_a_bad_colour_is_refused_not_silently_fixed(self):
        self.folder.mkdir(parents=True)
        self.saved.write_text(json.dumps({"ocean": {"accent": "blue", "mode": "dark"}}))
        self.start()
        with self.assertRaisesRegex(ValueError, "holds an invalid theme .*not a hex colour"):
            self.run_command("list")

    def test_an_unwritable_folder_is_an_error_that_says_what_to_fix(self):
        self.start()
        with mock.patch("os.replace", side_effect=OSError("read-only file system")):
            with self.assertRaisesRegex(ValueError, rf"cannot save the theme to {self.saved} \(read-only file system\); make that folder writable"):
                self.run_command("ocean #4fc3f7 dark")
        self.assertEqual(self.reloads, 0)

    def test_a_data_folder_that_cannot_be_made_does_not_stop_loading(self):
        with mock.patch.object(config, "private_dir", side_effect=OSError("read-only file system")):
            registry, errors = self.load(ITEM)
        self.assertEqual(errors, [])
        self.assertIn("theme_builder", registry.commands)

    # --- the palette builder and its helpers, beyond the command ---------------------------------------------------

    def test_every_theme_has_the_registry_keys_and_readable_text_for_any_accent(self):
        self.start()
        accents = ["#000000", "#ffffff", "#808080", "#ff0000", "#00ff00", "#0000ff", "#ffff00", "#4fc3f7", "#123", "f0a"]
        accents += [f"#{c:02x}{c * 3 % 256:02x}{c * 7 % 256:02x}" for c in range(0, 256, 17)]
        for accent in accents:
            for mode in ("dark", "light"):
                theme = self.module.build_theme(accent, mode)
                self.assertEqual(theme.pop("dark"), mode == "dark")
                self.assertEqual(set(theme), {"background", "foreground", "accent", *THEME_COLORS})
                for text in (*TEXT_COLORS, "muted"):
                    for background in ("background", "surface", "panel", "user_bg"):
                        with self.subTest(accent=accent, mode=mode, text=text, background=background):
                            self.assertGreaterEqual(ratio(theme[text], theme[background]), 4.5)
                with self.subTest(accent=accent, mode=mode, text="dim"):
                    self.assertGreaterEqual(ratio(theme["dim"], theme["panel"]), 4.5)
                    self.assertGreaterEqual(ratio(theme["dim"], theme["background"]), 4.5)
                with self.subTest(accent=accent, mode=mode, text="border"):
                    self.assertGreaterEqual(ratio(theme["border"], theme["background"]), 3.0)

    def test_accent_that_already_reads_is_kept_and_one_that_does_not_is_adjusted(self):
        self.start()
        self.assertEqual(self.module.build_theme("#4fc3f7", "dark")["accent"], "#4fc3f7")
        self.assertNotEqual(self.module.build_theme("#4fc3f7", "light")["accent"], "#4fc3f7")
        self.assertNotEqual(self.module.build_theme("#0b1622", "dark")["accent"], "#0b1622")

    def test_dark_theme_is_dark_and_light_theme_is_light(self):
        self.start()
        dark, light = self.module.build_theme("#4fc3f7", "dark"), self.module.build_theme("#4fc3f7", "light")
        self.assertLess(luminance(dark["background"]), 0.05)
        self.assertGreater(luminance(light["background"]), 0.8)

    def test_hex_forms_and_bad_colours(self):
        self.start()
        self.assertEqual(self.module.parse_hex("#4FC3F7"), (79, 195, 247))
        self.assertEqual(self.module.parse_hex("4fc3f7"), (79, 195, 247))
        self.assertEqual(self.module.parse_hex("#fa0"), (255, 170, 0))
        self.assertEqual(self.module.parse_hex(" #4fc3f7 "), (79, 195, 247))
        for bad in ("", "#", "#12345", "#1234567", "#gggggg", "blue", "##4fc3f7", "rgb(1,2,3)", "#4fc3f7\n#fff"):
            with self.subTest(bad=bad), self.assertRaisesRegex(ValueError, "not a hex colour.*#rrggbb"):
                self.module.parse_hex(bad)

    def test_build_theme_rejects_a_bad_mode_and_a_bad_accent(self):
        self.start()
        with self.assertRaisesRegex(ValueError, "dark or light"):
            self.module.build_theme("#4fc3f7", "sepia")
        with self.assertRaisesRegex(ValueError, "not a hex colour"):
            self.module.build_theme("teal", "dark")

    def test_parse_args(self):
        self.start()
        self.assertEqual(self.module.parse_args("ocean #4FC3F7"), ("ocean", "#4fc3f7", "dark", {}))
        self.assertEqual(self.module.parse_args("  sun_2   fa0   LIGHT "), ("sun_2", "#ffaa00", "light", {}))
        self.assertEqual(
            self.module.parse_args("ocean #4fc3f7 --error #F00 light --secondary=#00f"),
            ("ocean", "#4fc3f7", "light", {"error": "#ff0000", "secondary": "#0000ff"}),
        )
        for bad, message in (
            ("", "usage"),
            ("ocean", "usage"),
            ("a #fff dark extra", "usage"),
            ("Ocean #fff", "lowercase"),
            ("-x #fff", "lowercase"),
            ("o" * 33 + " #fff", "lowercase"),
            ("minimal #fff", "cannot be replaced"),
            ("ocean nope", "not a hex colour"),
            ("ocean #fff blue", "dark or light"),
            ("list #fff", "subcommand"),
            ("ocean #fff --glow #fff", "unknown option"),
            ("ocean #fff --error", "needs a colour"),
            ("ocean #fff --error red", "not a hex colour"),
        ):
            with self.subTest(bad=bad), self.assertRaisesRegex(ValueError, message):
                self.module.parse_args(bad)

    def test_saved_file_round_trip_and_corruption(self):
        self.start()
        path = self.tmp / "themes.json"
        self.assertEqual(self.module.load_saved(path), {})
        self.module.save(path, {"b": ("#4fc3f7", "dark", {}), "a": ("#ffaa00", "light", {"error": "#ff0000"})})
        self.assertEqual(list(json.loads(path.read_text())), ["a", "b"])
        self.assertEqual(
            self.module.load_saved(path), {"a": ("#ffaa00", "light", {"error": "#ff0000"}), "b": ("#4fc3f7", "dark", {})}
        )
        for content in ("{", "[]", '{"x": 1}', '{"x": {"accent": "teal", "mode": "dark"}}', '{"X": {"accent": "#fff", "mode": "dark"}}'):
            path.write_text(content)
            with self.subTest(content=content), self.assertRaisesRegex(ValueError, "themes.json.*delete it"):
                self.module.load_saved(path)

    def test_a_second_build_keeps_the_first_and_every_later_load_registers_both(self):
        self.start()
        self.run_command("ocean #4fc3f7 dark")
        self.run_command("sun #ffaa00 light")
        themes = self.start().themes
        self.assertEqual(sorted(themes), ["ocean", "sun"])
        self.assertEqual((themes["ocean"].dark, themes["sun"].dark), (True, False))
        self.assertEqual(themes["ocean"].colors["accent"], "#4fc3f7")

    def test_settings_shape_the_generated_themes_and_are_validated(self):
        spec = self.start().declared_settings["theme_builder"]
        self.assertEqual(
            spec.defaults, {"text_ratio": 4.5, "dim_ratio": 4.5, "secondary_hue_offset": 40, "bg_saturation": 0.5}
        )
        self.assertEqual(set(spec.schema), set(spec.defaults))
        self.assertTrue(all("description" in entry for entry in spec.schema.values()))
        for key, value in (("text_ratio", 99.0), ("dim_ratio", "high"), ("secondary_hue_offset", 400), ("bg_saturation", -1.0)):
            _, errors = load_one(self.tmp, ROOT / ITEM, user_settings("theme_builder", {key: value}))
            self.assertEqual(len(errors), 1, key)
            self.assertIn(f"extensions.settings.theme_builder.{key}", errors[0])

    def test_text_ratio_dim_ratio_hue_offset_and_saturation_change_the_palette(self):
        self.start()
        base = self.module.build_theme("#4fc3f7", "dark")
        strong = self.module.build_theme("#4fc3f7", "dark", text_ratio=8.0, dim_ratio=6.0)
        for text in ("accent", "error", "success", "muted", "foreground"):
            self.assertGreaterEqual(ratio(strong[text], strong["panel"]), 8.0 if text != "foreground" else 7.0)
        self.assertGreaterEqual(ratio(strong["dim"], strong["panel"]), 6.0)
        self.assertGreater(ratio(strong["dim"], strong["background"]), ratio(base["dim"], base["background"]))
        self.assertNotEqual(base["dim"], strong["dim"])
        self.assertNotEqual(self.module.build_theme("#4fc3f7", secondary_hue_offset=120)["secondary"], base["secondary"])
        self.assertEqual(self.module.build_theme("#4fc3f7", secondary_hue_offset=0)["secondary"], base["accent"])
        grey = self.module.build_theme("#4fc3f7", bg_saturation=0.0)["background"]
        self.assertEqual(len(set(rgb(grey))), 1)
        self.assertGreater(len(set(rgb(base["background"]))), 1)

    def test_default_dim_reads_at_4_5_on_background_and_panel_for_any_accent(self):
        self.start()
        for accent in ("#000000", "#ffffff", "#ff0000", "#4fc3f7", "#808080"):
            for mode in ("dark", "light"):
                theme = self.module.build_theme(accent, mode)
                self.assertGreaterEqual(ratio(theme["dim"], theme["background"]), 4.5, (accent, mode))
                self.assertGreater(ratio(theme["muted"], theme["background"]), ratio(theme["dim"], theme["background"]) - 0.01)

    def test_secondary_and_error_options_replace_the_derived_hues_and_still_read(self):
        self.start()
        theme = self.module.build_theme("#4fc3f7", "dark", colors={"secondary": "#00ff00", "error": "#0000ff"})
        default = self.module.build_theme("#4fc3f7", "dark")
        self.assertEqual(theme["secondary"], "#00ff00")
        self.assertEqual(theme["path"], theme["secondary"])
        self.assertNotEqual(theme["error"], default["error"])
        self.assertNotEqual(theme["error"], "#0000ff")  # lightened until readable
        self.assertEqual(theme["diff_removed"], theme["error"])
        self.assertGreaterEqual(ratio(theme["error"], theme["panel"]), 4.5)
        with self.assertRaisesRegex(ValueError, "unknown colour option"):
            self.module.build_theme("#4fc3f7", colors={"glow": "#fff"})
        with self.assertRaisesRegex(ValueError, "not a hex colour"):
            self.module.build_theme("#4fc3f7", colors={"error": "red"})

    def test_subcommands_with_the_wrong_arguments_print_the_usage(self):
        self.start()
        self.run_command("ocean #4fc3f7 dark")
        for bad in ("list now", "delete", "export a b"):
            with self.subTest(bad=bad), self.assertRaisesRegex(ValueError, "usage"):
                self.run_command(bad)
        with self.assertRaisesRegex(ValueError, "no saved theme 'nope'.*ocean"):
            self.run_command("export nope")

    def test_an_exported_theme_is_a_standalone_extension_that_passes_the_gate(self):
        self.start()
        self.run_command("ocean #4fc3f7 dark --secondary #ff9e64")
        self.run_command("export ocean")
        exported = self.folder / "export" / "themes" / "ocean.py"
        built = self.module.build_theme("#4fc3f7", "dark", colors={"secondary": "#ff9e64"})
        copy = self.tmp / "themes" / "ocean.py"
        copy.parent.mkdir()
        copy.write_text(exported.read_text())
        loaded, errors = load_one(self.tmp, copy)
        self.assertEqual(errors, [])
        self.assertEqual(loaded.themes["ocean"].colors, {k: v for k, v in built.items() if k != "dark"})
        self.assertTrue(loaded.themes["ocean"].dark)
        overridden, errors = load_one(self.tmp, copy, user_settings("themes/ocean", {"overrides": {"accent": "#010203"}}))
        self.assertEqual((errors, overridden.themes["ocean"].colors["accent"]), ([], "#010203"))
        spec = importlib.util.spec_from_file_location("check_items_under_test", ROOT / "scripts" / "check_items.py")
        gate = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(gate)
        ((name, colors),) = gate.theme_palettes(exported.read_text())
        self.assertEqual(name, "ocean")
        self.assertEqual(gate.check_theme("ocean", colors), [])

    def test_the_reload_report_of_a_build_is_shown(self):
        self.start()
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.registry.commands["theme_builder"].run(
                "ocean #4fc3f7", self.ctx(reload=lambda: "Loaded 0\nFailed: other: boom")
            )
        self.assertIn("Failed: other: boom", out.getvalue())


if __name__ == "__main__":
    unittest.main()
