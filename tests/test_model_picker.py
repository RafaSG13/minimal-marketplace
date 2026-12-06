"""model_picker: /model opens a filterable list of the provider's models; arrangement, settings, completion, keys."""

from __future__ import annotations

import contextlib
import importlib.util
import io
import unittest
from types import SimpleNamespace

from minimal.core import session as session_mod
from minimal.core.app import App
from minimal.core.host import Host
from minimal.extensions.registry import Registry
from minimal.ui.commands import register_builtin_commands
from minimal.ui.tui.app import MinimalTui
from minimal.ui.tui.composer import Composer

from support import ROOT, ItemTest

ITEM = "widgets/model_picker.py"


def load_module():
    spec = importlib.util.spec_from_file_location("marketplace_model_picker_under_test", ROOT / ITEM)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class ModelPickerTest(ItemTest, unittest.IsolatedAsyncioTestCase):
    MODELS = ["claude-a", "gpt-4", "gpt-5", "llama-3", "zeta"]

    def setUp(self):
        super().setUp()
        self.module = load_module()

    def app(self, settings=None, models=None):
        """An ``App`` with the item and the built-in commands whose provider "fake" offers ``models``."""
        if settings is not None:
            self.write_settings(**{"widgets/model_picker": settings})
        core = App(
            registry=Registry(),
            session=session_mod.open_session("s"),
            cwd=str(self.tmp),
            auto_approve=True,
            trust_project=True,
            register_commands=register_builtin_commands,
            extra_extensions=[str(ROOT / ITEM)],
        )
        _, errors = core.reload_extensions()
        self.assertEqual(errors, [])
        core.provider_name = "fake"
        core.model = "gpt-4"
        core.available_models = lambda: (list(models or self.MODELS), None)
        return core

    def ui(self, settings=None, models=None):
        core = self.app(settings, models)
        return core, MinimalTui(Host(core))

    @staticmethod
    async def settle(pilot, tui):
        for _ in range(100):
            await pilot.pause(0.05)
            if not tui.busy:
                return

    async def open_picker(self, pilot, tui):
        tui.query_one("#prompt", Composer).set_text("/model")
        await pilot.press("enter")
        for _ in range(100):
            await pilot.pause(0.05)
            if tui.query_one("#model-picker").has_class("-open"):
                return tui.query_one("#model-picker")
        self.fail("the picker did not open")

    def labels(self, picker):
        return [picker.get_option_at_index(i).prompt.plain for i in range(picker.option_count)]

    # --- arrangement and settings -----------------------------------------------

    def test_arrange_pins_favourites_hides_and_sorts(self):
        hide = self.module.compile_hide(["^gpt"])
        self.assertEqual(
            self.module.arrange(self.MODELS, "gpt-4", ["zeta", "gpt-5", "missing"], hide, "provider"),
            ["zeta", "gpt-5", "claude-a", "gpt-4", "llama-3"],  # favourites stay; the current one is never hidden
        )
        self.assertEqual(self.module.arrange(["b", "A", "c", "b"], "c", [], [], "alpha"), ["A", "b", "c"])
        self.assertEqual(self.module.narrow(["Gpt-4", "x"], "GPT"), ["Gpt-4"])

    def test_names_are_one_printable_line(self):
        self.assertEqual(self.module.arrange(["a\x1b[31m\nb"], "", [], [], "provider"), ["a [31m b"])

    def test_narrow_without_text_keeps_every_name(self):
        self.assertEqual(self.module.narrow(["a", "b"], ""), ["a", "b"])

    def test_settings_are_validated_at_load(self):
        for settings, needle in (
            ({"hide": ["("]}, "not a valid regex"),
            ({"hide": [3]}, "hide entries"),
            ({"area": "sidebar"}, "area"),
            ({"sort": "random"}, "sort"),
            ({"max_height": 1}, "max_height"),
        ):
            with self.subTest(settings):
                _, errors = self.load(ITEM, **settings)
                self.assertEqual(len(errors), 1, errors)
                self.assertIn(needle, errors[0])

    def test_area_order_and_disabled(self):
        registry, errors = self.load(ITEM, area="top", order=5)
        self.assertEqual(errors, [])
        spec = registry.widgets["model_picker"]
        self.assertEqual((spec.area, spec.order), ("top", 5))
        registry, errors = self.load(ITEM, enabled=False)
        self.assertEqual((errors, registry.widgets, "model" in registry.commands), ([], {}, False))

    def test_model_completion_offers_favourites_the_current_model_and_the_last_list(self):
        registry, _ = self.load(ITEM, favourites=["zeta"], hide=["^llama"])
        complete = registry.commands["model"].complete
        ctx = SimpleNamespace(model="gpt-4")
        self.assertEqual(complete("", ctx), ["zeta", "gpt-4"])
        self.assertEqual(complete("GPT", ctx), ["gpt-4"])
        self.assertEqual(complete("3", ctx), [])  # a number: the built-in picks by index

    # --- the picker in the terminal UI ----------------------------------------------

    async def test_pick_with_the_keys_marks_current_and_favourite(self):
        core, tui = self.ui({"favourites": ["zeta"]})
        async with tui.run_test() as pilot:
            picker = await self.open_picker(pilot, tui)
            self.assertEqual(
                self.labels(picker),
                ["  ★ zeta", "    claude-a", "●   gpt-4  (current)", "    gpt-5", "    llama-3"],
            )
            self.assertEqual(picker.highlighted, 2)
            await pilot.press("down", "enter")
            await self.settle(pilot, tui)
        self.assertEqual(core.model, "gpt-5")

    async def test_type_to_filter_then_enter_and_escape_steps(self):
        core, tui = self.ui()
        async with tui.run_test() as pilot:
            picker = await self.open_picker(pilot, tui)
            await pilot.press("l", "l")
            await pilot.pause()
            self.assertEqual([label.strip() for label in self.labels(picker)], ["llama-3"])
            self.assertIn("filter: ll", picker.border_title)
            await pilot.press("backspace", "backspace", "z")
            await pilot.pause()
            self.assertEqual([label.strip() for label in self.labels(picker)], ["zeta"])
            await pilot.press("escape")  # clears the filter first
            await pilot.pause()
            self.assertEqual(picker.option_count, 5)
            self.assertTrue(picker.has_class("-open"))
            await pilot.press("q", "q", "q")
            await pilot.pause()
            self.assertEqual(self.labels(picker), ["no model matches"])
            await pilot.press("escape", "escape")
            await self.settle(pilot, tui)
            self.assertFalse(picker.has_class("-open"))
        self.assertEqual(core.model, "gpt-4")

    async def test_filter_off_ignores_typing_and_markers_and_title_are_settings(self):
        core, tui = self.ui(
            {"filter": False, "current_marker": ">", "current_label": "", "title": "Pick {provider}", "hint": "", "max_height": 5}
        )
        async with tui.run_test() as pilot:
            picker = await self.open_picker(pilot, tui)
            await pilot.press("l")
            await pilot.pause()
            self.assertEqual(picker.option_count, 5)
            self.assertEqual(self.labels(picker)[1], "> gpt-4")
            self.assertEqual(picker.border_title, "Pick fake")
            self.assertEqual(picker.styles.max_height.value, 5)
            await pilot.press("escape")
            await self.settle(pilot, tui)

    async def test_hidden_models_are_not_listed_and_direct_set_still_works(self):
        core, tui = self.ui({"hide": ["^claude", "zeta"]})
        async with tui.run_test() as pilot:
            picker = await self.open_picker(pilot, tui)
            self.assertEqual([label.strip("● ").split()[0] for label in self.labels(picker)], ["gpt-4", "gpt-5", "llama-3"])
            await pilot.press("escape")
            await self.settle(pilot, tui)
            tui.query_one("#prompt", Composer).set_text("/model zeta")
            await pilot.press("enter")
            for _ in range(100):
                await pilot.pause(0.05)
                if core.model == "zeta":
                    break
        self.assertEqual(core.model, "zeta")

    async def test_cancelling_leaves_the_model_and_says_so(self):
        core, tui = self.ui()
        async with tui.run_test() as pilot:
            picker = await self.open_picker(pilot, tui)
            await pilot.press("down", "escape")
            await self.settle(pilot, tui)
            self.assertFalse(picker.has_class("-open"))
        self.assertEqual(core.model, "gpt-4")

    async def test_alpha_sort_orders_the_list_by_name_ignoring_case(self):
        core, tui = self.ui({"sort": "alpha"}, models=["Zed", "beta", "Alpha", "gpt-4"])
        async with tui.run_test() as pilot:
            picker = await self.open_picker(pilot, tui)
            self.assertEqual([label.strip("● ").split()[0] for label in self.labels(picker)], ["Alpha", "beta", "gpt-4", "Zed"])
            await pilot.press("escape")
            await self.settle(pilot, tui)

    async def test_empty_markers_leave_plain_names(self):
        core, tui = self.ui(
            {"current_marker": "", "current_label": "", "favourite_marker": "", "favourites": ["zeta"]}
        )
        async with tui.run_test() as pilot:
            picker = await self.open_picker(pilot, tui)
            self.assertEqual(self.labels(picker), ["zeta", "claude-a", "gpt-4", "gpt-5", "llama-3"])
            await pilot.press("escape")
            await self.settle(pilot, tui)

    async def test_completion_offers_the_models_the_picker_last_listed(self):
        core, tui = self.ui()
        complete = core.registry.commands["model"].complete
        ctx = SimpleNamespace(model="gpt-4")
        self.assertEqual(complete("", ctx), ["gpt-4"])  # nothing listed yet
        async with tui.run_test() as pilot:
            await self.open_picker(pilot, tui)
            await pilot.press("escape")
            await self.settle(pilot, tui)
        self.assertEqual(complete("", ctx), self.MODELS)
        self.assertEqual(complete("gpt", ctx), ["gpt-4", "gpt-5"])

    # --- without the terminal UI ------------------------------------------------------

    def test_without_a_picker_widget_the_built_in_model_command_lists_and_sets(self):
        core = self.app()
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            core.run_command("/model")
        listing = out.getvalue()
        for name in self.MODELS:
            self.assertIn(name, listing)
        self.assertEqual(core.model, "gpt-4")
        with contextlib.redirect_stdout(io.StringIO()):
            core.run_command("/model 3")  # the built-in picks by number
        self.assertEqual(core.model, "gpt-5")


if __name__ == "__main__":
    unittest.main()
