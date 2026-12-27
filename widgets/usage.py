"""Usage: one panel with the context gauge and cache hit rate, the input-token sparkline and the session totals, and a cost status segment."""

from __future__ import annotations

from collections import deque

from minimal.api import styled_line

__version__ = "1.1"
__api__ = "2.4"
__tags__ = ["context", "diagnostics", "ui"]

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

GLYPHS = {
    "left": "▕",
    "right": "▏",
    "fill": "█",
    "empty": "░",
    "eighths": "▏▎▍▌▋▊▉",
    "spark": "▁▂▃▄▅▆▇█",
}
"""The gauge's pieces (its ends, the full and empty cells, the seven partial cells ``eighths``, thinnest first) and
the sparkline's levels ``spark``, lowest first (any 2 to 16 characters)."""

STYLES = {
    "label": "muted",
    "ok": "success",
    "warn": "warning",
    "crit": "error",
    "empty": "dim",
    "text": "",
    "cache": "dim",
    "requests": "dim",
    "spark": "accent",
    "totals": "muted",
    "cost": "",
    "status": "",
}
"""Style of each part; ``ok``, ``warn`` and ``crit`` colour the filled bar by how full it is; ``status`` is the cost
in the status line."""

MAX_SPARK = 60
"""Most requests kept for the sparkline (the ``spark_len`` setting's top)."""

DEFAULTS = {
    "enabled": True,
    "title": "USAGE",
    "area": "sidebar",
    "order": 0,
    "show_gauge": True,
    "width": 24,
    "label": "ctx",
    "limit": 0,
    "limits": {},
    "fallback_limit": 200_000,
    "warn": 0.5,
    "crit": 0.8,
    "show_numbers": True,
    "show_percent": True,
    "spark_len": 28,
    "show_spark": True,
    "show_totals": True,
    "show_cache": True,
    "show_cost": True,
    "cost_status": True,
    "cost_side": "right",
    "cost_order": 0,
    "cost_format": "≈ ${cost:.2f}",
    "status_format": "≈${cost:.2f}",
    "prices": {},
    "glyphs": {},
    "styles": {},
}

SCHEMA = {
    "enabled": {"description": "Show the panel and the cost segment; false registers nothing."},
    "title": {"description": "The heading above the panel; empty for none (collapsible by click when set)."},
    "area": {
        "description": "Where the panel sits (the user's /ui move overrides it).",
        "enum": ["top", "bottom", "sidebar", "left", "footer"],
    },
    "order": {"description": "Position among the area's panels and widgets, lower first."},
    "show_gauge": {"description": "Draw the context gauge."},
    "width": {"description": "Cells of the gauge's bar.", "min": 4, "max": 200},
    "label": {"description": "Text before the bar; empty for none."},
    "limit": {
        "description": "Context window in tokens for every model; 0 asks minimal for the current model's real window.",
        "min": 0,
    },
    "limits": {
        "description": "Window per model, by name prefix (the longest match wins; it beats limit), "
        "e.g. {\"claude-opus\": 1000000}.",
    },
    "fallback_limit": {"description": "Window to use when limit is 0 and minimal does not know the model's.", "min": 1},
    "warn": {"description": "Fill fraction from which the bar turns the warn style.", "min": 0.0, "max": 1.0},
    "crit": {"description": "Fill fraction from which the bar turns the crit style.", "min": 0.0, "max": 1.0},
    "show_numbers": {"description": "Show used/limit in thousands of tokens."},
    "show_percent": {"description": "Show the fill percentage."},
    "spark_len": {"description": "Requests drawn in the sparkline.", "min": 2, "max": MAX_SPARK},
    "show_spark": {"description": "Draw the sparkline of input tokens per request."},
    "show_totals": {"description": "Draw the session's input, output and cache totals."},
    "show_cache": {
        "description": "Show the prompt-cache hit rate: the last reply's beside the gauge and the session's in the totals."
    },
    "show_cost": {"description": "Draw the estimated cost under the totals when a request's model has a price."},
    "cost_status": {
        "description": "Also show the estimated cost as the 'cost' status segment (place it with /ui or cost_side); "
        "the statusline_kit item does not draw a cost of its own."
    },
    "cost_side": {"description": "Which side of the status line the cost goes.", "enum": ["left", "right"]},
    "cost_order": {"description": "Position among that side's status segments, lower first."},
    "cost_format": {
        "description": "The panel's cost line: a Python format string using {cost} (USD, or your price currency), "
        "e.g. \"{cost:.3f} EUR\"."
    },
    "status_format": {"description": "The status segment's text: a format string using {cost}."},
    "prices": {
        "description": "Prices per million tokens by model-name prefix, added to the built-in table (PRICES in the "
        "file): "
        "{\"my-model\": [input, output]} or [input, output, cache_read, cache_write]. Each request is priced by "
        "the model that answered it; requests of a model without a price are not in the cost. Malformed entries "
        "are reported and ignored."
    },
    "glyphs": {"description": "Override the gauge's pieces and the sparkline's levels: " + ", ".join(GLYPHS) + "."},
    "styles": {"description": "Override a part's style: " + ", ".join(STYLES) + ", e.g. {\"ok\": \"$accent\"}."},
}
"""Description, enum and range of each setting (``/ext settings widgets/usage``)."""


