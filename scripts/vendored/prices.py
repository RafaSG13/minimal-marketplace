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
