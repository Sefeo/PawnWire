# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""Planted faults must stop tools/check_docs.py, and their healthy twins must not. Invented trees; no Unreal.

This file is exported too, so a personal path is joined at run time: written out whole,
the scan of the real repository would report it.
"""
import argparse
import contextlib
import io
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from tools import check_docs

HOME = "C:" + "/Users/" + "maker/notes.md"
ALLOW = "# comment\ndocs/guide.md\ndocs/other.md\ncli/\n"


class Tree(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="pw docs проба ")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.write("tools/export-allow.txt", ALLOW)
        self.write("docs/guide.md", "# Guide\n")
        self.write("docs/other.md", "# Other\n")

    def write(self, name, text):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def found(self, lines, every=False):
        """The problems of docs/guide.md made of these lines, as (line, reason)."""
        self.write("docs/guide.md", "\n".join(lines) + "\n")
        return [(number, reason) for name, number, reason in check_docs.check(self.root, every)[0]
                if name == "docs/guide.md"]

    def run_main(self, *args):
        out = io.TextIOWrapper(io.BytesIO(), encoding="utf-8")
        with contextlib.redirect_stdout(out):
            code = check_docs.main(["--root", str(self.root), *args])
        out.seek(0)
        return code, out.read()


class LinkTest(Tree):
    def test_each_fault_once_with_its_line_and_healthy_twins_pass(self):
        self.write("docs/private.md", "# Private\n")
        self.write("docs/other.md", "# Other\n## Set up\n")
        self.write("cli/run.py", "pass\n")
        self.write("cli/notes.md", "# A document under a listed folder is not public\n")
        self.assertEqual(self.found([
            "[healthy](other.md) and [code](../cli/run.py#L3) and [folder](../cli/)",    # 1
            "[missing](gone.md)",                                                        # 2
            "[healthy](other.md#set-up) and [here](#guide)",                             # 3
            "[no heading](other.md#setup)",                                              # 4
            "[not public](private.md) and ![twin](../docs/other.md)",                    # 5
            "[under a folder](../cli/notes.md)",                                         # 6
            f"[personal]({HOME})",                                                       # 7
            "[web](https://example.com/gone.md#x) and <a href='other.md'>html</a>",      # 8
            "`[code](gone.md)` and <!-- [comment](gone.md) -->",                         # 9
            "```", "[block](gone.md)", "```",                                            # 10-12
            "[a `wrapped",                                                               # 13
            "name`](gone%20too.md)",                                                     # 14
            "[reference][r]",                                                            # 15
            "[r]: absent.md",                                                            # 16
            "# Guide",                                                                   # 17
        ]), [
            (2, "missing file: docs/gone.md"),
            (4, "missing heading: #setup in docs/other.md"),
            (5, "not public: docs/private.md"),
            (6, "not public: cli/notes.md"),
            (7, f"link to a path on one machine: {HOME}"),
            (14, "missing file: docs/gone too.md"),
            (16, "missing file: docs/absent.md"),
        ])

    def test_heading_names_follow_github(self):
        headings = ["# Step 3b · Keep `tools/` out", "## The `_parser` of **pw.py**, _really_?", "## Звіт про помилку",
                    "## Twice", "## Twice", "> ## In a [quote](other.md)", "Under a line", "------------",
                    "```", "## Not a heading", "```", '<a name="by-hand"></a>']
        good = ["step-3b--keep-tools-out", "the-_parser-of-pwpy-really", "звіт-про-помилку", "twice", "twice-1",
                "in-a-quote", "under-a-line", "by-hand"]
        bad = ["not-a-heading", "twice-2", "Twice"]
        self.write("docs/other.md", "\n".join(headings) + "\n")
        links = [f"[x](other.md#{name})" for name in good + bad]
        self.assertEqual(self.found(links), [(len(good) + i, f"missing heading: #{name} in docs/other.md")
                                             for i, name in enumerate(bad, 1)])

    def test_all_reads_private_documents_and_lets_them_link_to_private_ones(self):
        self.write("docs/private.md", "[twin](secret.md) [broken](gone.md)\n")
        self.write("docs/secret.md", "# Secret\n")
        self.assertEqual(check_docs.check(self.root)[0], [])
        self.assertEqual(check_docs.check(self.root, every=True)[0], [("docs/private.md", 1, "missing file: docs/gone.md")])

    @unittest.skipUnless(shutil.which("git"), "needs Git")
    def test_a_checkout_counts_only_tracked_files(self):
        self.write("docs/guide.md", "[untracked](other.md)\n")
        subprocess.run(["git", "-C", str(self.root), "init", "-q"], check=True)
        subprocess.run(["git", "-C", str(self.root), "add", "docs/guide.md", "tools"], check=True)
        self.assertEqual(check_docs.check(self.root)[0], [("docs/guide.md", 1, "missing file: docs/other.md")])


class CommandTest(Tree):
    def test_each_fault_once_with_its_line_and_healthy_twins_pass(self):
        self.assertEqual(self.found([
            "```powershell",                                                                        # 1
            r".\pw.cmd --pid PID --world TOKEN describe --peers",                                   # 2
            r".\pw.cmd --pid PID descirbe",                                                         # 3
            "pw.cmd motion show RUN_ID --events",                                                   # 4
            "pw.cmd motion replay RUN_ID",                                                          # 5
            "py -3 cli/pw.py read p1 --since c8",                                                   # 6
            "py -3 cli/pw.py read p1 --within 8m",                                                  # 7
            "$ pw metrics start|show|stop --scope workspace",                                       # 8
            "pw metrics reset",                                                                     # 9
            "./Plugins/PawnWire/CLI/pw do IA_Move --value=0,1 --ticks 5",                           # 10
            "./Plugins/PawnWire/CLI/pw do move --axis 0.08,0",                                      # 11
            "pw do aim switch",                                                                     # 12
            "pw.cmd describe --bogus yes; pw.cmd describe --pid 5",                                 # 13
            '& "E:\\My Games\\Plugins\\PawnWire\\CLI\\pw.cmd" jmp',                                 # 14
            'py -3 "E:\\My Games\\cli\\pw.py" jmp2',                                                # 15
            "pw.cmd clip read ID `",                                                                # 16
            "    --tracks adapters --bogus",                                                        # 17
            "```",
            "Inline `pw step 3`, `pw.cmd ui key Down` and `pw.cmd ui swipe`.",                      # 19
        ]), [
            (3, "unknown command 'descirbe'"),
            (5, "unknown subcommand 'replay' of 'motion'"),
            (7, "unknown option '--within' of 'read'"),
            (9, "unknown subcommand 'reset' of 'metrics'"),
            (11, "unknown option '--axis' of 'do'"),
            (12, "unexpected argument 'switch' after 'do'"),
            (13, "unknown option '--bogus' of 'describe'"),
            (13, "unknown option '--pid' of 'describe'"),
            (14, "unknown command 'jmp'"),
            (15, "unknown command 'jmp2'"),
            (16, "unknown option '--bogus' of 'clip read'"),
            (19, "unknown command 'step'"),
            (19, "unknown subcommand 'swipe' of 'ui'"),
        ])

    def test_placeholders_and_prose_are_no_error(self):
        self.assertEqual(self.found([
            "The pw command is prose, and pw run is prose too. So is pw.cmd why.",
            "`pw`, `pw.cmd`, `cli/pw.py`, `gallery.pw.json`, `.pawnwire/adapter.md`, `tests/test_pw.py --bad`",
            "`pw.cmd --pid PID ...` `pw.cmd <command> [--option]` `pw.cmd [--pid N] [command]`",
            '`py -3 "<UE_5.9>/cli/pw.py" --pid <the PID> describe --json` `pw.cmd clip show ID --text`',
            "`pw.cmd mouse -2 1 --hold RightMouseButton` `pw.cmd plan 'key F; wait .2' --timeout 3`",
            "`pw.cmd shot | pw.cmd errors` `pw.cmd read > out.txt --bad`",
            "```text",
            "   |  skill + pw CLI   |",
            "# the pw tool answers here",
            "Run pw.cmd describe first and then decide.",
            "- use `pw.cmd describe` first.",
            "- use `./Plugins/PawnWire/CLI/pw play start`. It needs live access.",
            "```",
        ]), [])

    def test_hidden_names_pass(self):
        # Hidden: a subcommand that --help lists without a line, and an option it does not list at all.
        parser = check_docs.pw._parser()
        sub = next(a for a in parser._actions if isinstance(a, argparse._SubParsersAction))
        hidden = sorted(set(sub.choices) - {a.dest for a in sub._choices_actions})
        self.assertIn("collect", hidden)
        plan = sub.choices["plan"]
        self.assertNotIn("--engine", plan.format_help())
        self.assertIn("--engine", plan._option_string_actions)
        self.assertEqual(self.found([f"`pw.cmd {name} --help`" for name in hidden]
                                    + ["`pw.cmd plan --engine 'wait 1'`"]), [])

    def test_the_options_the_parser_never_sees_are_real(self):
        for name in check_docs.ANYWHERE:
            self.assertEqual(check_docs.pw.parse(["describe", name]).cmd, "describe")


class PlanTest(Tree):
    """Steps of a quoted plan, judged by the CLI's own offline validation."""

    def test_each_fault_once_with_its_line_and_healthy_twins_pass(self):
        found = self.found([
            "```powershell",                                                                            # 1
            'pw.cmd plan --delta off "key E; wait .3; read p1 pos"',                                    # 2
            'pw.cmd --pid PID plan "key E; wiat .3"',                                                   # 3
            'pw.cmd plan "key E --ticks 3; wait 1"',                                                    # 4
            'pw.cmd plan "key E --tikcs 3; wait 1"',                                                    # 5
            'pw.cmd plan "key E; wait 1',                                                               # 6
            'pw.cmd plan key E; wait 1"',                                                               # 7
            "pw.cmd plan 'motion arm r --class Rock; motion report @r'",                                # 8
            "pw.cmd plan 'motion arm r --clas Rock'",                                                   # 9
            "pw.cmd plan 'parallel { @c1 [do IA_Move --ticks 3] | @c2 [key Q; wait 1] }'",              # 10
            "pw.cmd plan 'parallel { @c1 [do IA_Move --tiks 3] | @c2 [key Q] }'",                       # 11
            "plan 'key E; expect t1:bOpen=true within=2'",    # without the program, as in `shell`      # 12
            "plan 'jmp; wait 1'",                                                                       # 13
            "```",
            'Inline `plan "key F"`, then `plan "key F; shoot"` and `pw.cmd plan "wait 9"`.',            # 15
        ])
        self.assertEqual([number for number, _ in found], [3, 5, 6, 7, 9, 11, 13, 15, 15])
        for (number, reason), part in zip(found, ["invalid_step: step 2 'wiat'", "--tikcs", "missing quote",
                                                  "missing quote", "--clas", "expected do ACTION", "'jmp'",
                                                  "'shoot'", "wait_seconds_out_of_range"]):
            with self.subTest(line=number):
                self.assertIn(part, reason)

    def test_placeholders_and_ellipses_are_no_error(self):
        self.assertEqual(self.found([
            "```text",
            'pw.cmd --pid PID plan --watch WATCH "shape --check width>40; gesture --hold KEY --drag=2,0,5"',
            'pw.cmd plan --surface HANDLE --slot SLOT --delta MODE "key KEY --ticks TICKS; wait SECONDS"',
            "pw.cmd plan 'motion arm r --actor HANDLE --point POINT; follow @r --seconds SECONDS'",
            'pw.cmd plan "STEPS" --timeout SECONDS',
            'pw.cmd plan "key E; ACTIONS; wait 1"',
            "pw.cmd plan 'parallel { @c1 [do ACTION --ticks N] | @c2 [...] }'",
            'pw.cmd plan "…"',
            'pw.cmd plan "key E; …; read p1"',
            'pw.cmd plan "track …; shape"',
            'pw.cmd plan ... "key E"  # it\'s the usual one',
            "pw.cmd plan --validate",
            "```",
            "Use `pw.cmd plan` to send one, and `plan --client` for the old runner.",
        ]), [])

    def test_a_placeholder_does_not_hide_a_wrong_name_or_choice(self):
        found = self.found([
            '`pw.cmd plan "kye KEY"`',
            "`pw.cmd plan 'motion arm r --actor HANDLE --point capsule'`",
            '`pw.cmd plan "key E --bogus N"`',
        ])
        self.assertEqual([number for number, _ in found], [1, 2, 3])


