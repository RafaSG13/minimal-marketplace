"""callouts: alert blockquotes are drawn from the settings, wrapped to the width, cleaned, and bad settings fail the load."""

from __future__ import annotations

import unittest

from support import ItemTest

ITEM = "widgets/callouts.py"


class CalloutsTest(ItemTest):
    def render(self, app, alert="note", text="hello", width=40):
        return app.registry.renderers["blockquote:alert"].render(None, {"alert": alert, "text": text, "width": width})

    def test_defaults_draw_icon_title_and_bar_as_before(self):
        app = self.make_app(ITEM, [])
        self.assertEqual(self.render(app), [[("ⓘ Note", "bold accent")], [("▎ ", "accent"), "hello"]])
        self.assertEqual(self.render(app, "caution")[0], [("✘ Caution", "bold error")])
        self.assertIn("alert blockquotes", app.context.system_prompt())

    def test_icons_titles_styles_and_bar_are_settings(self):
        app = self.make_app(
            ITEM,
            [],
            settings={
                "icons": {"note": "i", "tip": ""},
                "titles": {"note": "FYI", "warning": ""},
                "styles": {"note": "$code", "tip": "#ff8800"},
                "bar": "| ",
            },
        )
        self.assertEqual(self.render(app), [[("i FYI", "bold $code")], [("| ", "$code"), "hello"]])
        self.assertEqual(self.render(app, "tip")[0], [("Tip", "bold #ff8800")])
        self.assertEqual(self.render(app, "warning")[0], [("⚠", "bold warning")])

    def test_no_title_and_no_icon_drops_the_heading_line(self):
        app = self.make_app(ITEM, [], settings={"icons": {"note": ""}, "titles": {"note": ""}})
        self.assertEqual(self.render(app), [[("▎ ", "accent"), "hello"]])

    def test_long_lines_wrap_to_the_width_and_wrap_can_be_turned_off(self):
        text = "word " * 20
        app = self.make_app(ITEM, [])
        rows = self.render(app, text=text, width=30)[1:]
        self.assertGreater(len(rows), 2)
        self.assertTrue(all(len(row[1]) <= 28 for row in rows))
        flat = self.make_app(ITEM, [], settings={"wrap": False}, session_id="flat")
        self.assertEqual(len(self.render(flat, text=text, width=30)), 2)

    def test_model_text_is_cleaned(self):
        app = self.make_app(ITEM, [])
        rows = self.render(app, text="a\x1b[31mred\x07\nb")
        self.assertEqual([row[1] for row in rows[1:]], ["a [31mred", "b"])

    def test_prompt_hint_off_and_disabled(self):
        app = self.make_app(ITEM, [], settings={"prompt_hint": False})
        self.assertNotIn("alert blockquotes", app.context.system_prompt())
        app = self.make_app(ITEM, [], settings={"enabled": False}, session_id="off")
        self.assertNotIn("blockquote:alert", app.registry.renderers)
        self.assertNotIn("alert blockquotes", app.context.system_prompt())

    def test_bad_settings_are_load_errors(self):
        for settings, needle in (
            ({"icons": {"danger": "!"}}, "no kind 'danger'"),
            ({"icons": {"note": 1}}, "icons.note"),
            ({"styles": {"note": "chartreuse"}}, "unknown style"),
        ):
            with self.subTest(settings):
                _, errors = self.load(ITEM, **settings)
                self.assertEqual(len(errors), 1, errors)
                self.assertIn(needle, errors[0])


if __name__ == "__main__":
    unittest.main()
