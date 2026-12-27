"""Cost budget: warns when the session's estimated spend nears a limit in USD and stops the requests once it is reached. Install it with `/ext`.

Each model response is priced from the `PRICES` table (the same one the `usage` widget draws; the `prices` setting
adds to it); a model without a price is not counted and `/budget` names it. At `warn_at` of the limit you get one
warning; at the limit every further model request of the session is stopped before it is sent, until you raise the
limit with `/budget <usd>`. `/budget` shows the spend, `/budget off` removes the limit; both last for the session.
"""

from __future__ import annotations

import math
import threading

from minimal.api import TurnInterrupted

__version__ = "1.0"
__api__ = "2.6"
__tags__ = ["context", "safety"]

# --- vendored prices ---
# Model-name prefix -> USD per million tokens (input, output, cache_read, cache_write): list prices that carry no
# change date. Anthropic cache writes use the 5-minute rate; OpenAI lists no cache-write rate, so those cost the
# input price. OpenAI prices are for prompts under 272K tokens.
# The longest prefix that matches the model name wins. The `prices` setting adds to or overrides these rows.
PRICES: dict[str, tuple[float, float, float, float]] = {
    "claude-opus-5-5": (4.0, 20.0, 0.20, 5.0),
    "claude-opus-5": (5.0, 25.0, 0.50, 6.25),
    "claude-opus-4-8": (5.0, 25.0, 0.50, 6.25),
    "claude-opus-4-7": (5.0, 25.0, 0.50, 6.25),
    "claude-opus-4-6": (5.0, 25.0, 0.50, 6.25),
    "claude-opus-4-5": (5.0, 25.0, 0.50, 6.25),
    "claude-sonnet-5-5": (2.0, 10.0, 0.10, 2.50),
    "claude-sonnet-5": (2.0, 10.0, 0.20, 2.50),
    "claude-sonnet-4-6": (3.0, 15.0, 0.30, 3.75),
    "claude-sonnet-4-5": (3.0, 15.0, 0.30, 3.75),
    "claude-haiku-4-5": (1.0, 5.0, 0.10, 1.25),
    "gpt-5.5": (5.0, 30.0, 0.50, 5.0),
    "gpt-5.5-pro": (30.0, 180.0, 30.0, 30.0),
    "gpt-5.4": (2.50, 15.0, 0.25, 2.50),
    "gpt-5.4-pro": (30.0, 180.0, 30.0, 30.0),
    "gpt-5.4-mini": (0.75, 4.50, 0.075, 0.75),
    "gpt-5.4-nano": (0.20, 1.25, 0.02, 0.20),
}


def parse_prices(raw: dict) -> tuple[dict[str, tuple[float, float, float, float]], list[str]]:
    """``(table, problems)``: the well-formed entries of the user's ``raw`` prices and a sentence per malformed one.

    An entry is two numbers (input, output; cache reads and writes then cost the input price) or four
    (input, output, cache read, cache write), none negative.
    """
    table: dict[str, tuple[float, float, float, float]] = {}
    problems = []
    for prefix, value in raw.items():
        numbers = isinstance(value, (list, tuple)) and all(
            isinstance(n, (int, float)) and not isinstance(n, bool) and n >= 0 for n in value
        )
        if not (isinstance(prefix, str) and prefix and numbers and len(value) in (2, 4)):
            problems.append(
                f"prices[{prefix!r}] = {value!r} is not [input, output] or [input, output, cache_read, cache_write]"
            )
        elif len(value) == 2:
            table[prefix] = (float(value[0]), float(value[1]), float(value[0]), float(value[0]))
        else:
            table[prefix] = (float(value[0]), float(value[1]), float(value[2]), float(value[3]))
    return table, problems


def price_row(table: dict, model: str | None) -> tuple[float, float, float, float] | None:
    """The row of the longest prefix of ``model`` in ``table``, or None if the model has no known price."""
    keys = [k for k in table if (model or "").startswith(k)]
    return table[max(keys, key=len)] if keys else None


def request_cost(usage: dict, row: tuple[float, float, float, float]) -> float:
    """USD of one request: ``usage`` (a dict of ``input_tokens``, ``output_tokens``, ``cache_read_tokens`` and
    ``cache_write_tokens``; ``input_tokens`` includes both cache counts) at ``row``'s prices per million tokens."""
    p_in, p_out, p_cr, p_cw = row
    inp = usage.get("input_tokens") or 0
    out = usage.get("output_tokens") or 0
    read = usage.get("cache_read_tokens") or 0
    write = usage.get("cache_write_tokens") or 0
    return ((inp - read - write) * p_in + read * p_cr + write * p_cw + out * p_out) / 1e6
