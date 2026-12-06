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


FAMILIES = {
    "catppuccin": ("catppuccin", "catppuccin_latte"),
    "rose_pine": ("rose_pine", "rose_pine_dawn"),
    "solarized": ("solarized_dark", "solarized_light"),
    "github": ("github_dark", "github_light"),
    "classic": ("dark", "light"),
}
TOMBSTONES = ("catppuccin_latte", "rose_pine_dawn", "solarized_dark", "solarized_light", "github_dark", "github_light", "dark", "light")
LIGHT = {"catppuccin_latte", "github_light", "light", "rose_pine_dawn", "solarized_light"}
THEME_FILES = sorted(
    p for p in (ROOT / "themes").glob("*.py") if p.stem != "accessible_themes" and p.stem not in TOMBSTONES
)


OLD_PALETTES = {  # the colours of the retired one-theme items, to keep saved themes looking the same
    "catppuccin": {
        "dark": True, "background": "#1e1e2e", "foreground": "#cdd6f4", "accent": "#cba6f7", "surface": "#272738",
        "panel": "#303042", "secondary": "#89b4fa", "success": "#a6e3a1", "warning": "#f9e2af", "error": "#f38ba8",
        "muted": "#9399b2", "dim": "#84889c", "border": "#45475a", "focus": "#b4befe", "user_bg": "#2a2b3c",
        "pending_bg": "#272738", "success_bg": "#2a3038", "error_bg": "#382b3d", "code": "#f5c2e7",
        "model": "#fab387", "path": "#94e2d5", "status_bg": "#181825", "git_clean": "#a6e3a1", "git_dirty": "#f9e2af",
        "selection": "#45475a", "diff_added": "#a6e3a1", "diff_removed": "#f38ba8",
    },
    "catppuccin_latte": {
        "dark": False, "background": "#eff1f5", "foreground": "#4c4f69", "accent": "#8839ef", "surface": "#e7e9ee",
        "panel": "#dfe1e7", "secondary": "#1e66f5", "success": "#2a7a19", "warning": "#9a5b00", "error": "#d20f39",
        "muted": "#5d6071", "dim": "#686b7e", "border": "#bcc0cc", "focus": "#657cfd", "user_bg": "#e4e6eb",
        "pending_bg": "#e7e9ee", "success_bg": "#dbe5df", "error_bg": "#ecd6de", "code": "#c51e98",
        "model": "#bc4501", "path": "#0e7a80", "status_bg": "#e6e9ef", "git_clean": "#2a7a19", "git_dirty": "#9a5b00",
        "selection": "#ccd0da", "diff_added": "#2a7a19", "diff_removed": "#d20f39",
    },
    "rose_pine": {
        "dark": True, "background": "#191724", "foreground": "#e0def4", "accent": "#ebbcba", "surface": "#1f1d2e",
        "panel": "#26233a", "secondary": "#c4a7e7", "success": "#9ccfd8", "warning": "#f6c177", "error": "#eb6f92",
        "muted": "#908caa", "dim": "#827f97", "border": "#403d52", "focus": "#524f67", "user_bg": "#22202e",
        "pending_bg": "#1f1d2e", "success_bg": "#262936", "error_bg": "#2e1f2f", "code": "#f6c177",
        "model": "#c4a7e7", "path": "#9ccfd8", "status_bg": "#16141f", "git_clean": "#9ccfd8", "git_dirty": "#f6c177",
        "selection": "#403d52", "diff_added": "#9ccfd8", "diff_removed": "#eb6f92",
    },
    "rose_pine_dawn": {
        "dark": False, "background": "#faf4ed", "foreground": "#575279", "accent": "#286983", "surface": "#fffaf3",
        "panel": "#f2e9e1", "secondary": "#907aa9", "success": "#467881", "warning": "#986622", "error": "#a45a6f",
        "muted": "#6f6b87", "dim": "#726e7c", "border": "#dfdad9", "focus": "#cecacd", "user_bg": "#f1ebe7",
        "pending_bg": "#fffaf3", "success_bg": "#e8e7e2", "error_bg": "#f1e4e0", "code": "#9d5f5c",
        "model": "#7a6890", "path": "#56949f", "status_bg": "#f4ede8", "git_clean": "#467881", "git_dirty": "#986622",
        "selection": "#dfdad9", "diff_added": "#467881", "diff_removed": "#a45a6f",
    },
    "solarized_dark": {
        "dark": True, "background": "#002b36", "foreground": "#eee8d5", "accent": "#3794d6", "surface": "#073642",
        "panel": "#0d4250", "secondary": "#2aa198", "success": "#859900", "warning": "#b58900", "error": "#e56563",
        "muted": "#839496", "dim": "#7e9097", "border": "#586e75", "focus": "#268bd2", "user_bg": "#0b343d",
        "pending_bg": "#073642", "success_bg": "#0d3630", "error_bg": "#16303a", "code": "#dd629e",
        "model": "#8488cd", "path": "#2aa198", "status_bg": "#00212b", "git_clean": "#859900", "git_dirty": "#b58900",
        "selection": "#094454", "diff_added": "#859900", "diff_removed": "#e56563",
    },
    "solarized_light": {
        "dark": False, "background": "#fdf6e3", "foreground": "#073642", "accent": "#2076b2", "surface": "#eee8d5",
        "panel": "#e4ddc8", "secondary": "#2aa198", "success": "#687700", "warning": "#8f6c00", "error": "#d5302e",
        "muted": "#586e75", "dim": "#5f747b", "border": "#93a1a1", "focus": "#268bd2", "user_bg": "#f0ecda",
        "pending_bg": "#eee8d5", "success_bg": "#eee9cc", "error_bg": "#f9e2d0", "code": "#c8337c",
        "model": "#666ab8", "path": "#2aa198", "status_bg": "#eee8d5", "git_clean": "#687700", "git_dirty": "#8f6c00",
        "selection": "#e4ddc8", "diff_added": "#687700", "diff_removed": "#d5302e",
    },
    "github_dark": {
        "dark": True, "background": "#0d1117", "foreground": "#e6edf3", "accent": "#4493f8", "surface": "#151b23",
        "panel": "#212830", "secondary": "#a371f7", "success": "#3fb950", "warning": "#d29922", "error": "#f85149",
        "muted": "#9198a1", "dim": "#757d87", "border": "#3d444d", "focus": "#1f6feb", "user_bg": "#171c22",
        "pending_bg": "#151b23", "success_bg": "#12211c", "error_bg": "#24171c", "code": "#ff7b72",
        "model": "#d2a8ff", "path": "#79c0ff", "status_bg": "#010409", "git_clean": "#3fb950", "git_dirty": "#d29922",
        "selection": "#1f3a5f", "diff_added": "#3fb950", "diff_removed": "#f85149",
    },
    "github_light": {
        "dark": False, "background": "#ffffff", "foreground": "#1f2328", "accent": "#0550ae", "surface": "#f6f8fa",
        "panel": "#eaeef2", "secondary": "#8250df", "success": "#1a7f37", "warning": "#9a6700", "error": "#cf222e",
        "muted": "#59636e", "dim": "#6e7781", "border": "#d1d9e0", "focus": "#0969da", "user_bg": "#f3f4f4",
        "pending_bg": "#f6f8fa", "success_bg": "#e8f2eb", "error_bg": "#fae8ea", "code": "#8250df",
        "model": "#bc4c00", "path": "#0969da", "status_bg": "#f6f8fa", "git_clean": "#1a7f37", "git_dirty": "#9a6700",
        "selection": "#ddf4ff", "diff_added": "#1a7f37", "diff_removed": "#cf222e",
    },
    "dark": {
        "dark": True, "background": "#1e2228", "foreground": "#c8ccd4", "accent": "#61afef", "surface": "#262a31",
        "panel": "#30353e", "secondary": "#56b6c2", "success": "#98c379", "warning": "#e5c07b", "error": "#e06c75",
        "muted": "#9399a5", "dim": "#848c9a", "border": "#3a3f4b", "focus": "#61afef", "user_bg": "#2a2f38",
        "pending_bg": "#232832", "success_bg": "#22262d", "error_bg": "#33262b", "code": "#c678dd",
        "model": "#c678dd", "path": "#56b6c2", "status_bg": "#1a1d22", "git_clean": "#98c379", "git_dirty": "#e5c07b",
        "selection": "#3e4451", "diff_added": "#98c379", "diff_removed": "#e06c75",
    },
    "light": {
        "dark": False, "background": "#ffffff", "foreground": "#1f2328", "accent": "#0969da", "surface": "#f6f8fa",
        "panel": "#e8ecf0", "secondary": "#1b7c83", "success": "#1a7f37", "warning": "#9a6700", "error": "#cf222e",
        "muted": "#59636e", "dim": "#6c7682", "border": "#d0d7de", "focus": "#0969da", "user_bg": "#f0f3f6",
        "pending_bg": "#f1f6fd", "success_bg": "#f6f8fa", "error_bg": "#ffebe9", "code": "#8250df",
        "model": "#8250df", "path": "#1b7c83", "status_bg": "#f6f8fa", "git_clean": "#1a7f37", "git_dirty": "#9a6700",
        "selection": "#b6e3ff", "diff_added": "#1a7f37", "diff_removed": "#cf222e",
    },
}


