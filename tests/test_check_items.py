"""scripts/check_items.py: the marketplace's contrast gate, run as the marketplace's CI runs it."""

from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
import unittest
from pathlib import Path

from support import ROOT

ENV = {k: v for k, v in os.environ.items() if k != "GITHUB_BASE_REF"}
"""The gate diffs against the base branch when GITHUB_BASE_REF is set (CI on a pull request); these tests run it on
throwaway checkouts that are not git repositories."""


def load_module(path):
    spec = importlib.util.spec_from_file_location(path.stem, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def rgb(color):
    return tuple(int(color[i : i + 2], 16) for i in (1, 3, 5))


def luminance(color):
    """WCAG relative luminance, written out here independently of the script under test."""
    linear = [c / 255 for c in rgb(color)]
    r, g, b = (c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in linear)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def ratio(a, b):
    hi, lo = sorted((luminance(a), luminance(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


class CheckItemsGateTest(unittest.TestCase):
    """``scripts/check_items.py``' contrast gate, run as the marketplace's CI runs it."""

    script = ROOT / "scripts" / "check_items.py"

    def setUp(self):
        self.module = load_module(self.script)

    def test_the_marketplace_passes(self):
        done = subprocess.run([sys.executable, str(self.script)], capture_output=True, text=True, env=ENV)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertTrue(done.stdout.startswith("ok:"))

    def test_every_theme_item_is_read_without_importing_it(self):
        found = {item.stem: self.module.theme_palettes((self.module.ROOT / item).read_text()) for item in self.module.items() if item.parts[0] == "themes" and not self.module.is_tombstone(item)}
        self.assertEqual(len(found["accessible_themes"]), 2)
        for stem, palettes in found.items():
            self.assertTrue(palettes, stem)
            for name, colors in palettes:
                self.assertRegex(colors["background"], "^#[0-9a-f]{6}$")

    def test_floors_and_a_weak_theme(self):
        weak = {"dark": True, "background": "#000000", "foreground": "#ffffff", "accent": "#222222", "dim": "#333333"}
        problems = self.module.check_theme("t", weak)
        joined = "\n".join(problems)
        for fragment in ("accent #222222 on background", "dim #333333 on background", "dim #333333 on panel", "pending_bg and success_bg"):
            self.assertIn(fragment, joined)
        self.assertNotIn("foreground", joined)

    def test_a_light_theme_without_state_colours_gets_minimals_defaults(self):
        colors = {"dark": False, "background": "#ffffff", "foreground": "#000000", "accent": "#0033b3", "dim": "#595959"}
        self.assertEqual([p for p in self.module.check_theme("t", colors) if "pending_bg" not in p], [])

    def test_the_ratios_match_the_wcag_formula(self):
        self.assertAlmostEqual(self.module.contrast("#000000", "#ffffff"), 21.0)
        self.assertAlmostEqual(self.module.contrast("#777777", "#ffffff"), ratio("#777777", "#ffffff"))

    def test_non_literal_colours_are_reported(self):
        self.assertEqual(
            self.module.check_theme("t", {"background": "#000000", "foreground": "white", "accent": "#ffffff"}),
            ["t: foreground must be a #rrggbb literal"],
        )

    def test_a_failing_theme_fails_the_script(self):
        import shutil
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "scripts").mkdir()
            shutil.copy(self.script, root / "scripts" / "check_items.py")
            (root / "themes").mkdir()
            (root / "README.md").write_text("`themes/bad.py`")
            (root / "themes" / "bad.py").write_text(
                'def register(minimal):\n    minimal.register_theme("bad", dark=True, background="#000000", foreground="#ffffff", '
                'accent="#ffffff", dim="#333333")\n'
            )
            done = subprocess.run([sys.executable, str(root / "scripts" / "check_items.py")], capture_output=True, text=True, env=ENV)
        self.assertEqual(done.returncode, 1)
        self.assertIn("themes/bad.py [bad]: dim #333333 on background #000000", done.stdout)


TOMBSTONE = '''"""Retired: merged into widgets/new, install it with /ext. Remove it with /ext."""
__version__ = "2.0"
__api__ = "2.5"


def register(minimal):
    minimal.report_problem("widgets/old is retired: merged into widgets/new, install it with /ext. Remove it with /ext.")
'''
LIVE = '__version__ = "1.0"\n__api__ = "2.5"\n\n\ndef register(minimal):\n    pass\n'
README = """Use only these: {tags} (CI rejects any other).

## Catalogue

| Item | Path | What |
| --- | --- | --- |
| `widgets/new` | `widgets/new.py` | x |

### Retired

| Item | Path | Why |
| --- | --- | --- |
| `widgets/old` | `widgets/old.py` | y |

## Writing an item
"""


class GateRulesTest(unittest.TestCase):
    """The gate's catalogue, tag, tombstone and vendored-block rules, run on a throwaway checkout."""

    def setUp(self):
        import tempfile

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        module = load_module(ROOT / "scripts" / "check_items.py")
        self.module = module
        (self.root / "scripts").mkdir()
        (self.root / "scripts" / "check_items.py").write_text((ROOT / "scripts" / "check_items.py").read_text())
        (self.root / "widgets").mkdir()
        (self.root / "tests").mkdir()
        (self.root / "tests" / "test_new.py").write_text("def test_x(): pass\n")
        self.write("widgets/new.py", LIVE)
        self.write("widgets/old.py", TOMBSTONE)
        self.readme()

    def write(self, name, text):
        (self.root / name).write_text(text)

    def readme(self, text=None, tags=None):
        tags = ", ".join(f"`{t}`" for t in tags or self.module.TAGS)
        self.write("README.md", (README if text is None else text).format(tags=tags))

    def gate(self):
        done = subprocess.run([sys.executable, str(self.root / "scripts" / "check_items.py")], capture_output=True, text=True, env=ENV)
        return done.returncode, done.stdout

    def test_a_live_item_and_a_tombstone_with_their_rows_pass(self):
        self.assertEqual(self.gate(), (0, "ok: 2 items\n"))

    def test_a_tombstone_row_must_be_in_the_retired_table_and_a_live_row_outside_it(self):
        self.readme(README.replace("| `widgets/old` | `widgets/old.py` | y |\n", "").replace("## Writing", "| `widgets/new` | `widgets/new.py` | z |\n\n## Writing"))
        self.write("widgets/new.py", LIVE)
        code, out = self.gate()
        self.assertEqual(code, 1)
        self.assertIn("widgets/old.py: add a row for `widgets/old.py` to the Retired table", out)

    def test_a_row_without_an_item_is_an_orphan(self):
        self.readme(README.replace("## Writing", "| `widgets/gone` | `widgets/gone.py` | z |\n\n## Writing"))
        code, out = self.gate()
        self.assertEqual(code, 1)
        self.assertIn("the row for `widgets/gone.py` has no item", out)

    def test_the_readme_tag_list_must_equal_the_tags(self):
        self.readme(tags=list(self.module.TAGS)[:-1] + ["bogus"])
        code, out = self.gate()
        self.assertEqual(code, 1)
        self.assertIn(f"missing: {self.module.TAGS[-1]}; unknown: bogus", out)

    def test_a_tombstone_does_more_than_report_a_problem_or_has_the_wrong_api(self):
        self.write("widgets/old.py", TOMBSTONE.replace('"2.5"', '"2.4"').replace("minimal.report_problem(", "print(minimal.api_version()); minimal.report_problem("))
        code, out = self.gate()
        self.assertEqual(code, 1)
        self.assertIn('widgets/old.py: a tombstone must have __api__ = "2.5"', out)
        self.assertIn("register of a tombstone may only call minimal.report_problem(...)", out)

    def test_a_tombstone_message_names_its_item(self):
        self.write("widgets/old.py", TOMBSTONE.replace("widgets/old is retired", "something is retired"))
        code, out = self.gate()
        self.assertEqual(code, 1)
        self.assertIn("the report_problem message must start with 'widgets/old is retired: '", out)

    def test_a_vendored_block_must_equal_its_shared_file_byte_for_byte(self):
        (self.root / "scripts" / "vendored").mkdir()
        self.write("scripts/vendored/clip.py", "def clip(text):\n    return text[:10]\n")
        block = "# --- vendored clip ---\n{}# --- end vendored clip ---\n"
        self.write("widgets/new.py", LIVE + block.format("def clip(text):\n    return text[:10]\n"))
        self.assertEqual(self.gate()[0], 0)
        self.write("widgets/new.py", LIVE + block.format("def clip(text):\n    return text[:11]\n"))
        code, out = self.gate()
        self.assertEqual(code, 1)
        self.assertIn("widgets/new.py: vendored block 'clip' differs from scripts/vendored/clip.py", out)

    def test_the_vendored_tags_file_must_define_the_gates_tags(self):
        (self.root / "scripts" / "vendored").mkdir()
        self.write("scripts/vendored/tags.py", f"TAGS = {tuple(self.module.TAGS)!r}\n")
        self.assertEqual(self.gate()[0], 0)
        self.write("scripts/vendored/tags.py", 'TAGS = ("git",)\n')
        code, out = self.gate()
        self.assertEqual(code, 1)
        self.assertIn("scripts/vendored/tags.py: TAGS must equal TAGS", out)

    def test_an_item_without_tests_fails_unless_it_is_a_tombstone(self):
        (self.root / "tests" / "test_new.py").unlink()
        code, out = self.gate()
        self.assertEqual(code, 1)
        self.assertIn("widgets/new.py: no tests/test_new.py with a test", out)
        self.assertNotIn("widgets/old.py: no tests", out)


if __name__ == "__main__":
    unittest.main()
