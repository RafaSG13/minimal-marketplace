"""context_gauge: the context-window gauge line, where the window comes from, settings validation, panel
placement and the real panel after a turn."""

from __future__ import annotations

import importlib.util
import unittest
from types import SimpleNamespace

from minimal.core.host import Host
from minimal.providers.base import Usage
from minimal.ui.tui.app import MinimalTui
from minimal.ui.tui.composer import Composer
from minimal.ui.tui.widgets import PanelView

from support import ROOT, ItemTest, text_reply


def load_module():
    spec = importlib.util.spec_from_file_location(
        "marketplace_context_gauge_under_test", ROOT / "widgets" / "context_gauge.py"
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


def rows(lines):
    """Each line of styled pieces as its text."""
    return ["".join(p if isinstance(p, str) else p[0] for p in line) for line in lines]


class ContextGaugeTest(ItemTest, unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        super().setUp()
        self.module = load_module()
        self.settings = dict(self.module.DEFAULTS)

    def ctx(self, model="claude-x", window=None, tokens=20_000, messages=()):
        return SimpleNamespace(
            model=model,
            context_window=window,
            context_tokens=tokens,
            messages=list(messages),
        )

    def line(self, tokens=100_000, window=200_000, usage=None, **overrides):
        settings = {**self.settings, **overrides}
        problems, glyphs, styles = self.module.check_settings(settings)
        self.assertEqual(problems, [])
        return self.module.build_line(tokens, window, usage, settings, glyphs, styles)

    def test_default_line_is_the_old_gauge(self):
        text = rows(
            [self.line(usage={"input_tokens": 1000, "cache_read_tokens": 250})]
        )[0]
        self.assertEqual(
            text, "ctx ▕" + "█" * 12 + "░" * 12 + "▏ 100.0k/200k 50% · cache 25%"
        )

    def test_window_comes_from_limits_then_limit_then_the_model_then_the_fallback(self):
        window = self.module.window_of
        self.assertEqual(window(self.ctx(window=1_000_000), self.settings), 1_000_000)
        self.assertEqual(window(self.ctx(window=None), self.settings), 200_000)
        self.assertEqual(
            window(self.ctx(window=1_000_000), {**self.settings, "limit": 50_000}),
            50_000,
        )
        limits = {
            **self.settings,
            "limit": 50_000,
            "limits": {"claude": 111, "claude-x": 222, "gpt": 333},
        }
        self.assertEqual(
            window(self.ctx(model="claude-xl", window=999), limits), 222
        )  # the longest prefix wins
        self.assertEqual(window(self.ctx(model="other", window=999), limits), 50_000)
        self.assertEqual(
            window(
                self.ctx(model=None, window=None),
                {**self.settings, "fallback_limit": 7},
            ),
            7,
        )

    def test_label_width_glyphs_styles_and_parts_are_settings(self):
        text = self.line(
            width=10,
            label="",
            glyphs={"left": "[", "right": "]", "fill": "#", "empty": "-"},
            show_percent=False,
            show_cache=False,
        )
        self.assertEqual(rows([text])[0], "[#####-----] 100.0k/200k")
        full = rows(
            [self.line(tokens=300_000, width=4, show_numbers=False, label="ctx:")]
        )[0]
        self.assertEqual(full, "ctx: ▕████▏ 100%")
        self.assertEqual(
            rows([self.line(tokens=1, window=1_000_000)])[0].split("▏ ")[1],
            "0.0k/1M 0%",
        )
        styles = {
            "ok": "$accent",
            "warn": "bold",
            "crit": "underline",
            "empty": "dim",
            "label": "dim",
        }
        for tokens, ok in (
            (10_000, "$accent"),
            (120_000, "bold"),
            (190_000, "underline"),
        ):
            self.assertEqual(self.line(tokens=tokens, styles=styles)[2][1], ok)

    def test_partial_cells_use_the_eighths_glyphs(self):
        text = rows(
            [self.line(tokens=500, window=24_000, glyphs={"eighths": "1234567"})]
        )[0]  # 4 eighths: one cell
        self.assertIn("▕4" + "░" * 23 + "▏", text)
        text = rows(
            [self.line(tokens=1_500, window=24_000, glyphs={"eighths": "1234567"})]
        )[0]  # 12 eighths
        self.assertIn("▕█4" + "░" * 22 + "▏", text)

    def test_bad_settings_are_refused_with_the_fix(self):
        for bad, expected in (
            ({"glyphs": {"eighths": "abc"}}, "needs 7 characters"),
            ({"warn": 0.9, "crit": 0.5}, "'warn' must not exceed 'crit'"),
            ({"limits": {"x": 0}}, "limits.x"),
            ({"limits": {"x": "big"}}, "limits.x"),
            ({"styles": {"ok": "neon"}}, "styles.ok"),
            ({"glyphs": {"nope": "x"}}, "no entry 'nope'"),
        ):
            with self.subTest(bad=bad):
                with self.assertRaisesRegex(
                    ValueError, f"context_gauge settings:.*{expected}"
                ):
                    fake_extension(self.module, **bad)

    def test_schema_validates_the_user_values_when_loaded(self):
        registry, errors = self.load(
            "widgets/context_gauge.py", width=1, area="nowhere", warn=2.0
        )
        for key in ("width", "area", "warn"):
            self.assertTrue(
                any(f"widgets/context_gauge.{key}" in e for e in errors), errors
            )
        self.assertEqual(registry.panels["context_gauge"].area, "bottom")

    def test_panel_placement_title_and_disable_come_from_the_settings(self):
        calls = fake_extension(self.module, area="footer", order=3, title="CONTEXT")
        panel = calls.panels[0]
        self.assertEqual(
            (panel.area, panel.order, panel.title, panel.collapsible),
            ("footer", 3, "CONTEXT", True),
        )
        self.assertIsNone(fake_extension(self.module).panels[0].title)
        self.assertEqual(fake_extension(self.module, enabled=False).panels, [])

    def test_render_hides_without_context_tokens_and_reads_the_real_window(self):
        render = fake_extension(self.module).panels[0].render
        self.assertIsNone(render(self.ctx(tokens=None)))
        text = rows(render(self.ctx(tokens=50_000, window=1_000_000)))[0]
        self.assertTrue(text.endswith("50.0k/1M 5%"), text)

    async def test_ui_gauge_follows_the_models_window(self):
        core = self.make_app(
            "widgets/context_gauge.py",
            [text_reply("done", usage=Usage(100_000, 10))],
            settings={"limits": {"m": 400_000}, "title": "CTX"},
        )
        tui = MinimalTui(Host(core))
        async with tui.run_test() as pilot:
            tui.query_one("#prompt", Composer).set_text("hi")
            await pilot.press("enter")
            panel = None
            for _ in range(100):
                await pilot.pause(0.05)
                panel = next(
                    (p for p in tui.query(PanelView) if p.spec.name == "context_gauge"),
                    None,
                )
                if panel is not None and panel.display and not tui.busy:
                    break
            text = str(panel.render())
            self.assertIn("CTX", text.splitlines()[0])
            self.assertIn("100.0k/400k 25%", text)


if __name__ == "__main__":
    unittest.main()
