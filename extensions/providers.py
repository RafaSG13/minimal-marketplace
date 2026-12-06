"""Providers: `ollama`, `lm_studio` and `openrouter`, three OpenAI-compatible servers next to `openai`.

Pick one with `--provider ollama`, `/provider lm_studio` or in setup. `ollama` (http://localhost:11434/v1) and
`lm_studio` (http://localhost:1234/v1) are local and need no key; `openrouter` (https://openrouter.ai/api/v1) reads
`OPENROUTER_API_KEY`. The base URL and the default model of each are settings (`/ext settings providers`), as is the
list of providers to register.

A local server that is not running does not fail with a bare "Connection error": the message says how to start it
(`ollama serve`, or LM Studio's server) and is not retried, since waiting does not start a server. A model Ollama has
not pulled says so, with `ollama pull <model>`. Timeouts and dropped connections keep their own error, which minimal
retries.

They use minimal's OpenAI provider, which needs the `openai` package: `uv tool install --force 'mnml-agent[openai]'`
(minimal says so when it is missing). Whether a model accepts tools or pictures is up to the server and the model.

Install it with `/ext`, or `minimal ext install providers` before the first start.
"""

__version__ = "1.0"
__api__ = "2.3"
__tags__ = ["provider"]

import dataclasses
import re

from minimal.api import ProviderSpec, openai_compatible

NAMES = ("ollama", "lm_studio", "openrouter")
"""The providers this item offers, in the order of the ``providers`` setting."""

ENDPOINTS = {
    "ollama": ("http://localhost:11434/v1", "llama3.1"),
    "lm_studio": ("http://localhost:1234/v1", "qwen2.5-7b-instruct"),
    "openrouter": ("https://openrouter.ai/api/v1", "openai/gpt-4o-mini"),
}
"""``(base URL, default model)`` of each provider."""

KEY_ENV = {"openrouter": "OPENROUTER_API_KEY"}
"""The environment variable of the providers that need a key; the others are local and need none."""

DESCRIPTIONS = {
    "ollama": "Ollama, local models (ollama serve; no key)",
    "lm_studio": "LM Studio, local models (start its server; no key)",
    "openrouter": "OpenRouter, many hosted models (OPENROUTER_API_KEY)",
}

START_HINTS = {
    "ollama": "start it with `ollama serve` (or open the Ollama app)",
    "lm_studio": "start LM Studio's server (Developer tab, Start Server, or `lms server start`) and load a model",
}
"""How to start each local server; a provider without an entry is remote."""

DEFAULTS = {"providers": list(NAMES)}
for _name, (_url, _model) in ENDPOINTS.items():
    DEFAULTS[f"{_name}_url"] = _url
    DEFAULTS[f"{_name}_model"] = _model

SCHEMA = {
    "providers": {"description": "Which providers to register, from ollama, lm_studio and openrouter (empty: none)."},
}
for _name in NAMES:
    SCHEMA[f"{_name}_url"] = {"description": f"API root of {_name} (an http:// or https:// URL ending like .../v1)."}
    SCHEMA[f"{_name}_model"] = {"description": f"Model {_name} uses when none is chosen."}

_URL = re.compile(r"^https?://[^\s/]+\S*$")


def check_settings(settings):
    """The problems of ``settings`` that the schema cannot express, each with its fix."""
    problems = []
    listed = settings["providers"]
    for entry in listed:
        if entry not in NAMES:
            problems.append(f"providers: unknown provider {str(entry)[:40]!r}; use {', '.join(NAMES)}")
    if len(set(map(str, listed))) != len(listed):
        problems.append("providers: a provider is listed twice")
    for name in NAMES:
        url, model = settings[f"{name}_url"].strip(), settings[f"{name}_model"].strip()
        if not _URL.match(url) or not url.isprintable():
            problems.append(f"{name}_url must be an http:// or https:// URL without spaces, e.g. {ENDPOINTS[name][0]}")
        if not model or not model.isprintable():
            problems.append(f"{name}_model must not be empty or contain control characters; remove it to use {ENDPOINTS[name][1]}")
    return problems


def clean(text):
    """``text`` as one printable line (control characters become spaces)."""
    return " ".join("".join(ch if ch.isprintable() else " " for ch in str(text)).split())


def _names(error):
    """Class names of ``error``'s type and of every exception in its ``__cause__``/``__context__`` chain."""
    names, seen = set(), set()
    while error is not None and id(error) not in seen:
        seen.add(id(error))
        names.update(cls.__name__ for cls in type(error).__mro__)
        error = error.__cause__ or error.__context__
    return names


def is_unreachable(error):
    """Whether ``error`` is a failure to connect (refused, no route, unknown host) rather than a timeout or an error
    the server answered with. The SDK is not imported: this goes by class names, as minimal's retry does."""
    names = _names(error)
    return "APITimeoutError" not in names and bool(
        names & {"APIConnectionError", "ConnectError", "ConnectionRefusedError"}
    )


class ServerNotRunning(RuntimeError):
    """A local server did not answer; the message says how to start it. Not a ``ConnectionError``: minimal retries those."""


class Guard:
    """Wraps an OpenAI provider so a local server's refusal to connect, or Ollama's unknown model, is explained."""

    def __init__(self, inner, name, url):
        self.inner, self.name, self.url = inner, name, url

    def __getattr__(self, attribute):
        return getattr(self.inner, attribute)

    def explain(self, error, model=None):
        """The error to raise instead of ``error``, or ``None`` to let it pass untouched."""
        hint = START_HINTS.get(self.name)
        if hint is None:
            return None
        if is_unreachable(error):
            return ServerNotRunning(f"{self.name} is not running at {clean(self.url)}: {hint}, then try again.")
        if self.name == "ollama" and model and getattr(error, "status_code", None) == 404:
            shown = clean(model)
            return ServerNotRunning(
                f"ollama does not know the model {shown!r}: run `ollama pull {shown}` (or pick an installed one "
                f"with /model), and check that {clean(self.url)} is an Ollama server."
            )
        return None

    def stream(self, **request):
        try:
            return self.inner.stream(**request)
        except Exception as error:
            better = self.explain(error, request.get("model"))
            if better is None:
                raise
            raise better from error

    def list_models(self):
        try:
            return self.inner.list_models()
        except Exception as error:
            better = self.explain(error)
            if better is None:
                raise
            raise better from error


def make_spec(name, url, model):
    """The :class:`ProviderSpec` of ``name``: ``openai_compatible`` with ``create`` wrapped in a :class:`Guard`."""
    spec = openai_compatible(name, url, model, key_env=KEY_ENV.get(name), description=DESCRIPTIONS[name])

    def create():
        try:
            return Guard(spec.create(), name, url)
        except ImportError:
            raise RuntimeError(spec.missing_sdk() or f"The {name} provider could not import its SDK.") from None

    return dataclasses.replace(spec, create=create)


def register(minimal):
    settings = minimal.declare_settings(DEFAULTS, SCHEMA)
    problems = check_settings(settings)
    if problems:
        raise ValueError(f"providers settings: {'; '.join(problems)}")
    for name in settings["providers"]:
        minimal.add_provider(make_spec(name, settings[f"{name}_url"].strip(), settings[f"{name}_model"].strip()))
