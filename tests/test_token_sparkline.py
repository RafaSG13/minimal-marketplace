"""token_sparkline: the token/cost panel and the cost status segment: settings, the incremental digest,
price tables and the real panel after a turn."""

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
    spec = importlib.util.spec_from_file_location(
        "marketplace_token_sparkline_under_test",
        ROOT / "widgets" / "token_sparkline.py",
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


class TokenSparklineTest(ItemTest, unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        super().setUp()
        self.module = load_module()
        self.settings = dict(self.module.DEFAULTS)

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

    def lines(self, digest, cost=None, **overrides):
        settings = {**self.settings, **overrides}
        problems, glyphs, styles = self.module.check_settings(settings)
        self.assertEqual(problems, [])
        return self.module.build_lines(digest, cost, settings, glyphs, styles)

    def test_default_panel_lines_and_hidden_before_the_first_reply(self):
        digest = self.module.Digest().update(
            [
                self.reply(100),
                self.reply(800, 20, read=400),
                {"role": "user", "content": "x"},
            ]
        )
        text = rows(self.lines(digest, 1.234))
        self.assertEqual(
            text, ["2 requests", "▂█", "in 900 · out 30 · cache 44%", "≈ $1.23"]
        )
        self.assertIsNone(self.lines(self.module.Digest()))

    def test_parts_glyphs_styles_and_formats_are_settings(self):
        digest = self.module.Digest().update(
            [self.reply(10), self.reply(5), self.reply(30)]
        )
        lines = self.lines(
            digest,
            2.0,
            show_totals=False,
            show_cost=False,
            spark_len=2,
            glyphs={"spark": "_-"},
            styles={"spark": "bold $secondary", "requests": "muted"},
        )
        self.assertEqual(
            rows(lines), ["3 requests", "_-"]
        )  # last two requests, scaled to the larger
        self.assertEqual((lines[0][0][1], lines[1][0][1]), ("muted", "bold $secondary"))
        text = rows(
            self.lines(
                digest,
                2.5,
                show_spark=False,
                show_cache=False,
                cost_format="{cost:.1f} EUR",
            )
        )
        self.assertEqual(text, ["3 requests", "in 45 · out 30", "2.5 EUR"])
        for bad in (
            {"cost_format": "{price}"},
            {"status_format": "{"},
            {"glyphs": {"spark": "x"}},
            {"glyphs": {"a": "b"}},
        ):
            with self.assertRaises(ValueError):
                fake_extension(self.module, **bad)

    def test_digest_reads_only_new_messages_and_keeps_the_totals(self):
        messages = [self.reply(10), {"role": "user", "content": "x"}]
        digest = self.module.Digest()
        digest.update(messages)
        messages[0]["usage"]["input_tokens"] = 5_000  # old messages are not read again
        messages.append(self.reply(30, read=10, write=5))
        digest.update(messages)
        self.assertEqual(
            (digest.requests, digest.input, digest.cache_read, digest.cache_write),
            (2, 40, 10, 5),
        )
        self.assertEqual(list(digest.recent), [10, 30])
        digest.update([self.reply(1)])  # a different history starts over
        self.assertEqual((digest.requests, digest.input), (1, 1))

    def test_cost_uses_the_longest_prefix_and_the_cache_rates(self):
        digest = self.module.Digest().update(
            [self.reply(1_000_000, 100_000, read=400_000, write=100_000)]
        )
        prices = {"claude": (1.0, 1.0, 1.0, 1.0), "claude-x": (10.0, 20.0, 1.0, 2.0)}
        self.assertAlmostEqual(
            digest.cost("claude-x-1", prices), 500_000 * 10 / 1e6 + 0.4 + 0.2 + 2.0
        )
        self.assertIsNone(digest.cost("other", prices))
        self.assertIsNone(digest.cost(None, prices))
        shipped = self.module.PRICES["claude-sonnet-5-5"]
        self.assertAlmostEqual(
            digest.cost("claude-sonnet-5-5-x", self.module.PRICES),
            (
                500_000 * shipped[0]
                + 400_000 * shipped[2]
                + 100_000 * shipped[3]
                + 100_000 * shipped[1]
            )
            / 1e6,
        )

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
        ctx = SimpleNamespace(
            model="a-1",
            messages=[self.reply(1_000_000, 0)],
            notify=lambda *a: notices.append(a),
        )
        calls = fake_extension(
            self.module, prices={"a": [4, 8], "bad": "x", "worse": [1]}
        )
        text = rows(calls.panels[0].render(ctx))
        self.assertEqual(text[-1], "≈ $4.00")  # the good entry works
        calls.status[0][1](ctx)
        calls.panels[0].render(ctx)
        self.assertEqual(len(notices), 1)  # said once
        self.assertEqual(notices[0][1], "warning")
        self.assertIn("prices['bad']", notices[0][0])
        self.assertIn("prices['worse']", notices[0][0])

    def test_a_user_price_overrides_the_shipped_one(self):
        ctx = SimpleNamespace(
            model="claude-sonnet-5-5",
            messages=[self.reply(1_000_000, 0)],
            notify=lambda *a: None,
        )
        calls = fake_extension(self.module, prices={"claude-sonnet-5-5": [100, 100]})
        self.assertEqual(rows(calls.panels[0].render(ctx))[-1], "≈ $100.00")

    def test_status_segment_side_order_format_and_switch(self):
        calls = fake_extension(
            self.module,
            cost_side="left",
            cost_order=-5,
            status_format="${cost:.3f}",
            styles={"status": "bold"},
        )
        ((name, render, side, order),) = calls.status
        self.assertEqual((name, side, order), ("cost", "left", -5))
        ctx = SimpleNamespace(
            model="claude-sonnet-5-5",
            messages=[self.reply(1_000_000, 0)],
            notify=lambda *a: None,
        )
        self.assertEqual(render(ctx), ("$2.000", "bold"))
        self.assertIsNone(
            render(
                SimpleNamespace(model="unpriced", messages=[], notify=lambda *a: None)
            )
        )
        self.assertEqual(fake_extension(self.module, cost_status=False).status, [])
        self.assertEqual(fake_extension(self.module, enabled=False).panels, [])

    def test_panel_registration_uses_title_area_order(self):
        panel = fake_extension(self.module, area="left", order=2, title="").panels[0]
        self.assertEqual(
            (panel.area, panel.order, panel.title, panel.collapsible),
            ("left", 2, None, True),
        )
        self.assertEqual(fake_extension(self.module).panels[0].title, "TOKENS")

    def test_schema_is_complete_and_validates_user_values(self):
        calls = fake_extension(self.module)
        self.assertEqual(set(calls.schema), set(self.module.DEFAULTS))
        self.assertTrue(all(entry["description"] for entry in calls.schema.values()))
        registry, errors = self.load(
            "widgets/token_sparkline.py", spark_len=1, cost_side="up"
        )
        self.assertTrue(
            any("spark_len" in e for e in errors)
            and any("cost_side" in e for e in errors),
            errors,
        )

    def test_render_cost_stays_cheap_as_the_session_grows(self):
        messages = [self.reply(10) for _ in range(5_000)]
        ctx = SimpleNamespace(
            model="claude-sonnet-5-5", messages=messages, notify=lambda *a: None
        )
        render = fake_extension(self.module).panels[0].render
        render(ctx)
        for _ in range(
            3
        ):  # a redraw with no new message reads nothing: poison the old ones to prove it
            for message in messages:
                message["usage"] = None
            self.assertEqual(rows(render(ctx))[0], "5000 requests")
        messages.append(self.reply(10))
        self.assertEqual(rows(render(ctx))[0], "5001 requests")

    async def test_ui_panel_and_cost_segment_follow_the_session(self):
        core = self.make_app(
            "widgets/token_sparkline.py",
            [text_reply("done", usage=Usage(1_000_000, 0))],
            settings={"cost_side": "left", "title": "SPEND"},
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
            panel = next(
                p for p in tui.query(PanelView) if p.spec.name == "token_sparkline"
            )
            text = str(panel.render())
            self.assertIn("SPEND", text.splitlines()[0])
            self.assertIn("1 requests", text)
            self.assertIn("≈ $2.00", text)


if __name__ == "__main__":
    unittest.main()
