"""providers: the three specs, their settings, the install hint and the errors of a local server that is not running.

No network and no `openai` package needed: the SDK is a fake module put in ``sys.modules`` that records how the client
was built, and fails the way the real one does (class names ``APIConnectionError`` and so on).
"""

import importlib.util
import sys
import types
import unittest
from unittest import mock

from minimal.extensions import loader

from support import ROOT, ItemTest

ITEM = "extensions/providers.py"


class APIConnectionError(Exception):
    pass


class APITimeoutError(APIConnectionError):
    pass


class NotFoundError(Exception):
    status_code = 404


class FakeClient:
    """Stands for ``openai.OpenAI``: records its arguments; ``chat.completions.create`` raises ``failure``."""

    built = []
    failure = None
    ids = ["b", "a"]

    def __init__(self, **kwargs):
        self.kwargs = kwargs
        FakeClient.built.append(kwargs)
        self.chat = types.SimpleNamespace(completions=types.SimpleNamespace(create=self.create))
        self.models = types.SimpleNamespace(list=self.list)

    def create(self, **kwargs):
        raise FakeClient.failure

    def list(self):
        if FakeClient.failure:
            raise FakeClient.failure
        return [types.SimpleNamespace(id=i) for i in FakeClient.ids]


def refused():
    """What the SDK raises for a closed port: a connection error caused by a refused connection."""
    error = APIConnectionError("Connection error.")
    error.__cause__ = ConnectionRefusedError(61, "Connection refused")
    return error


def request(model="m"):
    return dict(model=model, system="", messages=[{"role": "user", "content": "hi"}], tools=[], on_text=None)