def merged(name: str, given: dict, defaults: dict, problems: list[str], style: bool = False) -> dict:
    """``defaults`` with the entries of ``given`` laid over them; each bad entry is added to ``problems``."""
    result = dict(defaults)
    for key, value in given.items():
        if key not in defaults:
            problems.append(f"'{name}' has no entry {key!r} (known: {', '.join(defaults)})")
        elif not isinstance(value, str):
            problems.append(f"'{name}.{key}' must be text, not {value!r}")
        elif style:
            try:
                styled_line((" ", value))
            except ValueError as error:
                problems.append(f"'{name}.{key}': {error}")
            else:
                result[key] = value
        else:
            result[key] = value
    return result


def check_settings(settings) -> tuple[list[str], dict, dict]:
    """``(problems, glyphs, styles)``: one sentence per problem with the fix, and the dicts over the defaults.

    Malformed ``prices`` are not among the problems: they are skipped and reported at the first draw.
    """
    problems: list[str] = []
    glyphs = merged("glyphs", settings["glyphs"], GLYPHS, problems)
    styles = merged("styles", settings["styles"], STYLES, problems, style=True)
    if len(glyphs["eighths"]) != 7:
        problems.append("'glyphs.eighths' needs 7 characters, the partial cells from thinnest to widest")
    if not 2 <= len(glyphs["spark"]) <= 16:
        problems.append("'glyphs.spark' needs 2 to 16 characters, the levels from lowest to highest")
    if settings["warn"] > settings["crit"]:
        problems.append("'warn' must not exceed 'crit'")
    for model, window in settings["limits"].items():
        if not isinstance(window, int) or isinstance(window, bool) or window < 1:
            problems.append(f"'limits.{model}' must be a token count above 0, not {window!r}")
    for name in ("cost_format", "status_format"):
        try:
            settings[name].format(cost=1.0)
        except (KeyError, IndexError, ValueError, AttributeError):
            problems.append(f"'{name}' must be a format string using only {{cost}}, e.g. \"≈ ${{cost:.2f}}\"")
    return problems, glyphs, styles


def window_of(ctx, settings) -> int:
    """The window to draw against: ``limits`` by model prefix, else ``limit``, else the model's, else the fallback."""
    model = ctx.model or ""
    prefixes = [prefix for prefix in settings["limits"] if model.startswith(prefix)]
    if prefixes:
        return settings["limits"][max(prefixes, key=len)]
    return settings["limit"] or ctx.context_window or settings["fallback_limit"]


def format_limit(window: int) -> str:
    """``200k`` or ``1M`` for a window."""
    return f"{window // 1000}k" if window < 1_000_000 else f"{window / 1e6:g}M"


def format_tokens(count: int) -> str:
    """A token count in at most five columns: ``950``, ``12.3k``, ``310k``, ``1.2M``."""
    if count < 1000:
        return str(count)
    if count < 100_000:
        return f"{count / 1000:.1f}k"
    if count < 1_000_000:
        return f"{count // 1000}k"
    return f"{count / 1e6:.1f}M"


def bar(fraction: float, width: int, color: str, glyphs: dict, styles: dict) -> list:
    """A ``width``-cell gauge filled to ``fraction`` in ``color``, padded with the empty glyph, as pieces."""
    eighths = round(max(0.0, min(fraction, 1.0)) * width * 8)
    full, part = divmod(eighths, 8)
    filled = glyphs["fill"] * full + (glyphs["eighths"][part - 1] if part else "")
    return [(filled, color), (glyphs["empty"] * (width - full - (1 if part else 0)), styles["empty"])]


def last_usage(messages: list) -> dict | None:
    """The ``usage`` of the latest message that has one."""
    for message in reversed(messages):
        if isinstance(message, dict) and message.get("usage"):
            return message["usage"]
    return None


def gauge_line(tokens: int, window: int, usage: dict | None, settings, glyphs: dict, styles: dict) -> list:
    """The gauge's pieces for ``tokens`` of ``window`` used and the last reply's ``usage``."""
    fraction = min(tokens / window, 1)
    style = styles["ok"]
    if fraction >= settings["crit"]:
        style = styles["crit"]
    elif fraction >= settings["warn"]:
        style = styles["warn"]
    parts: list = []
    if settings["label"]:
        parts.append((settings["label"] + " ", styles["label"]))
    parts += [glyphs["left"], *bar(fraction, settings["width"], style, glyphs, styles), glyphs["right"]]
    text = []
    if settings["show_numbers"]:
        text.append(f"{tokens / 1000:.1f}k/{format_limit(window)}")
    if settings["show_percent"]:
        text.append(f"{fraction:.0%}")
    if text:
        parts.append((" " + " ".join(text), styles["text"]))
    if settings["show_cache"] and usage:
        inp, read = usage.get("input_tokens") or 0, usage.get("cache_read_tokens") or 0
        if inp > 0 and read > 0:
            parts.append((f" · cache {read / inp:.0%}", styles["cache"]))
    return parts


