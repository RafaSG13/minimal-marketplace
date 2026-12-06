"""Theme items: every single-palette theme and accessible_themes register readable, overridable palettes, load into the
TUI, and pass the contrast gate of scripts/check_items.py."""

from __future__ import annotations

import unittest
from pathlib import Path

from minimal import config
from minimal.core.host import Host
from minimal.extensions.loader import load_extensions
from minimal.extensions.registry import THEME_COLORS, Registry
from minimal.ui.tui import theme as tui_theme
from minimal.ui.tui.app import MinimalTui

from support import ROOT, ItemTest


def rgb(color):
    return tuple(int(color[i : i + 2], 16) for i in (1, 3, 5))


def luminance(color):
    """WCAG relative luminance, written out here independently of the item under test."""
    linear = [c / 255 for c in rgb(color)]
    r, g, b = (c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in linear)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def ratio(a, b):
    hi, lo = sorted((luminance(a), luminance(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


TEXT_COLORS = (
    "foreground",
    "accent",
    "secondary",
    "success",
    "warning",
    "error",
    "muted",
    "code",
    "model",
    "path",
    "git_clean",
    "git_dirty",
    "diff_added",
    "diff_removed",
)


def user_settings(ext_id, values):
    """Settings whose ``extensions.settings.<ext_id>`` is ``values``."""
    layer = config.Layer("global", Path("settings.json"), {"extensions.settings": {ext_id: values}})
    return config.Settings(layers=(layer,))


def load_one(tmp, path, settings=None):
    registry = Registry()
    _, errors = load_extensions(registry, str(tmp), settings or config.Settings(), extra=[path])
    return registry, errors


THEME_FILES = sorted(p for p in (ROOT / "themes").glob("*.py") if p.stem != "accessible_themes")


class BundledThemesTest(ItemTest):
    def test_the_single_palette_themes_are_the_expected_twenty_two(self):
        light = {"catppuccin_latte", "github_light", "light", "rose_pine_dawn", "solarized_light"}
        self.assertEqual(len(THEME_FILES), 22)
        for stem in ("ayu_mirage", "everforest", "github_dark", "github_light", "kanagawa", "monokai", "one_dark", "rose_pine", "rose_pine_dawn", "solarized_dark", "solarized_light"):
            self.assertIn(stem, [path.stem for path in THEME_FILES])
        for path in THEME_FILES:
            with self.subTest(theme=path.stem):
                registry, _ = load_one(self.tmp, path)
                self.assertEqual(registry.themes[path.stem].dark, path.stem not in light)

    def test_each_registers_its_own_theme_with_every_colour_and_no_load_error(self):
        for path in THEME_FILES:
            with self.subTest(theme=path.stem):
                registry, errors = load_one(self.tmp, path)
                self.assertEqual(errors, [])
                self.assertEqual(list(registry.themes), [path.stem])
                self.assertEqual(set(registry.themes[path.stem].colors), {"background", "foreground", "accent", *THEME_COLORS})
                spec = registry.declared_settings[f"themes/{path.stem}"]
                self.assertEqual(spec.defaults, {"overrides": {}})
                self.assertIn("description", spec.schema["overrides"])

    def test_dim_reads_on_the_background_and_on_raised_rows_and_pending_differs_from_success(self):
        for path in THEME_FILES:
            colors = load_one(self.tmp, path)[0].themes[path.stem].colors
            with self.subTest(theme=path.stem):
                self.assertGreaterEqual(ratio(colors["dim"], colors["background"]), 4.5)
                self.assertGreaterEqual(ratio(colors["dim"], colors["panel"]), 3.0)
                self.assertGreaterEqual(ratio(colors["muted"], colors["panel"]), 3.0)
                self.assertGreater(ratio(colors["muted"], colors["background"]), ratio(colors["dim"], colors["background"]))
                for text in ("foreground", "muted", "accent", "error", "success", "warning", "code", "model"):
                    self.assertGreaterEqual(ratio(colors[text], colors["background"]), 4.5, text)
                self.assertNotEqual(colors["pending_bg"], colors["success_bg"])
                self.assertGreaterEqual(ratio(colors["foreground"], colors["success_bg"]), 4.5)

    def test_latte_code_model_and_focus_are_legible(self):
        colors = load_one(self.tmp, ROOT / "themes" / "catppuccin_latte.py")[0].themes["catppuccin_latte"].colors
        self.assertGreaterEqual(ratio(colors["code"], colors["background"]), 4.5)
        self.assertGreaterEqual(ratio(colors["model"], colors["background"]), 4.5)
        self.assertGreaterEqual(ratio(colors["focus"], colors["background"]), 3.0)

    def test_overrides_replace_single_colours(self):
        for path in THEME_FILES:
            with self.subTest(theme=path.stem):
                base = load_one(self.tmp, path)[0].themes[path.stem]
                settings = user_settings(f"themes/{path.stem}", {"overrides": {"accent": "#FF8800", "dim": "#123456"}})
                registry, errors = load_one(self.tmp, path, settings)
                self.assertEqual(errors, [])
                colors = registry.themes[path.stem].colors
                self.assertEqual((colors["accent"], colors["dim"]), ("#ff8800", "#123456"))
                self.assertEqual(colors["background"], base.colors["background"])
                self.assertEqual(registry.themes[path.stem].dark, base.dark)

    def test_bad_overrides_are_load_errors_that_keep_the_valid_ones_and_never_crash(self):
        path = ROOT / "themes" / "dracula.py"
        overrides = {"accent": "#ff8800", "nope": "#ffffff", "dark": "#000000", "error": "red", "muted": 5}
        registry, errors = load_one(self.tmp, path, user_settings("themes/dracula", {"overrides": overrides}))
        self.assertEqual(len(errors), 1)
        for fragment in ("themes/dracula.overrides", "unknown colour 'nope'", "unknown colour 'dark'", "error must be #rrggbb", "muted must be #rrggbb"):
            self.assertIn(fragment, errors[0])
        self.assertEqual(registry.themes["dracula"].colors["accent"], "#ff8800")
        self.assertEqual(registry.themes["dracula"].colors["error"], load_one(self.tmp, path)[0].themes["dracula"].colors["error"])

    def test_overrides_must_be_an_object(self):
        registry, errors = load_one(self.tmp, ROOT / "themes" / "nord.py", user_settings("themes/nord", {"overrides": ["accent"]}))
        self.assertEqual(len(errors), 1)
        self.assertIn("extensions.settings.themes/nord", errors[0])
        self.assertIn("dict", errors[0])
        self.assertIn("nord", registry.themes)

    def test_accessible_themes_override_per_theme(self):
        path = ROOT / "themes" / "accessible_themes.py"
        settings = user_settings("themes/accessible_themes", {"overrides": {"high_contrast_dark": {"accent": "#ffffff"}}})
        registry, errors = load_one(self.tmp, path, settings)
        self.assertEqual(errors, [])
        self.assertEqual(registry.themes["high_contrast_dark"].colors["accent"], "#ffffff")
        self.assertEqual(registry.themes["high_contrast_light"].colors["accent"], "#0033b3")
        bad = {"overrides": {"sepia": {}, "high_contrast_light": {"accent": "blue", "glow": "#fff"}}}
        registry, errors = load_one(self.tmp, path, user_settings("themes/accessible_themes", bad))
        self.assertEqual(len(errors), 1)
        for fragment in ("unknown theme 'sepia'", "accent must be #rrggbb", "unknown colour 'glow'"):
            self.assertIn(fragment, errors[0])
        self.assertEqual(sorted(registry.themes), ["high_contrast_dark", "high_contrast_light"])


class ThemesInTheTuiTest(ItemTest, unittest.IsolatedAsyncioTestCase):
    async def test_every_theme_builds_and_each_can_be_selected_in_the_running_ui(self):
        paths = [*THEME_FILES, ROOT / "themes" / "accessible_themes.py"]
        core = self.make_app("themes/dracula.py", [])
        for path in paths:
            core.registry.themes.update(load_one(self.tmp, path)[0].themes)
        tui = MinimalTui(Host(core))
        async with tui.run_test() as pilot:
            for name in core.registry.themes:
                with self.subTest(theme=name):
                    tui.register_theme(tui_theme.available(core.registry.themes)[name])
                    tui.theme = name
                    await pilot.pause()
                    self.assertEqual(tui.theme, name)
                    shown = rgb(tui.theme_variables["accent"].lower())  # Textual rounds a channel by one at most
                    for got, want in zip(shown, rgb(core.registry.themes[name].colors["accent"])):
                        self.assertLessEqual(abs(got - want), 1)


class AccessibleThemesTest(ItemTest):
    def setUp(self):
        super().setUp()
        self.registry = Registry()
        _, errors = load_extensions(
            self.registry, str(self.tmp), config.Settings(), extra=[ROOT / "themes" / "accessible_themes.py"]
        )
        self.assertEqual(errors, [])

    def test_registers_a_dark_and_a_light_theme(self):
        themes = self.registry.themes
        self.assertEqual(sorted(themes), ["high_contrast_dark", "high_contrast_light"])
        self.assertTrue(themes["high_contrast_dark"].dark)
        self.assertFalse(themes["high_contrast_light"].dark)
        for spec in themes.values():
            self.assertEqual(set(spec.colors), {"background", "foreground", "accent", *THEME_COLORS})

    def test_every_text_colour_reaches_aa_on_every_background_it_sits_on(self):
        for name, spec in self.registry.themes.items():
            colors = spec.colors
            for text in (*TEXT_COLORS, "dim"):
                for background in ("background", "surface", "panel", "user_bg", "pending_bg", "status_bg"):
                    with self.subTest(theme=name, text=text, background=background):
                        self.assertGreaterEqual(ratio(colors[text], colors[background]), 4.5)

    def test_text_on_state_and_selection_backgrounds_and_ui_lines(self):
        for name, spec in self.registry.themes.items():
            colors = spec.colors
            for background in ("success_bg", "error_bg", "selection"):
                with self.subTest(theme=name, background=background):
                    self.assertGreaterEqual(ratio(colors["foreground"], colors[background]), 4.5)
            for line in ("border", "focus"):  # non-text contrast: WCAG 1.4.11 asks for 3:1
                with self.subTest(theme=name, line=line):
                    self.assertGreaterEqual(ratio(colors[line], colors["background"]), 3.0)


if __name__ == "__main__":
    unittest.main()