# --- end vendored prices ---

USAGE = "usage: /budget [<usd>|off]"

DEFAULTS = {"budget": 5.0, "warn_at": 0.8, "prices": {}}

SCHEMA = {
    "budget": {"description": "Session limit in USD; 0 means no limit. /budget changes it for the session.", "min": 0},
    "warn_at": {"description": "Fraction of the budget at which one warning is shown.", "min": 0.0, "max": 1.0},
    "prices": {
        "description": "Prices per million tokens by model-name prefix, added to the built-in table: "
        "{\"my-model\": [input, output]} or [input, output, cache_read, cache_write]. Models without a price "
        "are not counted."
    },
}
"""Description and range of each setting (``/ext settings extensions/cost_budget``)."""


def usage_dict(usage) -> dict:
    """The token counts of a ``Usage`` as the dict :func:`request_cost` reads."""
    return {
        "input_tokens": usage.input_tokens,
        "output_tokens": usage.output_tokens,
        "cache_read_tokens": usage.cache_read_tokens,
        "cache_write_tokens": usage.cache_write_tokens,
    }


def register(minimal):
    settings = dict(minimal.declare_settings(DEFAULTS, SCHEMA))
    if settings["warn_at"] <= 0:  # the schema's range allows 0, which would warn at once
        minimal.report_problem(f"setting warn_at ({settings['warn_at']!r}) must be above 0; using {DEFAULTS['warn_at']}")
        settings["warn_at"] = DEFAULTS["warn_at"]
    user_prices, problems = parse_prices(settings["prices"])
    for problem in problems:
        minimal.report_problem(f"ignoring {problem}")
    prices = {**PRICES, **user_prices}
    lock = threading.Lock()
    state = {"spent": 0.0, "warned": False, "limit": None}  # limit: this session's override of the setting
    unpriced: set[str] = set()

    def limit() -> float:
        return float(settings["budget"] if state["limit"] is None else state["limit"])

    def begin(event) -> None:
        """A session started or replaced the current one: count its history afresh at the current model's price."""
        ctx = event["ctx"]
        row = price_row(prices, ctx.model)
        with lock:
            state.update(spent=0.0, warned=False, limit=None)
            unpriced.clear()
            for message in ctx.messages:
                if isinstance(message, dict) and message.get("role") == "assistant" and message.get("usage"):
                    if row is None:
                        unpriced.add(ctx.model or "?")
                    else:
                        state["spent"] += request_cost(message["usage"], row)

    def after_response(event) -> None:
        usage = event.get("usage")
        if usage is None:
            return
        model = event.get("model")
        row = price_row(prices, model)
        warn = None
        with lock:
            if row is None:
                unpriced.add(model or "?")
            else:
                state["spent"] += request_cost(usage_dict(usage), row)
            cap = limit()
            if cap > 0 and not state["warned"] and state["spent"] >= settings["warn_at"] * cap:
                state["warned"] = True
                warn = f"cost_budget: ${state['spent']:.2f} of ${cap:.2f} spent"
        if warn:
            event["ctx"].notify(warn, "warning")

    def before_request(event) -> None:
        with lock:
            cap, spent = limit(), state["spent"]
        if cap > 0 and spent >= cap:
            event["ctx"].notify(
                f"cost_budget: budget ${cap:.2f} reached (${spent:.2f}); /budget <usd> raises it for this session",
                "error",
            )
            raise TurnInterrupted()

    minimal.on("session_start", begin)
    minimal.on("session_switch", begin)
    minimal.on("after_response", after_response)
    minimal.on("before_request", before_request)

    def budget(args, ctx):
        """Show the session's spend against the budget, or change the limit: /budget [<usd>|off]"""
        word = args.strip()
        if word:
            if word == "off":
                value = 0.0
            else:
                try:
                    value = float(word)
                except ValueError:
                    return USAGE
                if not (math.isfinite(value) and value >= 0):
                    return USAGE
            with lock:
                state["limit"] = value
                state["warned"] = False
        with lock:
            cap, spent, missing = limit(), state["spent"], sorted(unpriced)
        text = f"spent ${spent:.2f} of ${cap:.2f}" if cap > 0 else f"spent ${spent:.2f}; no limit"
        if missing:
            text += f"; not priced: {', '.join(missing)} (set extensions.settings.cost_budget.prices)"
        return text

    minimal.register_command("budget", budget, description="show the session's spend against the budget; /budget <usd>|off changes the limit")
