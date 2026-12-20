"""extensions/cost_budget: the warning, the stop at the limit, /budget, and the vendored price block's use."""

from __future__ import annotations

import unittest
from unittest import mock

from minimal.providers.base import Reply, Usage

from support import ItemTest

ITEM = "extensions/cost_budget.py"
PRICES = {"m": [1_000_000, 0]}  # one dollar per input token


def priced(text="ok", tokens=1):
    """A final reply that cost ``tokens`` input tokens."""
    return Reply(content=[{"type": "text", "text": text}], stop_reason="end_turn", usage=Usage(input_tokens=tokens))


class CostBudgetTest(ItemTest):
    def app(self, replies, **settings):
        app = self.make_app(ITEM, replies, settings={"budget": 2, "prices": PRICES, **settings})
        self.notices = []
        patcher = mock.patch.object(app.context, "notify", lambda text, kind="info": self.notices.append((kind, text)))
        patcher.start()
        self.addCleanup(patcher.stop)
        return app

    def command(self, app, args):
        return app.registry.commands["budget"].run(args, app.context)

    def test_it_warns_once_when_the_warning_level_is_crossed_and_stops_requests_at_the_limit(self):
        app = self.app([priced(), priced(), priced("again")])
        self.run_turn(app, "one")
        self.assertEqual(self.notices, [])  # $1 of $2 is below 0.8 of the budget
        self.run_turn(app, "two")
        self.assertEqual(self.notices, [("warning", "cost_budget: $2.00 of $2.00 spent")])
        sent = len(app.provider.requests)
        self.run_turn(app, "three")
        self.assertEqual(len(app.provider.requests), sent)  # stopped before the request was sent
        self.assertEqual(
            self.notices[-1],
            ("error", "cost_budget: budget $2.00 reached ($2.00); /budget <usd> raises it for this session"),
        )
        self.assertEqual(len(self.notices), 2)  # no second warning
        self.assertEqual(self.command(app, ""), "spent $2.00 of $2.00")
        self.assertEqual(self.command(app, "10"), "spent $2.00 of $10.00")
        self.run_turn(app, "four")
        self.assertEqual(len(app.provider.requests), sent + 1)  # it passes again
        self.assertEqual(self.command(app, ""), "spent $3.00 of $10.00")

    def test_off_removes_the_limit_and_a_bad_number_says_the_usage(self):
        app = self.app([priced(), priced(), priced()])
        self.assertEqual(self.command(app, "off"), "spent $0.00; no limit")
        for turn in ("a", "b", "c"):
            self.run_turn(app, turn)
        self.assertEqual(len(app.provider.requests), 3)
        self.assertEqual(self.command(app, ""), "spent $3.00; no limit")
        for bad in ("lots", "-1", "nan"):
            self.assertEqual(self.command(app, bad), "usage: /budget [<usd>|off]")

    def test_a_model_without_a_price_is_named_and_not_counted(self):
        app = self.app([priced()], prices={})
        self.run_turn(app, "one")
        self.assertEqual(
            self.command(app, ""),
            "spent $0.00 of $2.00; not priced: m (set extensions.settings.cost_budget.prices)",
        )

    def test_a_resumed_history_is_counted_at_the_current_models_price(self):
        app = self.app([priced("later")])
        app.messages.extend(
            [
                {"role": "user", "content": "q"},
                {"role": "assistant", "content": [{"type": "text", "text": "a"}], "usage": {"input_tokens": 1}},
            ]
        )
        app.registry.emit("session_switch", {"ctx": app.context})
        self.assertEqual(self.command(app, ""), "spent $1.00 of $2.00")

    def test_a_warning_level_of_zero_is_reported_and_the_default_is_used(self):
        registry, errors = self.load(ITEM, warn_at=0)
        self.assertEqual(errors, [])
        self.assertEqual(registry.problems, ["cost_budget: setting warn_at (0) must be above 0; using 0.8"])


if __name__ == "__main__":
    unittest.main()
