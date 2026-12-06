"""style_pack: the stylesheet follows the settings, uses only theme variables, and bad values name their key."""

from __future__ import annotations

import importlib.util
import unittest

from minimal.core.host import Host
from minimal.ui.tui.app import MinimalTui
from minimal.ui.tui.composer import Composer
from support import ROOT, ItemTest

ITEM = "widgets/style_pack.py"


def load_module(path):
    spec = importlib.util.spec_from_file_location(path.stem, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class StylePackTest(ItemTest, unittest.IsolatedAsyncioTestCase):
    def css(self, settings=None):
        app = self.make_app(ITEM, [], settings=settings)
        return next(spec.css for spec in app.registry.css.values() if spec.name == "style_pack")

    def test_defaults_keep_the_old_look_and_use_only_theme_variables(self):
        css = self.css()
        self.assertIn(".user { border-left: thick $accent; }", css)
        self.assertIn(".tool.-pending { border-left: thick $warning; }", css)
        self.assertIn("Markdown.assistant { padding: 0 1 0 2; }", css)
        self.assertIn("#composer { border: round $border-muted; }", css)
        self.assertIn("#composer:focus-within { border: round $border-blue; }", css)
        self.assertNotIn("margin-top", css)
        self.assertNotIn("#", css.replace("#composer", ""))
        self.assertNotIn("-style-pack", css)

    def test_registers_no_widget_and_no_placement(self):
        self.assertEqual(self.make_app(ITEM, []).registry.widgets, {})

    def test_settings_change_the_rules(self):
        css = self.css(
            {
                "gutter_style": "tall",
                "composer_border": "heavy",
                "assistant_indent": 4,
                "colors": {"user": "secondary", "composer_focus": "$accent", "pending": "git_dirty"},
            }
        )
        self.assertIn(".user { border-left: tall $secondary; }", css)
        self.assertIn(".tool.-pending { border-left: tall $status-git-dirty; }", css)
        self.assertIn("Markdown.assistant { padding: 0 1 0 4; }", css)
        self.assertIn("#composer { border: heavy $border-muted; }", css)
        self.assertIn("#composer:focus-within { border: heavy $accent; }", css)

    def test_gutters_off_and_composer_untouched_or_borderless(self):
        css = self.css({"gutters": False, "composer_border": "default"})
        self.assertNotIn("border-left", css)
        self.assertNotIn("#composer", css)
        self.assertIn("#composer { border: none; }", self.css({"composer_border": "none"}))

    def test_density_is_no_longer_a_setting(self):
        _, errors = self.load(ITEM, density="compact")
        self.assertEqual(len(errors), 1, errors)
        self.assertIn("unknown setting 'density'", errors[0])

    def test_disabled_registers_nothing(self):
        self.assertEqual(self.make_app(ITEM, [], settings={"enabled": False}).registry.css, {})

    def test_bad_values_are_load_errors_naming_the_key(self):
        for settings, needle in (
            ({"gutter_style": "wavy"}, "gutter_style"),
            ({"composer_border": "dotted"}, "composer_border"),
            ({"assistant_indent": 40}, "assistant_indent"),
            ({"colors": {"user": "#ff0000"}}, "colors.user"),
            ({"colors": {"gutter": "accent"}}, "no part 'gutter'"),
        ):
            with self.subTest(settings):
                _, errors = self.load(ITEM, **settings)
                self.assertEqual(len(errors), 1, errors)
                self.assertIn(needle, errors[0])

    async def test_ui_applies_the_stylesheet_and_follows_the_settings(self):
        from support import text_reply

        app = self.make_app(ITEM, [text_reply("ok")], settings={"composer_border": "heavy", "gutter_style": "tall"})
        app.provider_name = "fake"
        tui = MinimalTui(Host(app))
        async with tui.run_test() as pilot:
            await pilot.pause()
            self.assertEqual([location[0] for location in tui.ext_css], ["extension:widgets/style_pack:style_pack"])
            self.assertEqual(tui.query_one("#composer").styles.border_top[0], "heavy")
            tui.query_one("#prompt", Composer).set_text("hi")
            await pilot.press("enter")
            for _ in range(100):
                await pilot.pause(0.05)
                if not tui.busy:
                    break
            self.assertEqual(tui.query(".user").first().styles.border_left[0], "tall")

    async def test_every_gutter_and_border_style_parses(self):
        module = load_module(ROOT / ITEM)
        for gutter in module.GUTTER_STYLES:
            for border in module.COMPOSER_BORDERS:
                with self.subTest(gutter=gutter, border=border):
                    app = self.make_app(ITEM, [], settings={"gutter_style": gutter, "composer_border": border})
                    app.provider_name = "fake"
                    tui = MinimalTui(Host(app))
                    async with tui.run_test() as pilot:
                        await pilot.pause()
                        self.assertEqual(len(tui.ext_css), 1)


if __name__ == "__main__":
    unittest.main()