class Digest:
    """What the session's requests spent: tokens, the recent input sizes and the cost, each request priced by the
    model that answered it.

    ``add`` takes one request (from ``after_response``, whose ``model`` is what answered, also after a switch in
    mid-session); ``seed`` takes a history that was already there (a resumed session) at ``model``'s price.
    """

    def __init__(self, prices: dict) -> None:
        self.prices = prices
        self.reset()

    def reset(self) -> None:
        self.requests = 0
        self.input = self.output = self.cache_read = self.cache_write = 0
        self.cost: float | None = None
        self.recent: deque[int] = deque(maxlen=MAX_SPARK)

    def price_of(self, model: str | None) -> tuple[float, float, float, float] | None:
        """The row of the longest prefix of ``model``, or None if the model has no known price."""
        return price_row(self.prices, model)

    def add(self, usage: dict, model: str | None) -> None:
        """Count one request's ``usage`` (a dict of token counts) and price it at ``model``'s rates."""
        self.requests += 1
        inp = usage.get("input_tokens") or 0
        out = usage.get("output_tokens") or 0
        read = usage.get("cache_read_tokens") or 0
        write = usage.get("cache_write_tokens") or 0
        self.input += inp
        self.output += out
        self.cache_read += read
        self.cache_write += write
        self.recent.append(inp)
        price = self.price_of(model)
        if price is not None:
            self.cost = (self.cost or 0.0) + request_cost(usage, price)

    def seed(self, messages: list, model: str | None) -> None:
        """Count the usage of the assistant messages of an existing history, all at ``model``'s price."""
        for message in messages:
            if isinstance(message, dict) and message.get("role") == "assistant" and message.get("usage"):
                self.add(message["usage"], model)


def spark_line(values: list[int], levels: str) -> str:
    """One ``levels`` character per value, scaled to the largest."""
    top = max(values) or 1
    return "".join(levels[min(len(levels) - 1, v * len(levels) // top)] for v in values)


def digest_lines(digest: Digest, settings, glyphs: dict, styles: dict) -> list:
    """The lines under the gauge: requests, sparkline, totals and cost; none before the first request."""
    if not digest.requests:
        return []
    lines: list = [[(f"{digest.requests} requests", styles["requests"])]]
    if settings["show_spark"]:
        lines.append([(spark_line(list(digest.recent)[-settings["spark_len"] :], glyphs["spark"]), styles["spark"])])
    if settings["show_totals"]:
        text = f"in {format_tokens(digest.input)} · out {format_tokens(digest.output)}"
        if settings["show_cache"]:
            text += f" · cache {digest.cache_read / digest.input if digest.input else 0:.0%}"
        lines.append([(text, styles["totals"])])
    if settings["show_cost"] and digest.cost is not None:
        lines.append([(settings["cost_format"].format(cost=digest.cost), styles["cost"])])
    return lines


def register(minimal):
    settings = minimal.declare_settings(DEFAULTS, SCHEMA)
    if not settings["enabled"]:
        return
    problems, glyphs, styles = check_settings(settings)
    if problems:
        raise ValueError(f"usage settings: {'; '.join(problems)}")
    user_prices, price_problems = parse_prices(settings["prices"])
    digest = Digest({**PRICES, **user_prices})
    reported = []

    def report(ctx) -> None:
        """Tell the user once about malformed ``prices`` (the first draw has a ``ctx``; ``register`` has none)."""
        if price_problems and not reported:
            reported.append(True)
            ctx.notify("usage: ignoring " + "; ".join(price_problems), "warning")

    def begin(event) -> None:
        """A session started or replaced the current one: count its history afresh."""
        ctx = event["ctx"]
        digest.reset()
        digest.seed(ctx.messages, ctx.model)

    def after_response(event) -> None:
        usage = event.get("usage")
        if usage is not None:
            digest.add(
                {
                    "input_tokens": usage.input_tokens,
                    "output_tokens": usage.output_tokens,
                    "cache_read_tokens": usage.cache_read_tokens,
                    "cache_write_tokens": usage.cache_write_tokens,
                },
                event.get("model"),
            )

    minimal.on("session_start", begin)
    minimal.on("session_switch", begin)
    minimal.on("after_response", after_response)

    def render(ctx):
        report(ctx)
        lines: list = []
        tokens = ctx.context_tokens
        if settings["show_gauge"] and tokens is not None:
            usage = last_usage(ctx.messages)
            lines.append(gauge_line(tokens, window_of(ctx, settings), usage, settings, glyphs, styles))
        lines += digest_lines(digest, settings, glyphs, styles)
        return lines or None

    minimal.register_panel(
        "usage",
        render,
        area=settings["area"],
        order=settings["order"],
        title=settings["title"] or None,
        collapsible=True,
    )
    if settings["cost_status"]:

        def status(ctx):
            report(ctx)
            cost = digest.cost
            return None if cost is None else (settings["status_format"].format(cost=cost), styles["status"])

        minimal.register_status("cost", status, side=settings["cost_side"], order=settings["cost_order"])
