"""profiles: /profile save, apply, list and delete; the built-ins focus and default; name validation; atomic files."""

import contextlib
import io
import json
import unittest
from types import SimpleNamespace
from unittest import mock

from minimal import config

from support import ItemTest

ITEM = "extensions/profiles.py"


class FakeSettings:
    """What ``ctx.settings`` offers: ``get`` reads ``values``, ``update`` records the call."""

    def __init__(self, values=None, error=None):
        self.values = dict(values or {})
        self.updates = []
        self.error = error

    def get(self, key, default=None):
        return self.values.get(key, default)

    def update(self, changes, *, scope="global", apply=True):
        if self.error:
            raise ValueError(self.error)
        self.updates.append((dict(changes), scope))


class ProfilesTest(ItemTest):
    def loaded(self, **settings):
        registry, errors = self.load(ITEM, **settings)
        self.assertEqual(errors, [])
        return registry

    def folder(self):
        return config.HOME_DIR / "data" / "global" / "profiles"

    def run_cmd(self, registry, args, values=None, theme="dark", themes=("dark", "night"), error=None):
        settings = FakeSettings(values, error)
        switched = []

        def set_theme(name, save=False):
            switched.append(name)
            return name in themes

        ctx = self.ctx(settings=settings, theme=SimpleNamespace(name=theme), set_theme=set_theme)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            registry.commands["profile"].run(args, ctx)
        return out.getvalue(), settings, switched

    def test_register_writes_nothing(self):
        self.loaded()
        self.assertFalse(self.folder().exists())

    def test_disabled_registers_nothing(self):
        registry = self.loaded(enabled=False)
        self.assertNotIn("profile", registry.commands)

    def test_save_stores_ui_settings_and_theme_atomically(self):
        registry = self.loaded()
        out, settings, _ = self.run_cmd(
            registry, "save work", {"ui.sidebar": "left", "ui.keys": {"toggle_sidebar": "ctrl+t"}, "theme": "x"}
        )
        self.assertIn("Saved profile work: 2 ui setting(s), theme dark", out)
        data = json.loads((self.folder() / "work.json").read_text())
        self.assertEqual(data["theme"], "dark")
        self.assertEqual(data["settings"]["ui.sidebar"], "left")
        self.assertEqual(data["settings"]["ui.keys"], {"toggle_sidebar": "ctrl+t"})
        self.assertIsNone(data["settings"]["ui.density"])
        self.assertNotIn("theme", data["settings"])
        self.assertEqual(list(self.folder().glob("*.tmp")), [])
        self.assertEqual(settings.updates, [])

    def test_save_replaces_an_existing_profile(self):
        registry = self.loaded()
        self.run_cmd(registry, "save work", {"ui.sidebar": "left"})
        out, _, _ = self.run_cmd(registry, "save work", {"ui.sidebar": "right"})
        self.assertIn("Replaced profile work", out)
        self.assertEqual(json.loads((self.folder() / "work.json").read_text())["settings"]["ui.sidebar"], "right")

    def test_theme_setting_off_leaves_the_theme_out_and_unapplied(self):
        registry = self.loaded(theme=False)
        self.run_cmd(registry, "save work", {"ui.density": "compact"})
        self.assertIsNone(json.loads((self.folder() / "work.json").read_text())["theme"])
        (self.folder() / "other.json").write_text(json.dumps({"settings": {}, "theme": "night"}))
        _, _, switched = self.run_cmd(registry, "other")
        self.assertEqual(switched, [])

    def test_apply_writes_global_scope_unsets_nulls_and_switches_theme(self):
        registry = self.loaded()
        self.run_cmd(registry, "save work", {"ui.sidebar": "left"}, theme="night")
        out, settings, switched = self.run_cmd(registry, "work")
        changes, scope = settings.updates[0]
        self.assertEqual(scope, "global")
        self.assertEqual(changes["ui.sidebar"], "left")
        self.assertIsNone(changes["ui.density"])
        self.assertTrue(all(k.startswith("ui.") for k in changes))
        self.assertEqual(switched, ["night"])
        self.assertIn("Applied profile work: 1 ui setting(s) set", out)

    def test_apply_reports_a_theme_that_is_not_installed(self):
        registry = self.loaded()
        self.run_cmd(registry, "save work", {}, theme="gone")
        out, settings, _ = self.run_cmd(registry, "work")
        self.assertEqual(len(settings.updates), 1)
        self.assertIn("'gone' was not applied", out)

    def test_focus_hides_only_the_sidebar(self):
        registry = self.loaded()
        _, settings, switched = self.run_cmd(registry, "focus")
        self.assertEqual(settings.updates, [({"ui.sidebar": "hidden"}, "global")])
        self.assertEqual(switched, [])

    def test_default_unsets_every_ui_key(self):
        registry = self.loaded()
        _, settings, _ = self.run_cmd(registry, "default")
        changes = settings.updates[0][0]
        self.assertEqual(set(changes.values()), {None})
        self.assertIn("ui.sidebar", changes)
        self.assertIn("ui.keys", changes)

    def test_builtins_cannot_be_overwritten_or_deleted(self):
        registry = self.loaded()
        for name in ("focus", "default"):
            out, _, _ = self.run_cmd(registry, f"save {name}")
            self.assertIn("built in and cannot be overwritten", out)
            out, _, _ = self.run_cmd(registry, f"delete {name}")
            self.assertIn("built in and cannot be deleted", out)
            self.assertFalse((self.folder() / f"{name}.json").exists())

    def test_a_disk_file_named_like_a_builtin_does_not_shadow_it(self):
        registry = self.loaded()
        self.folder().mkdir(parents=True)
        (self.folder() / "focus.json").write_text(json.dumps({"settings": {"ui.sidebar": "left"}, "theme": None}))
        _, settings, _ = self.run_cmd(registry, "focus")
        self.assertEqual(settings.updates[0][0], {"ui.sidebar": "hidden"})
        self.assertNotIn("focus", self.run_cmd(registry, "list")[0].split("built-in: no sidebar")[1])

    def test_bad_names_are_refused_with_the_rule(self):
        registry = self.loaded()
        for bad in ("../x", "A", "a b c", "-x", "x" * 33, "list", "save"):
            out, _, _ = self.run_cmd(registry, f"save {bad}")
            self.assertTrue(out.startswith("Error:"), bad)
        out, _, _ = self.run_cmd(registry, "save ../x")
        self.assertIn("lowercase letters, digits", out)
        self.assertFalse(self.folder().exists() and any(self.folder().iterdir()))
        out, _, _ = self.run_cmd(registry, "apply/../../etc")
        self.assertIn("is not a profile name", out)

    def test_control_characters_in_a_bad_name_are_not_printed(self):
        registry = self.loaded()
        out, _, _ = self.run_cmd(registry, "save \x1b[31mred")
        self.assertNotIn("\x1b", out)
        out, _, _ = self.run_cmd(registry, "x\x1b[2J")
        self.assertNotIn("\x1b", out)

    def test_unknown_profile_says_how_to_create_it(self):
        registry = self.loaded()
        out, settings, _ = self.run_cmd(registry, "nothing")
        self.assertIn("no profile 'nothing'", out)
        self.assertIn("/profile save nothing", out)
        self.assertEqual(settings.updates, [])

    def test_delete_removes_the_file_and_reports_a_missing_one(self):
        registry = self.loaded()
        self.run_cmd(registry, "save work")
        out, _, _ = self.run_cmd(registry, "delete work")
        self.assertIn("Deleted profile work", out)
        self.assertFalse((self.folder() / "work.json").exists())
        out, _, _ = self.run_cmd(registry, "delete work")
        self.assertIn("no profile 'work'", out)

    def test_list_shows_builtins_saved_and_damaged_profiles(self):
        registry = self.loaded()
        self.run_cmd(registry, "save work", {"ui.sidebar": "left"})
        (self.folder() / "broken.json").write_text("{not json")
        (self.folder() / "bad name.json").write_text("{}")
        out, _, _ = self.run_cmd(registry, "list")
        self.assertIn("focus", out)
        self.assertIn("default", out)
        self.assertRegex(out, r"work\s+1 ui setting\(s\), theme dark")
        self.assertRegex(out, r"broken\s+damaged")
        self.assertNotIn("bad name", out)

    def test_damaged_profile_is_not_applied(self):
        registry = self.loaded()
        self.folder().mkdir(parents=True)
        (self.folder() / "broken.json").write_text("[]")
        out, settings, _ = self.run_cmd(registry, "broken")
        self.assertIn("is not a profile file", out)
        self.assertEqual(settings.updates, [])

    def test_unknown_keys_in_a_file_are_skipped_not_written(self):
        registry = self.loaded()
        self.folder().mkdir(parents=True)
        (self.folder() / "odd.json").write_text(
            json.dumps({"settings": {"ui.sidebar": "left", "permissions.allow": ["bash"], "theme": "x"}, "theme": None})
        )
        out, settings, _ = self.run_cmd(registry, "odd")
        self.assertEqual(settings.updates, [({"ui.sidebar": "left"}, "global")])
        self.assertIn("Skipped permissions.allow", out)

    def test_a_refused_update_is_reported_and_the_theme_is_left(self):
        registry = self.loaded()
        self.run_cmd(registry, "save work", {}, theme="night")
        out, _, switched = self.run_cmd(registry, "work", error="ui.sidebar must be one of right, left, hidden")
        self.assertIn("Error: ui.sidebar must be one of", out)
        self.assertEqual(switched, [])

    def test_usage_for_missing_arguments(self):
        registry = self.loaded()
        self.assertIn("usage:", self.run_cmd(registry, "")[0])
        self.assertIn("needs one name", self.run_cmd(registry, "save")[0])
        self.assertIn("needs one name", self.run_cmd(registry, "delete a b")[0])

    def test_completion(self):
        registry = self.loaded()
        self.run_cmd(registry, "save work")
        complete = registry.commands["profile"].complete
        ctx = self.ctx()
        self.assertEqual(complete("wo", ctx), ["work"])
        self.assertEqual(complete("de", ctx), ["delete", "default"])
        self.assertEqual(complete("delete w", ctx), ["delete work"])
        self.assertEqual(complete("save x", ctx), [])

    def test_failed_write_leaves_no_temp_file_and_the_old_profile(self):
        registry = self.loaded()
        self.run_cmd(registry, "save work", {"ui.sidebar": "left"})
        with mock.patch("os.replace", side_effect=OSError("disk full")):
            out, _, _ = self.run_cmd(registry, "save work", {"ui.sidebar": "right"})
        self.assertIn("Error:", out)
        self.assertIn("could not be read or written", out)
        self.assertEqual(list(self.folder().glob("*.tmp")), [])
        self.assertEqual(json.loads((self.folder() / "work.json").read_text())["settings"]["ui.sidebar"], "left")

    @staticmethod
    def command(app, line):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            app.run_command(line)
        return out.getvalue()

    def test_with_the_real_settings_a_saved_profile_round_trips(self):
        settings_file = self.tmp / "settings.json"
        settings_file.write_text(json.dumps({"ui": {"sidebar": "left", "density": "compact", "keys": {"toggle_sidebar": "ctrl+t"}}}))
        app = self.make_app(ITEM, [])
        self.command(app, "/profile save mine")
        self.command(app, "/profile default")
        self.assertNotIn("ui", json.loads(settings_file.read_text()))
        out = self.command(app, "/profile mine")
        self.assertNotIn("Error", out)
        self.assertEqual(
            json.loads(settings_file.read_text())["ui"],
            {"sidebar": "left", "density": "compact", "keys": {"toggle_sidebar": "ctrl+t"}},
        )
        self.command(app, "/profile focus")
        self.assertEqual(json.loads(settings_file.read_text())["ui"]["sidebar"], "hidden")


if __name__ == "__main__":
    unittest.main()
