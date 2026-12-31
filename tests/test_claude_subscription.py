"""claude_subscription: the login file, the token endpoint's failure modes and the provider, against fakes.

Nothing here talks to claude.ai or api.anthropic.com or needs a real Claude login: the token endpoint is a patched
``urlopen`` and the browser is a function that calls the local callback. How the real endpoint answers is NOT verified.
"""

import base64
import contextlib
import hashlib
import io
import json
import os
import stat
import sys
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request
from contextlib import nullcontext
from types import SimpleNamespace
from unittest import mock

from minimal.extensions import loader

from support import ROOT, ItemTest

ITEM = "extensions/claude_subscription.py"
SECRET_ACCESS = "sk-ant-oat-ACCESS-SECRET"
SECRET_REFRESH = "sk-ant-ort-REFRESH-SECRET"


class Reply:
    """What ``urlopen`` returns as a context manager."""

    def __init__(self, body):
        self.body = body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def read(self):
        return self.body if isinstance(self.body, bytes) else json.dumps(self.body).encode()


def http_error(code, body=b'{"error": "invalid_grant"}'):
    return urllib.error.HTTPError("https://api.anthropic.com/v1/oauth/token", code, "x", {}, io.BytesIO(body))


class ClaudeTest(ItemTest):
    def setUp(self):
        super().setUp()
        self.app = self.make_app(ITEM, [])
        self.ext = sys.modules[loader.module_name(ROOT / ITEM)]
        self.spec = self.app.registry.providers["claude"]
        self.data = self.tmp / "home" / "data" / "global" / "claude_subscription"

    def stored(self, access=SECRET_ACCESS, refresh=SECRET_REFRESH, expires_in=-10):
        self.ext.save(self.ext.Credentials(access, refresh, int(time.time()) + expires_in, "u@x"))

    def test_register_does_no_network_and_writes_nothing(self):
        self.assertFalse(self.data.exists())  # setUp loaded the item: no data folder, no login file
        with (
            mock.patch("urllib.request.urlopen", side_effect=AssertionError("network at register")) as urlopen,
            mock.patch("webbrowser.open", side_effect=AssertionError("browser at register")),
            mock.patch("socket.socket.connect", side_effect=AssertionError("socket at register")),
        ):
            self.make_app(ITEM, [], session_id="again")
        urlopen.assert_not_called()
        self.assertFalse(self.data.exists())
        self.assertFalse(list(self.tmp.rglob("claude-auth*")))

    def test_the_login_file_is_private_whatever_was_there_and_leaves_no_temporary_file(self):
        self.stored()
        path = self.ext.auth_file()
        path.chmod(0o644)  # a loosened file is replaced by a private one on the next save
        self.stored(access="new-access")
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        self.assertEqual(json.loads(path.read_text())["access"], "new-access")
        self.assertEqual([p.name for p in path.parent.iterdir()], ["claude-auth.json"])

    def test_a_failed_write_keeps_the_old_login_and_removes_the_temporary_file(self):
        self.stored()
        before = self.ext.auth_file().read_text()
        with mock.patch("os.replace", side_effect=OSError("disk full")), self.assertRaises(OSError):
            self.stored(access="other")
        self.assertEqual(self.ext.auth_file().read_text(), before)
        self.assertEqual([p.name for p in self.ext.auth_file().parent.iterdir()], ["claude-auth.json"])

    def test_login_never_prints_the_tokens_and_a_late_browser_times_out_with_the_fix(self):
        ext = self.ext

        def open_browser(url):
            query = dict(urllib.parse.parse_qsl(urllib.parse.urlparse(url).query))
            with urllib.request.urlopen(f"{query['redirect_uri']}?code=abc&state={query['state']}", timeout=5):
                pass
            return True

        tokens = {"access_token": SECRET_ACCESS, "refresh_token": SECRET_REFRESH, "expires_in": 3600}
        out = io.StringIO()
        with (
            mock.patch.object(ext, "_token_request", return_value=tokens),
            contextlib.redirect_stdout(out),
            contextlib.redirect_stderr(out),
        ):
            ext.login(open_browser=open_browser, timeout=5)
        self.assertIn("Logged in to Claude.", out.getvalue())
        self.assertNotIn(SECRET_ACCESS, out.getvalue())
        self.assertNotIn(SECRET_REFRESH, out.getvalue())

        with contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaisesRegex(
                TimeoutError, "Claude login timed out after 0.2s; run `minimal --login claude` again and finish in the browser"
            ):
                ext.login(open_browser=lambda url: None, timeout=0.2)

    def test_login_reports_what_the_browser_returned_as_an_error(self):
        def open_browser(url):
            query = dict(urllib.parse.parse_qsl(urllib.parse.urlparse(url).query))
            params = urllib.parse.urlencode({"error": "access_denied", "error_description": "user said no", "state": query["state"]})
            with self.assertRaises(urllib.error.HTTPError) as caught:
                urllib.request.urlopen(f"{query['redirect_uri']}?{params}", timeout=5)
            caught.exception.close()

        with contextlib.redirect_stdout(io.StringIO()), self.assertRaisesRegex(RuntimeError, "Claude login failed: user said no"):
            self.ext.login(open_browser=open_browser, timeout=5)

    def test_a_rejected_refresh_token_says_the_login_expired_and_how_to_log_in_again(self):
        self.stored()
        with mock.patch("urllib.request.urlopen", side_effect=http_error(400)):
            with self.assertRaises(RuntimeError) as caught:
                self.ext.TokenProvider()()
        message = str(caught.exception)
        self.assertIn("Claude login expired or was revoked", message)
        self.assertIn("HTTP 400", message)
        self.assertIn("Run `minimal --login claude` (or /login).", message)
        self.assertNotIn(SECRET_REFRESH, message)
        self.assertEqual(self.ext.load().refresh, SECRET_REFRESH)  # the stored login stays for the next attempt

    def test_an_unreachable_service_is_not_reported_as_an_expired_login(self):
        self.stored()
        for failure, needle in (
            (urllib.error.URLError("Temporary failure in name resolution"), "cannot reach https://api.anthropic.com/v1/oauth/token"),
            (TimeoutError("timed out"), "cannot reach"),
            (http_error(503, b"upstream down"), "HTTP 503: upstream down; retry in a few minutes"),
        ):
            with self.subTest(failure=repr(failure)), mock.patch("urllib.request.urlopen", side_effect=failure):
                with self.assertRaises(RuntimeError) as caught:
                    self.ext.TokenProvider()()
                self.assertIn(needle, str(caught.exception))
                self.assertNotIn("expired or was revoked", str(caught.exception))
                self.assertNotIn("Run `minimal --login claude`", str(caught.exception))
        self.assertEqual(self.ext.load().refresh, SECRET_REFRESH)

    def test_a_reply_that_is_not_json_or_has_no_token_is_an_error_naming_the_next_step(self):
        self.stored()
        with mock.patch("urllib.request.urlopen", return_value=Reply(b"<html>maintenance</html>")):
            with self.assertRaisesRegex(RuntimeError, "the reply was not JSON; retry in a few minutes"):
                self.ext.TokenProvider()()
        with mock.patch("urllib.request.urlopen", return_value=Reply({"expires_in": 3600})):
            with self.assertRaisesRegex(RuntimeError, "Claude token reply has no access_token; run `minimal --login claude` again."):
                self.ext.TokenProvider()()

    def test_a_good_refresh_is_stored_with_the_old_refresh_token_when_none_is_returned(self):
        self.stored()
        with mock.patch("urllib.request.urlopen", return_value=Reply({"access_token": "fresh", "expires_in": 3600})) as urlopen:
            token = self.ext.TokenProvider()()
        self.assertEqual(token.token, "fresh")
        request = urlopen.call_args.args[0]
        self.assertEqual(request.get_header("Anthropic-beta"), self.ext.OAUTH_BETA)
        self.assertEqual(json.loads(request.data)["refresh_token"], SECRET_REFRESH)
        creds = self.ext.load()
        self.assertEqual((creds.access, creds.refresh, creds.email), ("fresh", SECRET_REFRESH, "u@x"))

    def test_not_logged_in_and_unreadable_login_errors_say_how_to_fix_them(self):
        with self.assertRaises(RuntimeError) as caught:
            self.ext.TokenProvider()()
        self.assertEqual(
            str(caught.exception), "Not logged in to Claude: run `minimal --login claude` (or /login claude in the terminal UI)."
        )
        with self.assertRaisesRegex(ValueError, "Not logged in to Claude"):
            self.spec.create()
        path = self.ext.auth_file()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("{not json")
        with self.assertRaisesRegex(ValueError, f"{path} is unreadable; run `minimal --login claude` again."):
            self.ext.load()
        self.assertIsNone(self.spec.account())  # an unreadable file counts as logged out: a new login replaces it

    def test_the_default_model_is_a_setting(self):
        self.assertEqual(self.spec.default_model, "claude-sonnet-5-5")
        app = self.make_app(ITEM, [], settings={"default_model": "claude-opus-9"}, session_id="s2")
        self.assertEqual(app.registry.providers["claude"].default_model, "claude-opus-9")

    def test_it_registers_a_provider_with_a_login_and_no_key(self):
        self.assertEqual((self.spec.env_keys, self.spec.missing_credentials()), ((), None))
        self.assertTrue(all(hook is not None for hook in (self.spec.login, self.spec.logout, self.spec.account)))
        self.assertIsNone(self.spec.account())
        with self.assertRaisesRegex(ValueError, "minimal --login claude"):
            self.spec.create()

    def test_login_round_trip_checks_the_state_sends_the_pkce_verifier_and_stores_a_private_login(self):
        ext, seen = self.ext, {}

        def open_browser(url):
            query = dict(urllib.parse.parse_qsl(urllib.parse.urlparse(url).query))
            seen.update(query)
            self.assertEqual(query["code"], "true")
            self.assertEqual(query["code_challenge_method"], "S256")
            callback = query["redirect_uri"]
            with self.assertRaises(urllib.error.HTTPError) as caught:
                urllib.request.urlopen(f"{callback}?code=abc&state=wrong", timeout=5)
            self.assertEqual(caught.exception.code, 400)
            caught.exception.close()
            with urllib.request.urlopen(f"{callback}?code=abc&state={query['state']}", timeout=5) as response:
                self.assertEqual(response.status, 200)
            return True

        token_request = mock.Mock(
            return_value={"access_token": "a", "refresh_token": "r", "expires_in": 3600, "account": {"email_address": "u@x"}}
        )
        with mock.patch.object(ext, "_token_request", token_request), contextlib.redirect_stdout(io.StringIO()):
            creds = ext.login(open_browser=open_browser, timeout=5)

        body = token_request.call_args.args[0]
        self.assertEqual((body["grant_type"], body["code"], body["state"]), ("authorization_code", "abc", seen["state"]))
        self.assertEqual(body["redirect_uri"], seen["redirect_uri"])
        challenge = base64.urlsafe_b64encode(hashlib.sha256(body["code_verifier"].encode()).digest()).rstrip(b"=")
        self.assertEqual(challenge.decode(), seen["code_challenge"])
        self.assertEqual((creds.email, ext.load(), self.spec.account()), ("u@x", creds, "u@x"))
        stored = ext.auth_file()
        self.assertEqual(stored.parent, self.data)
        self.assertEqual(stat.S_IMODE(stored.stat().st_mode), 0o600)

    def test_the_token_provider_refreshes_only_when_expired_and_logout_forgets_the_login(self):
        ext = self.ext
        provider = ext.TokenProvider()
        self.stored(access="old", refresh="r", expires_in=3600)
        token_request = mock.Mock(return_value={"access_token": "new", "expires_in": 3600})
        with mock.patch.object(ext, "_token_request", token_request):
            self.assertEqual(provider().token, "old")
            token_request.assert_not_called()
            self.stored(access="old", refresh="r", expires_in=-1)
            self.assertEqual(provider().token, "new")
        token_request.assert_called_once_with(
            {"grant_type": "refresh_token", "client_id": ext.CLIENT_ID, "refresh_token": "r"},
            {"anthropic-beta": "oauth-2025-04-20"},
        )
        self.assertEqual((ext.load().access, ext.load().refresh), ("new", "r"))
        with contextlib.redirect_stdout(io.StringIO()):
            self.spec.logout()
        self.assertIsNone(self.spec.account())
        with self.assertRaisesRegex(RuntimeError, "Not logged in"):
            provider()

    def test_a_login_in_the_old_minimal_folder_is_neither_read_nor_moved(self):
        legacy = self.tmp / "home" / "claude-auth.json"
        legacy.parent.mkdir(parents=True, exist_ok=True)
        legacy.write_text(json.dumps({"access": "a", "refresh": "r", "expires_at": 1, "email": "old@x"}))
        self.assertIsNone(self.spec.account())
        self.assertTrue(legacy.is_file())
        self.assertEqual(self.ext.auth_file(), self.data / "claude-auth.json")
        self.assertFalse(self.ext.auth_file().exists())

    def test_the_sdk_client_is_made_on_first_use_with_the_login(self):
        with mock.patch.object(self.ext, "load", return_value=object()), mock.patch("anthropic.Anthropic") as make:
            provider = self.ext.ClaudeProvider()
            make.assert_not_called()
            self.assertIs(provider.client, provider.client)
        make.assert_called_once()
        self.assertIsInstance(make.call_args.kwargs["credentials"], self.ext.TokenProvider)

    def test_the_provider_sends_the_claude_code_identity_first(self):
        sent = {}

        def stream(**kwargs):
            sent.update(kwargs)
            final = SimpleNamespace(content=[], stop_reason="end_turn", usage=None)
            return nullcontext(SimpleNamespace(text_stream=iter(()), get_final_message=lambda: final))

        provider = self.ext.ClaudeProvider(client=SimpleNamespace(messages=SimpleNamespace(stream=stream)))
        provider.stream(model="m", system="s", messages=[], tools=[], on_text=None)
        self.assertEqual([block["text"] for block in sent["system"]], [self.ext.CLAUDE_CODE_IDENTITY, "s"])
        self.assertEqual(provider.name, "claude")


