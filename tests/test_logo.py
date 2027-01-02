"""logo: the header logo drawn from settings (gradient, shadow, text, align), validation, and what
the animation draws and when it pauses."""

from __future__ import annotations

import importlib.util
import unittest

from support import ROOT, ItemTest


def load_module():
    spec = importlib.util.spec_from_file_location(
        "marketplace_logo_under_test", ROOT / "widgets" / "logo" / "__init__.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class LogoTest(ItemTest):
    def setUp(self):
        super().setUp()
        self.module = load_module()

    def legacy_art(self):
        """The art the two old items built: the 1.3 algorithm with its constants."""
        m = self.module.M
        font = {
            "m": ["#####", "#.#.#", "#.#.#", "#.#.#", "#.#.#"],
            "i": ["#", ".", "#", "#", "#"],
            "n": ["####", "#..#", "#..#", "#..#", "#..#"],
            "a": ["####", "...#", "####", "#..#", "####"],
            "l": ["#.", "#.", "#.", "#.", "##"],
        }
        word = [".".join(font[c][r] for c in "minimal") for r in range(5)]
        height, width = len(m), len(m[0])
        canvas = [["."] * (width + 1 + 3 + len(word[0])) for _ in range(height + 1)]
        for y in range(height):
            for x in range(width):
                if m[y][x] == "#":
                    canvas[y + 1][x + 1] = "s"
        for y in range(height):
            for x in range(width):
                if m[y][x] == "#":
                    canvas[y][x] = "0123456789"[(x + y) * 7 // (width + height - 1)]
        top = (height + 1 - 5) // 2 + 1
        for r, line in enumerate(word):
            for x, pixel in enumerate(line):
                if pixel == "#":
                    canvas[top + r][width + 4 + x] = "w"
        return ["".join(r) for r in canvas]

    def test_defaults_draw_exactly_the_old_logo(self):
        registry, errors = self.load("widgets/logo")
        self.assertEqual(errors, [])
        self.assertEqual(registry.logo.art, self.legacy_art())
        self.assertEqual(registry.logo.align, "center")
        self.assertEqual(registry.logo.colors["s"], "#3a2a5e")
        self.assertEqual(registry.logo.colors["w"], "$foreground")
        self.assertEqual(registry.logo.colors["0"], "#f25fc4")
        self.assertEqual(registry.logo.colors["6"], "#3bb7ec")
        self.assertEqual(registry.panels, {})  # not animated: nothing but the logo

    def test_every_glyph_is_five_rows_of_one_width(self):
        for ch, glyph in self.module.FONT.items():
            with self.subTest(glyph=ch):
                self.assertEqual(len(glyph), 5)
                self.assertEqual(len({len(row) for row in glyph}), 1)
        self.assertTrue(
            set("abcdefghijklmnopqrstuvwxyz0123456789-_ ") <= set(self.module.FONT)
        )

    def test_settings_choose_gradient_shadow_text_colour_and_align(self):
        registry, errors = self.load(
            "widgets/logo",
            gradient=["$accent", "#112233"],
            shadow="",
            text="Hi 5",
            text_color="#ffffff",
            align="left",
        )
        self.assertEqual(errors, [])
        logo = registry.logo
        self.assertEqual(logo.align, "left")
        self.assertEqual(
            logo.colors, {"0": "$accent", "1": "#112233", "w": "#ffffff"}
        )  # no shadow key
        self.assertNotIn("s", "".join(logo.art))
        self.assertEqual(
            len(logo.art[0]),
            len(self.module.M[0]) + 1 + 3 + len(self.module.wordmark("hi 5")[0]),
        )

    def test_empty_text_draws_only_the_m_and_disabled_registers_nothing(self):
        registry, errors = self.load("widgets/logo", text="")
        self.assertEqual(errors, [])
        self.assertEqual(len(registry.logo.art[0]), len(self.module.M[0]) + 1)
        self.assertNotIn("w", "".join(registry.logo.art))
        registry, errors = self.load("widgets/logo", enabled=False, text="é")
        self.assertEqual((errors, registry.logo), ([], None))

    def test_bad_settings_are_load_errors_that_name_the_fix(self):
        cases = {
            "align": ({"align": "middle"}, "extensions.settings.widgets/logo.align"),
            "fps": ({"fps": 0}, "extensions.settings.widgets/logo.fps"),
            "glyph": ({"text": "héllo"}, "pixel font"),
            "length": ({"text": "x" * 17}, "at most 16"),
            "colour": ({"gradient": ["red"]}, "not a #rrggbb colour"),
            "shadow": ({"shadow": "blue"}, "'shadow'"),
            "none": ({"gradient": []}, "1 to 30"),
            "many": ({"gradient": ["#000000"] * 31}, "1 to 30"),
        }
        for label, (values, expected) in cases.items():
            with self.subTest(label):
                registry, errors = self.load("widgets/logo", **values)
                self.assertTrue(any(expected in e for e in errors), errors)
        registry, errors = self.load("widgets/logo", align="middle")
        self.assertEqual(
            registry.declared_settings["widgets/logo"].values["align"], "center"
        )  # the default stays

    def test_every_setting_has_a_description(self):
        self.assertEqual(set(self.module.SCHEMA), set(self.module.DEFAULTS))
        self.assertTrue(all(entry["description"] for entry in self.module.SCHEMA.values()))

    def test_the_animation_takes_the_header_and_pauses_while_the_main_agent_works(self):
        colours = ["#000001", "#000002", "#000003"]
        app = self.make_app("widgets/logo", [], settings={"animate": True, "fps": 30, "gradient": colours})
        self.assertIsNone(app.registry.logo)
        panel = app.registry.panels["logo"]
        self.assertEqual("header", panel.area)

        def props():
            return panel.render(app.context).props["props"]

        shown = props()
        self.assertEqual(["#000001", "#000002", "#000003", "#000002"], [shown["palette"][key] for key in shown["flows"]])
        self.assertEqual((30, False), (shown["fps"], shown["paused"]))
        for event, agent, paused in (
            ("agent_start", "sub", False),
            ("agent_start", "main", True),
            ("agent_end", "sub", True),
            ("agent_end", "main", False),
        ):
            app.registry.emit(event, {"agent_id": agent})
            self.assertEqual(paused, props()["paused"], (event, agent))


if __name__ == "__main__":
    unittest.main()
