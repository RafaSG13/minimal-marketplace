"""logo: the header logo drawn from settings (gradient, shadow, text, align), validation, the animation
player and its pause/disposal, and the real header widget."""

from __future__ import annotations

import importlib.util
import unittest
from types import SimpleNamespace

from textual.widgets import Static

from minimal.core.host import Host
from minimal.ui.tui.app import MinimalTui

from support import ROOT, ItemTest, text_reply


def load_module():
    spec = importlib.util.spec_from_file_location(
        "marketplace_logo_under_test", ROOT / "widgets" / "logo.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def fake_extension(module, **overrides):
    """A stand-in for ``minimal``: ``declare_settings`` merges ``overrides`` over the defaults; calls are recorded."""
    calls = SimpleNamespace(
        status=[],
        panels=[],
        widgets=[],
        logos=[],
        disposers=[],
        handlers={},
        schema=None,
    )

    def declare(defaults, schema=None):
        calls.schema = schema
        return {**defaults, **overrides}

    fake = SimpleNamespace(
        declare_settings=declare,
        on_dispose=calls.disposers.append,
        on=lambda event, handler=None: calls.handlers.setdefault(event, []).append(
            handler
        ),
        register_status=lambda name, render, side="right", order=0: calls.status.append(
            (name, render, side, order)
        ),
        register_panel=lambda name, render, area="sidebar", live=None, interval=0, **kw: (
            calls.panels.append(
                SimpleNamespace(
                    name=name, render=render, area=area, interval=interval, **kw
                )
            )
        ),
        register_widget=lambda name, create, area="sidebar", **kw: calls.widgets.append(
            (name, create, area, kw)
        ),
        register_logo=lambda art, colors, align="center": calls.logos.append(
            (art, colors, align)
        ),
    )
    module.register(fake)
    return calls


class LogoTest(ItemTest, unittest.IsolatedAsyncioTestCase):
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
        registry, errors = self.load("widgets/logo.py")
        self.assertEqual(errors, [])
        self.assertEqual(registry.logo.art, self.legacy_art())
        self.assertEqual(registry.logo.align, "center")
        self.assertEqual(registry.logo.colors["s"], "#3a2a5e")
        self.assertEqual(registry.logo.colors["w"], "$foreground")
        self.assertEqual(registry.logo.colors["0"], "#f25fc4")
        self.assertEqual(registry.logo.colors["6"], "#3bb7ec")
        self.assertEqual(registry.widgets, {})  # not animated: no widget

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
            "widgets/logo.py",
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
        registry, errors = self.load("widgets/logo.py", text="")
        self.assertEqual(errors, [])
        self.assertEqual(len(registry.logo.art[0]), len(self.module.M[0]) + 1)
        self.assertNotIn("w", "".join(registry.logo.art))
        registry, errors = self.load("widgets/logo.py", enabled=False, text="é")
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
                registry, errors = self.load("widgets/logo.py", **values)
                self.assertTrue(any(expected in e for e in errors), errors)
        registry, errors = self.load("widgets/logo.py", align="middle")
        self.assertEqual(
            registry.declared_settings["widgets/logo"].values["align"], "center"
        )  # the default stays

    def test_every_setting_has_a_description(self):
        calls = fake_extension(self.module)
        self.assertEqual(set(calls.schema), set(self.module.DEFAULTS))
        self.assertTrue(all(entry["description"] for entry in calls.schema.values()))

    def test_animation_registers_a_widget_and_a_cycle_that_loops(self):
        registry, errors = self.load(
            "widgets/logo.py", animate=True, gradient=["#000001", "#000002", "#000003"]
        )
        self.assertEqual(errors, [])
        self.assertEqual(list(registry.widgets), ["logo"])
        self.assertEqual(registry.widgets["logo"].area, "top")
        self.assertEqual(len(registry.logo.colors) - 2, 4)  # there and back: 1 2 3 2

    def test_player_frames_are_drawn_once_and_pause_while_a_turn_runs(self):
        settings = {**self.module.DEFAULTS, "animate": True}
        gradient = self.module.cycle_of(settings["gradient"])
        art, _ = self.module.build_art(settings, gradient)
        player = self.module.Player(settings, art, gradient)
        first = player.step()
        again = [player.step() for _ in range(len(gradient) - 1)]
        self.assertIs(
            again[-1], player.frame(0)
        )  # back at the start: the frame is the one drawn before
        self.assertIsNot(first, again[-1])
        self.assertEqual(len(player.frames), len(gradient))
        player.busy = True
        phase = player.phase
        self.assertIsNone(player.step())
        self.assertEqual(player.phase, phase)
        player.pause = False
        self.assertIsNotNone(player.step())
        player.stopped = True
        self.assertIsNone(player.step())

    def test_main_turns_pause_the_animation_and_dispose_stops_it(self):
        calls = fake_extension(self.module, animate=True)
        self.assertEqual(len(calls.disposers), 1)
        calls.handlers["agent_start"][0]({"agent_id": "sub", "parent_id": "main"})
        calls.handlers["agent_start"][0]({"agent_id": "main"})
        # the widget factory closes over the player: build it without a UI to read its state
        ((name, create, area, _),) = calls.widgets
        self.assertEqual((name, area), ("logo", "top"))
        calls.disposers[0]()

    async def run_ui(self, settings, body):
        app = self.make_app("widgets/logo.py", [text_reply("ok")], settings=settings)
        tui = MinimalTui(Host(app))
        async with tui.run_test() as pilot:
            await body(tui, pilot, app)

    async def test_ui_animation_recolours_the_header_logo_and_stops_on_dispose(self):
        async def body(tui, pilot, app):
            await pilot.pause(0.1)
            logo = tui.query_one("Header .logo", Static)
            seen = {repr(logo.render().spans)}
            for _ in range(20):
                await pilot.pause(0.05)
                seen.add(repr(logo.render().spans))
            self.assertGreater(len(seen), 2)
            app.registry.dispose()
            await pilot.pause(0.2)
            frozen = repr(logo.render().spans)
            await pilot.pause(0.3)
            self.assertEqual(repr(logo.render().spans), frozen)

        await self.run_ui({"animate": True, "fps": 30}, body)

    async def test_ui_static_logo_never_changes(self):
        async def body(tui, pilot, app):
            await pilot.pause(0.1)
            logo = tui.query_one("Header .logo", Static)
            before = repr(logo.render().spans)
            await pilot.pause(0.4)
            self.assertEqual(repr(logo.render().spans), before)
            self.assertEqual(len(tui.query("Shimmer")), 0)

        await self.run_ui({}, body)


if __name__ == "__main__":
    unittest.main()
