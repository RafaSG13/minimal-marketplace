"""prompts: template files in a temp global and project folder, expanded by /p."""

from pathlib import Path

from support import FakeUI, ItemTest

ITEM = "extensions/prompts.py"


def write_prompt(root, name, body, description=None):
    Path(root).mkdir(parents=True, exist_ok=True)
    head = f"---\ndescription: {description}\n---\n" if description else ""
    (Path(root) / f"{name}.md").write_text(head + body)


class PickUI(FakeUI):
    def __init__(self, pick=None, text=None):
        super().__init__()
        self.picked, self.rows, self.preview, self.text, self.titles = pick, None, None, text, []

    def pick(self, title, items, *, preview=None, **kw):
        self.rows, self.preview = items, preview
        return self.picked

    def ask_text(self, title, **kw):
        self.titles.append(title)
        return self.text


class PromptsTest(ItemTest):
    def setUp(self):
        super().setUp()
        self.global_dir = self.tmp / "prompts"
        self.work = self.tmp / "work"
        self.project_dir = self.work / ".minimal" / "prompts"
        self.queued = []

    def use(self, ui=None, trusted=True):
        registry, errors = self.load(ITEM, global_dir=str(self.global_dir))
        self.assertEqual(errors, [])
        self.registry = registry
        return self.ctx(cwd=self.work, project_trusted=trusted, ui=ui or FakeUI(), queue_user_message=self.queued.append)

    def run_p(self, args, ctx):
        return self.registry.commands["p"].run(args, ctx)

    def test_arguments_and_positional_placeholders_are_filled_and_queued(self):
        write_prompt(self.global_dir, "review", "Review $1 carefully. $ARGUMENTS")
        ctx = self.use()
        self.assertIsNone(self.run_p("review src/x.py", ctx))
        self.assertEqual(self.queued, ["Review src/x.py carefully. src/x.py"])

    def test_quotes_group_words_and_missing_ones_are_empty(self):
        write_prompt(self.global_dir, "cmp", "[$1] [$2] [$3]")
        ctx = self.use()
        self.run_p('cmp "a b" c', ctx)
        self.run_p("cmp 'unbalanced x", ctx)  # not valid shell quoting: split on whitespace instead
        self.assertEqual(self.queued, ["[a b] [c] []", "['unbalanced] [x] []"])

    def test_a_project_template_overrides_a_global_one_only_when_trusted(self):
        write_prompt(self.global_dir, "t", "global")
        write_prompt(self.project_dir, "t", "project")
        write_prompt(self.project_dir, "only", "only here")
        ctx = self.use(trusted=True)
        self.run_p("t", ctx)
        self.assertEqual(self.queued, ["project"])
        untrusted = self.ctx(cwd=self.work, project_trusted=False, queue_user_message=self.queued.append)
        self.run_p("t", untrusted)
        self.assertEqual(self.queued[-1], "global")
        self.assertIn("no prompt 'only'", self.run_p("only", untrusted))

    def test_an_unknown_name_says_where_to_look(self):
        ctx = self.use()
        out = self.run_p("nope", ctx)
        self.assertTrue(out.startswith("no prompt 'nope'; /p lists them (folders: "), out)
        self.assertIn(str(self.global_dir), out)
        self.assertEqual(self.queued, [])

    def test_picking_from_the_list_asks_for_arguments_only_when_the_template_uses_them(self):
        write_prompt(self.global_dir, "plain", "Just do it.", description="No args.")
        write_prompt(self.global_dir, "with", "Fix $ARGUMENTS")
        ui = PickUI(pick="with", text="bug 12")
        ctx = self.use(ui)
        self.run_p("", ctx)
        self.assertEqual(ui.rows, [("plain", "plain", "No args."), ("with", "with")])
        self.assertEqual(ui.preview("with"), "Fix $ARGUMENTS")
        self.assertEqual(ui.titles, ["Arguments for with"])
        self.assertEqual(self.queued, ["Fix bug 12"])
        ui.picked = "plain"
        self.run_p("", ctx)
        self.assertEqual(ui.titles, ["Arguments for with"])
        self.assertEqual(self.queued[-1], "Just do it.")

    def test_cancelling_the_pick_or_the_arguments_queues_nothing(self):
        write_prompt(self.global_dir, "with", "Fix $ARGUMENTS")
        ui = PickUI(pick=None)
        ctx = self.use(ui)
        self.assertIsNone(self.run_p("", ctx))
        ui.picked, ui.text = "with", None
        self.assertIsNone(self.run_p("", ctx))
        self.assertEqual(self.queued, [])

    def test_an_empty_expansion_is_reported(self):
        write_prompt(self.global_dir, "blank", "$1", description="d")
        ctx = self.use()
        self.assertEqual(self.run_p("blank ''", ctx), "prompt 'blank' is empty")
        self.assertEqual(self.queued, [])

    def test_bad_files_are_skipped_and_reported_once(self):
        write_prompt(self.global_dir, "good", "ok")
        write_prompt(self.global_dir, "Bad_Name", "x")
        (self.global_dir / "open.md").write_text("---\ndescription: never closed\nbody\n")
        ctx = self.use()
        self.run_p("good", ctx)
        self.run_p("good", ctx)
        self.assertEqual(self.queued, ["ok", "ok"])
        problems = self.registry.problems
        self.assertEqual(len(problems), 2)
        self.assertTrue(any("Bad_Name.md" in p and "skipped" in p for p in problems))
        self.assertTrue(any("open.md" in p and "not closed" in p for p in problems))

    def test_completion_lists_names_starting_with_the_typed_word(self):
        write_prompt(self.global_dir, "review", "x")
        write_prompt(self.global_dir, "refactor", "x")
        write_prompt(self.global_dir, "plan", "x")
        ctx = self.use()
        complete = self.registry.commands["p"].complete
        self.assertEqual(complete("re", ctx), ["refactor", "review"])
        self.assertEqual(complete("review x", ctx), [])

    def test_a_template_edited_on_disk_is_picked_up_by_the_next_command(self):
        write_prompt(self.global_dir, "t", "one")
        ctx = self.use()
        self.run_p("t", ctx)
        path = self.global_dir / "t.md"
        path.write_text("two")
        import os

        stat = path.stat()
        os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns + 10_000_000))
        self.run_p("t", ctx)
        self.assertEqual(self.queued, ["one", "two"])