class OutputTest(Tree):
    def test_one_line_per_problem_and_a_summary(self):
        self.write("docs/guide.md", "[x](gone.md) [web](https://example.com)\n`pw run`\n`plan 'wait 1'`\n")
        code, text = self.run_main()
        self.assertEqual(code, 1)
        self.assertEqual(text.splitlines(), [
            "docs/guide.md:1: missing file: docs/gone.md",
            "docs/guide.md:2: unknown command 'run'",
            "FAIL: 2 problems. Checked 2 documents, 2 links (1 to the web, not followed), 2 commands "
            "and 1 quoted plans.",
        ])

    def test_a_clean_tree_passes(self):
        self.write("docs/guide.md", "[x](other.md)\n`pw describe`\n")
        code, text = self.run_main()
        self.assertEqual((code, text.split(".")[0]), (0, "PASS"))

    def test_checking_nothing_is_said_and_fails(self):
        for allow in ("cli/\n", ALLOW):    # no public document, then documents with nothing to check
            self.write("tools/export-allow.txt", allow)
            code, text = self.run_main()
            self.assertEqual(code, 1)
            self.assertIn("nothing was checked", text)

    def test_a_tree_without_the_list_is_not_a_pass(self):
        (self.root / "tools/export-allow.txt").unlink()
        code, text = self.run_main()
        self.assertEqual(code, 1)
        self.assertIn("nothing was checked", text)


if __name__ == "__main__":
    unittest.main()