class ClaudeSubscriptionSettingsTest(ItemTest):
    def setUp(self):
        super().setUp()
        self.ext = None

    def app(self, settings=None, top=None, session_id="s"):
        """The item loaded with ``settings`` (and the top-level settings ``top`` next to them)."""
        if settings or top:
            self.write_settings(claude_subscription=settings or {})
            (self.tmp / "settings.json").write_text(
                json.dumps({**(top or {}), "extensions": {"settings": {"claude_subscription": settings or {}}}})
            )
        app = self.make_app(ITEM, [], session_id=session_id)
        self.ext = sys.modules[loader.module_name(ROOT / ITEM)]
        return app

    def provider(self, captured):
        """A ``ClaudeProvider`` whose client records the request of ``stream`` in ``captured`` and replies with one text."""

        def stream(**kwargs):
            captured.update(kwargs)
            final = SimpleNamespace(content=[], stop_reason="end_turn", usage=None)
            return nullcontext(SimpleNamespace(text_stream=iter(()), get_final_message=lambda: final))

        return self.ext.ClaudeProvider(client=SimpleNamespace(messages=SimpleNamespace(stream=stream)))

    def test_the_spec_keeps_its_defaults_and_knows_the_context_window(self):
        app = self.app()
        spec = app.registry.providers["claude"]
        self.assertEqual((spec.default_model, dict(spec.context_windows)), ("claude-sonnet-5-5", {"claude-": 200_000}))
        app.provider_name, app.model = "claude", spec.default_model
        self.assertEqual(app.context.context_window, 200_000)  # the built-in table only knows `anthropic`

    def test_settings_change_the_default_model_and_the_windows(self):
        app = self.app({"default_model": "claude-opus-9", "context_windows": {"claude-": 200_000, "claude-opus": 1_000_000}})
        spec = app.registry.providers["claude"]
        self.assertEqual(spec.default_model, "claude-opus-9")
        app.provider_name, app.model = "claude", "claude-opus-9"
        self.assertEqual(app.context.context_window, 1_000_000)
        app.model = "claude-haiku"
        self.assertEqual(app.context.context_window, 200_000)

    def test_the_context_window_setting_still_wins(self):
        app = self.app(top={"context_window": 1234})
        app.provider_name, app.model = "claude", "claude-sonnet-5-5"
        self.assertEqual(app.context.context_window, 1234)

    def test_bad_settings_are_reported_with_the_fix(self):
        for settings, problem in (
            ({"default_model": " "}, "default_model must not be empty; remove it to use claude-sonnet-5-5"),
            ({"context_windows": {"claude-": 0}}, "context_windows['claude-'] must be a positive whole number of tokens"),
            ({"context_windows": {"claude-": "big"}}, "context_windows['claude-'] must be a positive whole number"),
            ({"context_windows": []}, "extensions.settings.claude_subscription.context_windows"),
        ):
            with self.subTest(settings=settings):
                registry, errors = self.load(ITEM, **settings)
                self.assertTrue(any(problem in e for e in errors), errors)
                if "extensions.settings" not in problem:  # a wrong type keeps the default; a bad value is not registered
                    self.assertNotIn("claude", registry.providers)

    def test_reasoning_effort_turns_on_thinking_and_the_signed_thinking_goes_back(self):
        self.app()
        sent = {}
        provider = self.provider(sent)
        history = [
            {"role": "user", "content": "q"},
            {
                "role": "assistant",
                "content": [
                    {"type": "thinking", "thinking": "hmm", "signature": "sig"},
                    {"type": "thinking", "thinking": "other provider's", "signature": ""},
                    {"type": "text", "text": "a"},
                ],
            },
            {"role": "user", "content": "again"},
        ]
        provider.stream(model="m", system="s", messages=history, tools=[], on_text=None, options={"reasoning_effort": "high"})
        self.assertEqual(sent["thinking"], {"type": "enabled", "budget_tokens": 16000})
        self.assertEqual(sent["system"][0], {"type": "text", "text": self.ext.CLAUDE_CODE_IDENTITY})
        self.assertEqual([b["type"] for b in sent["messages"][1]["content"]], ["thinking", "text"])  # only the signed block goes back
        sent.clear()
        provider.stream(model="m", system="s", messages=history, tools=[], on_text=None)
        self.assertNotIn("thinking", sent)
        self.assertEqual([b["type"] for b in sent["messages"][1]["content"]], ["text"])

    def test_pictures_in_messages_and_tool_results_are_sent_as_the_api_wants(self):
        from minimal.api import image_block

        self.app()
        sent = {}
        provider = self.provider(sent)
        picture = image_block(b"\x89PNG\r\n\x1a\n", "image/png")
        history = [
            {"role": "user", "content": [{"type": "text", "text": "look"}, picture]},
            {"role": "assistant", "content": [{"type": "tool_use", "id": "t", "name": "read", "input": {}}]},
            {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t", "content": [picture]}]},
        ]
        provider.stream(model="m", system="s", messages=history, tools=[], on_text=None)
        self.assertEqual(sent["messages"][0]["content"][1], picture)
        self.assertEqual(sent["messages"][2]["content"][0]["content"], [picture])


if __name__ == "__main__":
    unittest.main()