def names_of(path):
    return FAMILIES.get(path.stem, (path.stem,))


class BundledThemesTest(ItemTest):
    def test_the_live_theme_items_are_the_expected_seventeen(self):
        self.assertEqual(len(THEME_FILES), 17)
        for stem in ("ayu_mirage", "everforest", "github", "kanagawa", "monokai", "one_dark", "rose_pine", "solarized", "classic"):
            self.assertIn(stem, [path.stem for path in THEME_FILES])
        for path in THEME_FILES:
            with self.subTest(theme=path.stem):
                registry, _ = load_one(self.tmp, path)
                for name in names_of(path):
                    self.assertEqual(registry.themes[name].dark, name not in LIGHT)

    def test_each_registers_exactly_its_names_with_every_colour_and_no_load_error(self):
        for path in THEME_FILES:
            with self.subTest(theme=path.stem):
                registry, errors = load_one(self.tmp, path)
                self.assertEqual(errors, [])
                self.assertEqual(list(registry.themes), list(names_of(path)))
                for spec in registry.themes.values():
                    self.assertEqual(set(spec.colors), {"background", "foreground", "accent", *THEME_COLORS})
                spec = registry.declared_settings[f"themes/{path.stem}"]
                self.assertEqual(spec.defaults, {"overrides": {}})
                self.assertIn("description", spec.schema["overrides"])

    def test_the_merged_families_keep_the_colours_of_the_items_they_absorbed(self):
        self.assertEqual(sorted(OLD_PALETTES), sorted(n for names in FAMILIES.values() for n in names if n in OLD_PALETTES))
        for family, names in FAMILIES.items():
            registry, _ = load_one(self.tmp, ROOT / "themes" / f"{family}.py")
            for name in names:
                with self.subTest(theme=name):
                    old = dict(OLD_PALETTES[name])
                    theme = registry.themes[name]
                    self.assertEqual(theme.dark, old.pop("dark"))
                    self.assertEqual(theme.colors, old)

    def test_the_absorbed_items_are_tombstones_that_register_nothing(self):
        for stem in TOMBSTONES:
            with self.subTest(theme=stem):
                family = next(f for f, names in FAMILIES.items() if stem in names)
                registry, errors = load_one(self.tmp, ROOT / "themes" / f"{stem}.py")
                self.assertEqual(registry.themes, {})
                self.assertEqual(errors, [])
                self.assertEqual(len(registry.problems), 1)
                self.assertIn(f"themes/{stem} is retired: merged into themes/{family}", registry.problems[0])

    def test_dim_reads_on_the_background_and_on_raised_rows_and_pending_differs_from_success(self):
        for path in THEME_FILES:
            for name, spec in load_one(self.tmp, path)[0].themes.items():
                colors = spec.colors
                with self.subTest(theme=name):
                    self.assertGreaterEqual(ratio(colors["dim"], colors["background"]), 4.5)
                    self.assertGreaterEqual(ratio(colors["dim"], colors["panel"]), 3.0)
                    self.assertGreaterEqual(ratio(colors["muted"], colors["panel"]), 3.0)
                    self.assertGreater(ratio(colors["muted"], colors["background"]), ratio(colors["dim"], colors["background"]))
                    for text in ("foreground", "muted", "accent", "error", "success", "warning", "code", "model"):
                        self.assertGreaterEqual(ratio(colors[text], colors["background"]), 4.5, text)
                    self.assertNotEqual(colors["pending_bg"], colors["success_bg"])
                    self.assertGreaterEqual(ratio(colors["foreground"], colors["success_bg"]), 4.5)

    def test_latte_code_model_and_focus_are_legible(self):
        colors = load_one(self.tmp, ROOT / "themes" / "catppuccin.py")[0].themes["catppuccin_latte"].colors
        self.assertGreaterEqual(ratio(colors["code"], colors["background"]), 4.5)
        self.assertGreaterEqual(ratio(colors["model"], colors["background"]), 4.5)
        self.assertGreaterEqual(ratio(colors["focus"], colors["background"]), 3.0)

    def test_overrides_replace_single_colours(self):
        for path in THEME_FILES:
            with self.subTest(theme=path.stem):
                name = names_of(path)[-1]
                base = load_one(self.tmp, path)[0].themes
                overrides = {"accent": "#FF8800", "dim": "#123456"}
                settings = user_settings(f"themes/{path.stem}", {"overrides": {name: overrides} if path.stem in FAMILIES else overrides})
                registry, errors = load_one(self.tmp, path, settings)
                self.assertEqual(errors, [])
                colors = registry.themes[name].colors
                self.assertEqual((colors["accent"], colors["dim"]), ("#ff8800", "#123456"))
                self.assertEqual(colors["background"], base[name].colors["background"])
                self.assertEqual(registry.themes[name].dark, base[name].dark)
                for other in names_of(path)[:-1]:  # a family's other themes are untouched
                    self.assertEqual(registry.themes[other].colors, base[other].colors)

    def test_bad_overrides_are_load_errors_that_keep_the_valid_ones_and_never_crash(self):
        path = ROOT / "themes" / "dracula.py"
        overrides = {"accent": "#ff8800", "nope": "#ffffff", "dark": "#000000", "error": "red", "muted": 5}
        registry, errors = load_one(self.tmp, path, user_settings("themes/dracula", {"overrides": overrides}))
        self.assertEqual(len(errors), 1)
        for fragment in ("themes/dracula.overrides", "unknown colour 'nope'", "unknown colour 'dark'", "error must be #rrggbb", "muted must be #rrggbb"):
            self.assertIn(fragment, errors[0])
        self.assertEqual(registry.themes["dracula"].colors["accent"], "#ff8800")
        self.assertEqual(registry.themes["dracula"].colors["error"], load_one(self.tmp, path)[0].themes["dracula"].colors["error"])

    def test_family_overrides_are_keyed_by_theme_name_and_bad_ones_are_load_errors(self):
        path = ROOT / "themes" / "solarized.py"
        bad = {"overrides": {"sepia": {}, "solarized_light": {"accent": "blue", "glow": "#fff"}, "solarized_dark": ["accent"]}}
        registry, errors = load_one(self.tmp, path, user_settings("themes/solarized", bad))
        self.assertEqual(len(errors), 1)
        for fragment in ("unknown theme 'sepia'", "solarized_light: accent must be #rrggbb", "unknown colour 'glow'", "solarized_dark must be an object"):
            self.assertIn(fragment, errors[0])
        self.assertEqual(list(registry.themes), ["solarized_dark", "solarized_light"])
        flat = {"overrides": {"accent": "#ff8800"}}  # the one-theme items' flat shape names no theme
        _, errors = load_one(self.tmp, path, user_settings("themes/solarized", flat))
        self.assertIn("unknown theme 'accent'", errors[0])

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
