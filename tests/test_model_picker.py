"""model_picker: /model opens ctx.ui.pick over the provider's models; arrangement, settings, completion."""

from __future__ import annotations

import contextlib
import importlib.util
import io
import unittest
from types import SimpleNamespace
from unittest import mock

from minimal.core import session as session_mod
from minimal.core.app import App
from minimal.extensions.registry import Registry
from minimal.ui.commands import register_builtin_commands

from support import ROOT, ItemTest

ITEM = "widgets/model_picker.py"


def load_module():
    spec = importlib.util.spec_from_file_location("marketplace_model_picker_under_test", ROOT / ITEM)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class ModelPickerTest(ItemTest, unittest.TestCase):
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

    def run_model(self, core, choice, args=""):
        """Run ``/model`` with the dialog answering ``choice``; returns ``(pick call args, pick call kwargs, output)``."""
        out = io.StringIO()
        with mock.patch.object(core.frontend, "pick", return_value=choice) as pick:
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
                core.run_command(f"/model {args}".rstrip())
        return pick, out.getvalue()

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
            ({"sort": "random"}, "sort"),
            ({"max_height": 14}, "unknown setting 'max_height'"),
        ):
            with self.subTest(settings):
                _, errors = self.load(ITEM, **settings)
                self.assertEqual(len(errors), 1, errors)
                self.assertIn(needle, errors[0])

    def test_disabled_registers_no_command(self):
        registry, errors = self.load(ITEM, enabled=False)
        self.assertEqual((errors, registry.widgets, "model" in registry.commands), ([], {}, False))

    def test_it_registers_a_command_and_no_widget(self):
        registry, errors = self.load(ITEM)
        self.assertEqual((errors, registry.widgets, "model" in registry.commands), ([], {}, True))

    def test_model_completion_offers_favourites_the_current_model_and_the_last_list(self):
        registry, _ = self.load(ITEM, favourites=["zeta"], hide=["^llama"])
        complete = registry.commands["model"].complete
        ctx = SimpleNamespace(model="gpt-4")
        self.assertEqual(complete("", ctx), ["zeta", "gpt-4"])
        self.assertEqual(complete("GPT", ctx), ["gpt-4"])
        self.assertEqual(complete("3", ctx), [])  # a number: the built-in picks by index

    # --- the dialog ---------------------------------------------------------------

    def test_rows_mark_current_and_favourite_and_the_choice_is_set(self):
        core = self.app({"favourites": ["zeta"]})
        pick, out = self.run_model(core, "gpt-5")
        (title, rows), kwargs = pick.call_args
        self.assertEqual(title, "Model · fake")
        self.assertEqual(
            rows,
            [
                ("zeta", "  ★ zeta", ""),
                ("claude-a", "    claude-a", ""),
                ("gpt-4", "●   gpt-4", "(current)"),
                ("gpt-5", "    gpt-5", ""),
                ("llama-3", "    llama-3", ""),
            ],
        )
        self.assertTrue(kwargs["filter"])
        self.assertEqual(core.model, "gpt-5")
        self.assertIn("Model: gpt-5", out)

    def test_cancelling_leaves_the_model_and_says_so(self):
        core = self.app()
        _, out = self.run_model(core, None)
        self.assertEqual(core.model, "gpt-4")
        self.assertIn("Model unchanged: gpt-4", out)

    def test_hidden_models_are_not_listed(self):
        core = self.app({"hide": ["^claude", "zeta"]})
        pick, _ = self.run_model(core, None)
        self.assertEqual([row[0] for row in pick.call_args.args[1]], ["gpt-4", "gpt-5", "llama-3"])

    def test_alpha_sort_orders_by_name_ignoring_case(self):
        core = self.app({"sort": "alpha"}, models=["Zed", "beta", "Alpha", "gpt-4"])
        pick, _ = self.run_model(core, None)
        self.assertEqual([row[0] for row in pick.call_args.args[1]], ["Alpha", "beta", "gpt-4", "Zed"])

    def test_filter_title_markers_and_labels_are_settings(self):
        core = self.app(
            {"filter": False, "current_marker": ">", "current_label": "", "title": "Pick {provider}", "favourite_marker": ""}
        )
        pick, _ = self.run_model(core, None)
        (title, rows), kwargs = pick.call_args
        self.assertEqual((title, kwargs["filter"]), ("Pick fake", False))
        self.assertEqual(rows[1], ("gpt-4", "> gpt-4", ""))
        self.assertEqual(rows[0], ("claude-a", "  claude-a", ""))

    def test_empty_markers_leave_plain_names(self):
        core = self.app({"current_marker": "", "current_label": "", "favourite_marker": "", "favourites": ["zeta"]})
        pick, _ = self.run_model(core, None)
        self.assertEqual([row[1] for row in pick.call_args.args[1]], ["zeta", "claude-a", "gpt-4", "gpt-5", "llama-3"])

    def test_direct_set_skips_the_dialog(self):
        core = self.app()
        pick, _ = self.run_model(core, None, "zeta")
        pick.assert_not_called()
        self.assertEqual(core.model, "zeta")

    def test_completion_offers_the_models_the_dialog_last_listed(self):
        core = self.app()
        complete = core.registry.commands["model"].complete
        ctx = SimpleNamespace(model="gpt-4")
        self.assertEqual(complete("", ctx), ["gpt-4"])  # nothing listed yet
        self.run_model(core, None)
        self.assertEqual(complete("", ctx), self.MODELS)
        self.assertEqual(complete("gpt", ctx), ["gpt-4", "gpt-5"])

    # --- numbers --------------------------------------------------------------------

    def test_a_number_picks_by_index_through_the_built_in_command(self):
        core = self.app()
        with contextlib.redirect_stdout(io.StringIO()):
            core.run_command("/model 3")  # the built-in picks by number
        self.assertEqual(core.model, "gpt-5")


if __name__ == "__main__":
    unittest.main()
