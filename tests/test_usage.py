"""usage: the gauge line, where the window comes from, the digest priced per model, settings validation, panel and
cost segment registration and the real panel after a turn."""

from __future__ import annotations

import importlib.util
import unittest
from types import SimpleNamespace

from textual.widgets import Static

from minimal.core.host import Host
from minimal.providers.base import Usage
from minimal.ui.tui.app import MinimalTui
from minimal.ui.tui.composer import Composer
from minimal.ui.tui.widgets import PanelView

from support import ROOT, ItemTest, text_reply


def load_module():
    spec = importlib.util.spec_from_file_location("marketplace_usage_under_test", ROOT / "widgets" / "usage.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def fake_extension(module, **overrides):
    """A stand-in for ``minimal``: ``declare_settings`` merges ``overrides`` over the defaults; calls are recorded."""
    calls = SimpleNamespace(status=[], panels=[], handlers={}, schema=None)

    def declare(defaults, schema=None):
        calls.schema = schema
        return {**defaults, **overrides}

    fake = SimpleNamespace(
        declare_settings=declare,
        on=lambda event, handler=None: calls.handlers.setdefault(event, []).append(handler),
        register_status=lambda name, render, side="right", order=0: calls.status.append((name, render, side, order)),
        register_panel=lambda name, render, area="sidebar", **kw: calls.panels.append(
            SimpleNamespace(name=name, render=render, area=area, **kw)
        ),
    )
    module.register(fake)
    return calls


def rows(lines):
    """Each line of styled pieces as its text."""
    return ["".join(p if isinstance(p, str) else p[0] for p in line) for line in lines]


def event(model, inp, out=10, read=0, write=0, ctx=None):
    return {
        "ctx": ctx,
        "model": model,
        "usage": Usage(inp, out, read, write),
        "source": "loop",
    }


class UsageTest(ItemTest, unittest.IsolatedAsyncioTestCase):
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
            notify=lambda *a: None,
        )

    def reply(self, inp, out=10, read=0, write=0):
        return {
            "role": "assistant",
            "content": [],
            "usage": {
                "input_tokens": inp,
                "output_tokens": out,
                "cache_read_tokens": read,
                "cache_write_tokens": write,
            },
        }

    def checked(self, **overrides):
        settings = {**self.settings, **overrides}
        problems, glyphs, styles = self.module.check_settings(settings)
        self.assertEqual(problems, [])
        return settings, glyphs, styles

    def line(self, tokens=100_000, window=200_000, usage=None, **overrides):
        settings, glyphs, styles = self.checked(**overrides)
        return self.module.gauge_line(tokens, window, usage, settings, glyphs, styles)

    def digest_rows(self, digest, **overrides):
        settings, glyphs, styles = self.checked(**overrides)
        return self.module.digest_lines(digest, settings, glyphs, styles)

    def digest(self, *requests, prices=None):
        digest = self.module.Digest(prices if prices is not None else self.module.PRICES)
        for model, inp, *rest in requests:
            digest.add(
                {
                    "input_tokens": inp,
                    "output_tokens": rest[0] if rest else 10,
                    "cache_read_tokens": rest[1] if len(rest) > 1 else 0,
                    "cache_write_tokens": rest[2] if len(rest) > 2 else 0,
                },
                model,
            )
        return digest

    # --- gauge ---

    def test_default_line_is_the_old_gauge(self):
        text = rows([self.line(usage={"input_tokens": 1000, "cache_read_tokens": 250})])[0]
        self.assertEqual(text, "ctx ▕" + "█" * 12 + "░" * 12 + "▏ 100.0k/200k 50% · cache 25%")

    def test_window_comes_from_limits_then_limit_then_the_model_then_the_fallback(self):
        window = self.module.window_of
        self.assertEqual(window(self.ctx(window=1_000_000), self.settings), 1_000_000)
        self.assertEqual(window(self.ctx(window=None), self.settings), 200_000)
        self.assertEqual(window(self.ctx(window=1_000_000), {**self.settings, "limit": 50_000}), 50_000)
        limits = {**self.settings, "limit": 50_000, "limits": {"claude": 111, "claude-x": 222, "gpt": 333}}
        self.assertEqual(window(self.ctx(model="claude-xl", window=999), limits), 222)  # the longest prefix wins
        self.assertEqual(window(self.ctx(model="other", window=999), limits), 50_000)
        self.assertEqual(
            window(self.ctx(model=None, window=None), {**self.settings, "fallback_limit": 7}),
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
        full = rows([self.line(tokens=300_000, width=4, show_numbers=False, label="ctx:")])[0]
        self.assertEqual(full, "ctx: ▕████▏ 100%")
        self.assertEqual(rows([self.line(tokens=1, window=1_000_000)])[0].split("▏ ")[1], "0.0k/1M 0%")
        styles = {"ok": "$accent", "warn": "bold", "crit": "underline", "empty": "dim", "label": "dim"}
        for tokens, ok in ((10_000, "$accent"), (120_000, "bold"), (190_000, "underline")):
            self.assertEqual(self.line(tokens=tokens, styles=styles)[2][1], ok)

    def test_partial_cells_use_the_eighths_glyphs(self):
        text = rows([self.line(tokens=500, window=24_000, glyphs={"eighths": "1234567"})])[0]  # 4 eighths: one cell
        self.assertIn("▕4" + "░" * 23 + "▏", text)
        text = rows([self.line(tokens=1_500, window=24_000, glyphs={"eighths": "1234567"})])[0]  # 12 eighths
        self.assertIn("▕█4" + "░" * 22 + "▏", text)

    # --- digest, sparkline, totals ---

    def test_default_digest_lines_and_none_before_the_first_request(self):
        digest = self.digest(("claude-sonnet-5-5", 100), ("claude-sonnet-5-5", 800, 20, 400))
        digest.cost = 1.234
        self.assertEqual(
            rows(self.digest_rows(digest)), ["2 requests", "▂█", "in 900 · out 30 · cache 44%", "≈ $1.23"]
        )
        self.assertEqual(self.digest_rows(self.digest()), [])

    def test_parts_glyphs_styles_and_formats_are_settings(self):
        digest = self.digest(("m", 10), ("m", 5), ("m", 30))
        lines = self.digest_rows(
            digest,
            show_totals=False,
            show_cost=False,
            spark_len=2,
            glyphs={"spark": "_-"},
            styles={"spark": "bold $secondary", "requests": "muted"},
        )
        self.assertEqual(rows(lines), ["3 requests", "_-"])  # last two requests, scaled to the larger
        self.assertEqual((lines[0][0][1], lines[1][0][1]), ("muted", "bold $secondary"))
        digest.cost = 2.5
        text = rows(self.digest_rows(digest, show_spark=False, show_cache=False, cost_format="{cost:.1f} EUR"))
        self.assertEqual(text, ["3 requests", "in 45 · out 30", "2.5 EUR"])
        for bad in (
            {"cost_format": "{price}"},
            {"status_format": "{"},
            {"glyphs": {"spark": "x"}},
            {"glyphs": {"a": "b"}},
            {"warn": 0.9, "crit": 0.5},
            {"glyphs": {"eighths": "abc"}},
            {"limits": {"x": 0}},
            {"styles": {"ok": "neon"}},
        ):
            with self.subTest(bad=bad):
                with self.assertRaisesRegex(ValueError, "usage settings:"):
                    fake_extension(self.module, **bad)

    def test_cost_uses_the_longest_prefix_and_the_cache_rates(self):
        prices = {"claude": (1.0, 1.0, 1.0, 1.0), "claude-x": (10.0, 20.0, 1.0, 2.0)}
        digest = self.digest(("claude-x-1", 1_000_000, 100_000, 400_000, 100_000), prices=prices)
        self.assertAlmostEqual(digest.cost, 500_000 * 10 / 1e6 + 0.4 + 0.2 + 2.0)
        self.assertIsNone(self.digest(("other", 1000), prices=prices).cost)
        self.assertIsNone(self.digest((None, 1000), prices=prices).cost)
        shipped = self.module.PRICES["claude-sonnet-5-5"]
        digest = self.digest(("claude-sonnet-5-5-x", 1_000_000, 100_000, 400_000, 100_000))
        self.assertAlmostEqual(
            digest.cost,
            (500_000 * shipped[0] + 400_000 * shipped[2] + 100_000 * shipped[3] + 100_000 * shipped[1]) / 1e6,
        )

    def test_a_mid_session_model_switch_prices_each_request_by_its_model(self):
        calls = fake_extension(self.module)
        after_response = calls.handlers["after_response"][0]
        render = calls.panels[0].render
        status = calls.status[0][1]
        ctx = self.ctx(model="claude-sonnet-5-5", tokens=None)
        after_response(event("claude-sonnet-5-5", 1_000_000, 0))  # 2.0 USD per million input
        self.assertEqual(status(ctx), ("≈$2.00", ""))
        ctx.model = "claude-opus-5"  # the user switched; the first request must keep its price
        after_response(event("claude-opus-5", 1_000_000, 0))  # 5.0 USD per million input
        self.assertEqual(status(ctx), ("≈$7.00", ""))
        self.assertEqual(rows(render(ctx))[-1], "≈ $7.00")
        after_response(event("unpriced-model", 1_000_000, 1_000_000))  # counted, not priced
        self.assertEqual(status(ctx), ("≈$7.00", ""))
        self.assertEqual(rows(render(ctx))[0], "3 requests")

    def test_after_response_without_usage_is_ignored_and_a_session_change_starts_over(self):
        calls = fake_extension(self.module)
        after_response = calls.handlers["after_response"][0]
        status = calls.status[0][1]
        after_response({"ctx": None, "model": "claude-sonnet-5-5", "usage": None})
        self.assertIsNone(status(self.ctx()))
        after_response(event("claude-sonnet-5-5", 1_000_000, 0))
        self.assertEqual(status(self.ctx()), ("≈$2.00", ""))
        history = self.ctx(model="claude-opus-5", messages=[self.reply(1_000_000, 0), {"role": "user", "content": "x"}])
        for handler in calls.handlers["session_switch"]:
            handler({"ctx": history})  # a resumed history is counted at the current model's price
        self.assertEqual(status(history), ("≈$5.00", ""))
        for handler in calls.handlers["session_start"]:
            handler({"ctx": self.ctx(messages=[])})
        self.assertIsNone(status(self.ctx()))

    def test_user_prices_are_parsed_and_malformed_ones_are_reported_not_raised(self):
        table, problems = self.module.parse_prices(
            {
                "a": [1, 2],
                "b": [1, 2, 3, 4],
                "c": [1],
                "d": "free",
                "e": [1, -2],
                "f": [True, 1],
                "": [1, 2],
                "g": [1, "x"],
            }
        )
        self.assertEqual(table, {"a": (1.0, 2.0, 1.0, 1.0), "b": (1.0, 2.0, 3.0, 4.0)})
        self.assertEqual(len(problems), 6)
        self.assertIn("prices['d']", problems[1])
        notices = []
        ctx = self.ctx(model="a-1", tokens=None)
        ctx.notify = lambda *a: notices.append(a)
        calls = fake_extension(self.module, prices={"a": [4, 8], "bad": "x", "worse": [1]})
        calls.handlers["after_response"][0](event("a-1", 1_000_000, 0))
        self.assertEqual(rows(calls.panels[0].render(ctx))[-1], "≈ $4.00")  # the good entry works
        calls.status[0][1](ctx)
        calls.panels[0].render(ctx)
        self.assertEqual(len(notices), 1)  # said once
        self.assertEqual(notices[0][1], "warning")
        self.assertIn("prices['bad']", notices[0][0])
        self.assertIn("prices['worse']", notices[0][0])

    def test_a_user_price_overrides_the_shipped_one_and_none_is_dated(self):
        calls = fake_extension(self.module, prices={"claude-sonnet-5-5": [100, 100]})
        calls.handlers["after_response"][0](event("claude-sonnet-5-5", 1_000_000, 0))
        self.assertEqual(rows(calls.panels[0].render(self.ctx(tokens=None)))[-1], "≈ $100.00")
        self.assertNotIn("gemini-3.8-flash", self.module.PRICES)  # its price doubles on a date: not shipped

    # --- registration ---

    def test_render_shows_the_gauge_then_the_digest_and_hides_when_empty(self):
        calls = fake_extension(self.module)
        render = calls.panels[0].render
        self.assertIsNone(render(self.ctx(tokens=None)))
        text = rows(render(self.ctx(tokens=50_000, window=1_000_000)))
        self.assertEqual(len(text), 1)
        self.assertTrue(text[0].endswith("50.0k/1M 5%"), text)
        calls.handlers["after_response"][0](event("m", 100))
        text = rows(render(self.ctx(tokens=50_000, window=1_000_000)))
        self.assertEqual((len(text), text[1]), (4, "1 requests"))
        self.assertIsNone(fake_extension(self.module, show_gauge=False).panels[0].render(self.ctx()))

    def test_status_segment_side_order_format_and_switch(self):
        calls = fake_extension(
            self.module, cost_side="left", cost_order=-5, status_format="${cost:.3f}", styles={"status": "bold"}
        )
        ((name, render, side, order),) = calls.status
        self.assertEqual((name, side, order), ("cost", "left", -5))
        calls.handlers["after_response"][0](event("claude-sonnet-5-5", 1_000_000, 0))
        self.assertEqual(render(self.ctx()), ("$2.000", "bold"))
        self.assertEqual(fake_extension(self.module, cost_status=False).status, [])
        self.assertEqual(fake_extension(self.module, enabled=False).panels, [])

    def test_panel_registration_uses_title_area_order(self):
        panel = fake_extension(self.module, area="left", order=2, title="").panels[0]
        self.assertEqual(
            (panel.name, panel.area, panel.order, panel.title, panel.collapsible), ("usage", "left", 2, None, True)
        )
        self.assertEqual(fake_extension(self.module).panels[0].title, "USAGE")

    def test_the_settings_of_both_retired_items_are_kept(self):
        for key in (
            "width", "label", "limit", "limits", "fallback_limit", "warn", "crit", "show_numbers", "show_percent",
            "show_cache", "spark_len", "show_spark", "show_totals", "show_cost", "cost_status", "cost_side",
            "cost_order", "cost_format", "status_format", "prices", "glyphs", "styles", "title", "area", "order",
        ):  # fmt: skip
            self.assertIn(key, self.module.DEFAULTS)

    def test_schema_is_complete_and_validates_user_values(self):
        calls = fake_extension(self.module)
        self.assertEqual(set(calls.schema), set(self.module.DEFAULTS))
        self.assertTrue(all(entry["description"] for entry in calls.schema.values()))
        registry, errors = self.load("widgets/usage.py", width=1, area="nowhere", warn=2.0, spark_len=1, cost_side="up")
        for key in ("width", "area", "warn", "spark_len", "cost_side"):
            self.assertTrue(any(f"widgets/usage.{key}" in e for e in errors), errors)
        self.assertEqual(registry.panels["usage"].area, "sidebar")

    def test_render_cost_stays_cheap_as_the_session_grows(self):
        calls = fake_extension(self.module)
        for _ in range(5_000):
            calls.handlers["after_response"][0](event("claude-sonnet-5-5", 10))
        self.assertEqual(len(calls.panels[0].render(self.ctx(tokens=None))[0]), 1)
        self.assertEqual(rows(calls.panels[0].render(self.ctx(tokens=None)))[0], "5000 requests")

    # --- real UI ---

    async def test_ui_panel_and_cost_segment_follow_the_session_and_a_model_switch(self):
        core = self.make_app(
            "widgets/usage.py",
            [text_reply("done", usage=Usage(1_000_000, 0)), text_reply("again", usage=Usage(1_000_000, 0))],
            settings={"cost_side": "left", "title": "SPEND", "limits": {"claude": 400_000}},
        )
        core.model = "claude-sonnet-5-5"
        tui = MinimalTui(Host(core))
        async with tui.run_test() as pilot:
            tui.query_one("#prompt", Composer).set_text("hi")
            await pilot.press("enter")
            for _ in range(100):
                await pilot.pause(0.05)
                left = str(tui.query_one("#status-left", Static).render())
                if not tui.busy and "≈$2.00" in left:
                    break
            self.assertIn("≈$2.00", left)
            panel = next(p for p in tui.query(PanelView) if p.spec.name == "usage")
            text = str(panel.render())
            self.assertIn("SPEND", text.splitlines()[0])
            self.assertIn("1 requests", text)
            self.assertIn("≈ $2.00", text)
            self.assertIn("/400k", text)  # the gauge is in the same panel
            core.model = "claude-opus-5"  # switch: the next request costs 5.0 per million input
            tui.query_one("#prompt", Composer).set_text("more")
            await pilot.press("enter")
            for _ in range(100):
                await pilot.pause(0.05)
                left = str(tui.query_one("#status-left", Static).render())
                if not tui.busy and "≈$7.00" in left:
                    break
            self.assertIn("≈$7.00", left)


if __name__ == "__main__":
    unittest.main()