class ProvidersTest(ItemTest):
    def setUp(self):
        super().setUp()
        FakeClient.built, FakeClient.failure = [], None
        sdk = types.ModuleType("openai")
        sdk.OpenAI = FakeClient
        patcher = mock.patch.dict(sys.modules, {"openai": sdk})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.ext = None

    def specs(self, **settings):
        registry, errors = self.load(ITEM, **settings)
        self.assertEqual(errors, [])
        self.ext = sys.modules[loader.module_name(ROOT / ITEM)]
        return registry.providers

    def test_the_three_providers_have_their_servers_models_and_keys(self):
        specs = self.specs()
        self.assertEqual(sorted(specs), ["lm_studio", "ollama", "openrouter"])
        self.assertEqual(specs["ollama"].env_keys, ())
        self.assertEqual(specs["lm_studio"].env_keys, ())
        self.assertEqual(specs["openrouter"].env_keys, ("OPENROUTER_API_KEY",))
        self.assertTrue(all(s.sdk == "openai" and "mnml-agent[openai]" in s.install for s in specs.values()))
        for name, url in (("ollama", "http://localhost:11434/v1"), ("lm_studio", "http://localhost:1234/v1")):
            specs[name].create()
            self.assertEqual(FakeClient.built[-1]["base_url"], url)
            self.assertTrue(FakeClient.built[-1]["api_key"])  # the SDK refuses an empty key; a local server ignores it
            self.assertIsNone(specs[name].missing_credentials())
        with mock.patch.dict("os.environ", {"OPENROUTER_API_KEY": "sk-or-1"}):
            self.assertIsNone(specs["openrouter"].missing_credentials())
            self.assertEqual(specs["openrouter"].create().name, "openrouter")
        self.assertEqual(FakeClient.built[-1], {"base_url": "https://openrouter.ai/api/v1", "api_key": "sk-or-1"})

    def test_openrouter_without_a_key_says_which_variable(self):
        with mock.patch.dict("os.environ", {}, clear=False) as env:
            env.pop("OPENROUTER_API_KEY", None)
            self.assertIn("OPENROUTER_API_KEY", self.specs()["openrouter"].missing_credentials())

    def test_url_and_model_settings_reach_the_client_and_the_spec(self):
        specs = self.specs(ollama_url="http://gpu-box:11434/v1", ollama_model="qwen3:8b", lm_studio_model="phi-4")
        self.assertEqual(specs["ollama"].default_model, "qwen3:8b")
        self.assertEqual(specs["lm_studio"].default_model, "phi-4")
        specs["ollama"].create()
        self.assertEqual(FakeClient.built[-1]["base_url"], "http://gpu-box:11434/v1")

    def test_the_providers_setting_picks_which_are_registered(self):
        self.assertEqual(list(self.specs(providers=["ollama"])), ["ollama"])
        self.assertEqual(list(self.specs(providers=["openrouter", "lm_studio"])), ["openrouter", "lm_studio"])
        self.assertEqual(self.specs(providers=[]), {})

    def test_bad_settings_are_a_load_error_that_says_the_fix(self):
        for settings, text in (
            ({"ollama_url": "localhost:11434"}, "ollama_url must be an http:// or https:// URL"),
            ({"ollama_url": "http://a b/v1"}, "ollama_url"),
            ({"lm_studio_model": "  "}, "lm_studio_model must not be empty"),
            ({"providers": ["ollama", "ollama"]}, "listed twice"),
            ({"providers": ["mistral"]}, "unknown provider 'mistral'"),
        ):
            with self.subTest(settings=settings):
                _, errors = self.load(ITEM, **settings)
                self.assertEqual(len(errors), 1, errors)
                self.assertIn(text, str(errors[0]))

    def test_register_creates_nothing_and_touches_no_sdk(self):
        with mock.patch.dict(sys.modules, {"openai": None}):  # importing it would fail
            registry, errors = self.load(ITEM)
        self.assertEqual(errors, [])
        self.assertEqual(FakeClient.built, [])
        self.assertIn("ollama", registry.providers)

    def test_a_missing_openai_package_says_how_to_install_it(self):
        specs = self.specs()
        with mock.patch.object(importlib.util, "find_spec", return_value=None):
            message = specs["ollama"].missing_sdk()
        self.assertIn("mnml-agent[openai]", message)
        self.assertIn("openai", message)
        with mock.patch.dict(sys.modules, {"openai": None}):  # create reached without the check: same advice
            with self.assertRaisesRegex(RuntimeError, r"mnml-agent\[openai\]"):
                specs["lm_studio"].create()

    def test_ollama_not_running_says_how_to_start_it_and_is_not_retried(self):
        provider = self.specs()["ollama"].create()
        FakeClient.failure = refused()
        with self.assertRaises(self.ext.ServerNotRunning) as caught:
            provider.stream(**request())
        text = str(caught.exception)
        self.assertIn("ollama is not running at http://localhost:11434/v1", text)
        self.assertIn("ollama serve", text)
        self.assertIs(caught.exception.__cause__, FakeClient.failure)
        from minimal.core.agent import _transient

        self.assertFalse(_transient(caught.exception))  # waiting does not start a server

    def test_lm_studio_not_running_says_how_to_start_it(self):
        provider = self.specs(lm_studio_url="http://localhost:9999/v1")["lm_studio"].create()
        FakeClient.failure = refused()
        with self.assertRaisesRegex(self.ext.ServerNotRunning, r"lm_studio is not running at http://localhost:9999/v1.*Start Server"):
            provider.stream(**request())

    def test_listing_models_of_a_server_that_is_down_explains_it_too(self):
        provider = self.specs()["ollama"].create()
        self.assertEqual(provider.list_models(), ["a", "b"])
        FakeClient.failure = refused()
        with self.assertRaisesRegex(self.ext.ServerNotRunning, "ollama serve"):
            provider.list_models()

    def test_a_timeout_or_a_server_error_passes_untouched_so_minimal_retries_it(self):
        provider = self.specs()["ollama"].create()
        for failure in (APITimeoutError("Request timed out."), ValueError("boom")):
            with self.subTest(failure=failure):
                FakeClient.failure = failure
                with self.assertRaises(type(failure)) as caught:
                    provider.stream(**request())
                self.assertIs(caught.exception, failure)

    def test_openrouter_connection_errors_are_left_to_minimals_retry(self):
        with mock.patch.dict("os.environ", {"OPENROUTER_API_KEY": "k"}):
            provider = self.specs()["openrouter"].create()
        FakeClient.failure = refused()
        with self.assertRaises(APIConnectionError) as caught:  # not "start your server": it is not local
            provider.stream(**request())
        self.assertIs(caught.exception, FakeClient.failure)

    def test_an_unknown_ollama_model_says_to_pull_it(self):
        provider = self.specs()["ollama"].create()
        FakeClient.failure = NotFoundError("model 'x' not found")
        with self.assertRaisesRegex(self.ext.ServerNotRunning, r"`ollama pull llama3`"):
            provider.stream(**request("llama3"))

    def test_control_characters_of_a_model_or_url_never_reach_the_terminal(self):
        provider = self.specs()["ollama"].create()
        FakeClient.failure = NotFoundError("x")
        with self.assertRaises(self.ext.ServerNotRunning) as caught:
            provider.stream(**request("m\x1b[31m\nred"))
        self.assertNotIn("\x1b", str(caught.exception))
        self.assertNotIn("\n", str(caught.exception))

    def test_the_wrapper_keeps_the_providers_name_for_session_data(self):
        self.assertEqual(self.specs()["lm_studio"].create().name, "lm_studio")


if __name__ == "__main__":
    unittest.main()
