# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""Find broken links and unknown PawnWire commands in the public documents.

    py -3 tools/check_docs.py [--all] [--root FOLDER]

Reads the tracked Markdown files that tools/export-allow.txt names, or with --all every tracked
Markdown file. Command, subcommand and option names come from the parser in cli/pw.py, so hidden
ones count. The steps of a quoted plan are checked by the CLI's own offline validation, also in a
`plan "..."` written without the program. Links are not searched in code, commands are not searched
in prose, and nothing goes online. Exit code 1: a problem, or nothing to check.
"""
import argparse
import contextlib
import html
import io
import posixpath
import re
import shlex
import subprocess
import sys
import unicodedata
from pathlib import Path
from unittest.mock import ANY
from urllib.parse import unquote

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))
from cli import peers, pw  # noqa: E402

DOCUMENT = re.compile(r"\.(md|markdown|txt|html?|pdf|docx?)$", re.I)      # as in Export-Public.ps1
QUOTE = re.compile(r"^[ \t]*(?:>[ \t]?)+")
FENCE = re.compile(r"^[ \t]*(?:>[ \t]?)*[ \t]*(`{3,}|~{3,})(.*)$")
# A code span may wrap, but never into a blank line, a list item, a heading or a table row.
SPAN = re.compile(r"(?<![`\\])(`+)(?!`)((?:(?!\n[ \t]*(?:\n|[-*+] |\d+\. |#{1,6} |\|)).)+?)(?<!`)\1(?!`)", re.S)
LINKS = (
    re.compile(r"""\]\(\s*(<[^<>\n]*>|(?:[^()\s]|\((?:[^()\s]|\([^()\s]*\))*\))*)(?:\s+(?:"[^"\n]*"|'[^'\n]*'))?\s*\)"""),
    re.compile(r"^ {0,3}\[[^\]^\n]+\]:[ \t]*(<[^<>\n]*>|\S+)", re.M),
    re.compile(r"""<(?:a|img|source)\b[^>]*?\b(?:href|src|srcset)\s*=\s*["']([^"']*)["']""", re.I),
    re.compile(r"<(https?://[^\s<>]+)>"),
)
LOCAL = re.compile(r"(?i)file:|[a-z]:[\\/]|/(?:[a-z]/|mnt/[a-z]/)?(?:users|home)/|~[\\/]")
PROGRAM = re.compile(r"""(?<![\w-])(?:
    (?: pw\.cmd | Plugins[\\/]PawnWire[\\/]CLI[\\/]pw
      | py(?:thon3?)?(?:\.exe)?(?:[ ]+-[\w.]+)*[ ]+
          (?:"[^"\n]*[\\/] | '[^'\n]*[\\/] | ["']?(?:[^\s"'`]*[\\/])?) pw\.py )
    | (?<![.\\/$])(?P<bare>pw)
    )(?![\w\\/-]|\.\w)""", re.X)
# An unquoted backtick ends a command: it closes a code span inside a Markdown code block.
WORD = re.compile(r"""(?:"[^"]*"?|'[^']*'?|<[^<>]*>|[^\s"';<>&`]|<)+|&&|[;<>&`]""")
# What may stand before a program that begins a command: a prompt, a call operator, its folder.
START = re.compile(r"""(?:^|[;&|])\s*(?:(?:PS[^>]*)?[$>]\s+)?(?:&\s*)?["']?(?:[^\s"';&|]*[\\/])?$""")
NAME = re.compile(r"[a-z][a-z0-9_-]*(?:\|[a-z][a-z0-9_-]*)*$")
ANYWHERE = ("--json", "--text", "--profile")      # pw.parse() takes these out before the parser
ELLIPSIS = re.compile(r"…|\.\.\.")
PLACEHOLDER = re.compile(r"\b[A-Z][A-Z_]+\b")        # HANDLE, PID, RUN_ID: checked as if it were 1
# All that still counts in a plan with a placeholder, where a value cannot be judged.
WORDING = re.compile(r"invalid_step(?!.* '1')|invalid choice: (?!'1')|unrecognized arguments|unknown motion step|in parallel lane")


def tracked(root):
    if (root / ".git").exists():
        listed = subprocess.run(["git", "-C", str(root), "ls-files", "-z"], capture_output=True, check=True)
        return [name for name in listed.stdout.decode("utf-8").split("\0") if name and (root / name).is_file()]
    found = (path.relative_to(root) for path in root.rglob("*") if path.is_file())
    return [path.as_posix() for path in found if not {".git", "__pycache__"} & set(path.parts)]


def public(root, names):
    """The names that tools/Export-Public.ps1 would copy."""
    lines = (root / "tools/export-allow.txt").read_text(encoding="utf-8-sig").splitlines()
    entries = [re.sub(r"\s+sha256=\S*$", "", line.strip()).replace("\\", "/") for line in lines]
    folders = tuple(e.lower() for e in entries if e.endswith("/") and not e.startswith("#"))
    return {n for n in names if n in entries or (
        n.lower().startswith(folders) and not DOCUMENT.search(n) and ".local." not in n.lower())}


def blank(match):
    return re.sub(r"[^\n]", " ", match[0])


def split(text):
    """(lines outside code blocks, [(line number, line inside a code block)])"""
    text = re.sub(r"\A---\n.*?\n---[ \t]*(?=\n)", blank, text, flags=re.S)     # front matter
    prose, code, fence = [], [], None
    for number, line in enumerate(text.split("\n"), 1):
        mark = FENCE.match(line)
        if fence:
            if mark and mark[1].startswith(fence) and not mark[2].strip():
                fence = None
            else:
                code.append((number, QUOTE.sub("", line)))
        elif mark and not (mark[1][0] == "`" and "`" in mark[2]):
            fence = mark[1]
        else:
            prose.append(line)
            continue
        prose.append("")
    return "\n".join(prose), code


def slug(title):
    """GitHub's anchor for a heading, before the number of a repeat."""
    spans = []
    title = SPAN.sub(lambda m: spans.append(m[2].strip()) or f"\0{len(spans) - 1}\0", title)
    title = re.sub(r"!\[[^\]]*\]\([^)]*\)|<[^<>]*>", "", title)
    title = re.sub(r"\[((?:[^\[\]]|\[[^\]]*\])*)\](?:\([^)]*\)|\[[^\]]*\])", r"\1", title)
    title = re.sub(r"(?<!\w)_{1,2}(?=\S)(.+?)(?<=\S)_{1,2}(?!\w)", r"\1", title)
    title = html.unescape(re.sub("\0(\\d+)\0", lambda m: spans[int(m[1])], title)).strip().lower()
    return "".join(c for c in title if c in " -_" or unicodedata.category(c)[0] in "LMN").replace(" ", "-")


def anchors(text):
    prose = re.sub(r"<!--.*?-->", blank, split(text)[0], flags=re.S)
    found, repeats, before = set(), {}, ""
    for line in prose.split("\n"):
        line = QUOTE.sub("", line)
        heading = re.match(r" {0,3}#{1,6}(?:[ \t]+|$)(.*?)(?:[ \t]+#+)?[ \t]*$", line)
        under = re.match(r" {0,3}(?:=+|-{2,})\s*$", line) and re.match(r"(?![ \t]*(?:[#|*+-]|\d+\. |$))", before)
        if heading or under:
            base = name = slug(heading[1] if heading else before)
            while name in repeats:
                repeats[base] += 1
                name = f"{base}-{repeats[base]}"
            repeats[name] = 0
            found.add(name)
        before = line
    return found | set(re.findall(r"""<[^<>]*?\s(?:id|name)\s*=\s*["']([^"']+)["']""", prose))


def words(rest):
    """The arguments that follow a program name, up to the end of that command."""
    if rest[:1] in ('"', "'"):
        rest = rest[1:]
    found = []
    for word in WORD.findall(rest):
        if word in (";", "<", ">", "&", "&&", "|", "||", "`") or word.startswith("#"):
            break
        found.append(word)
    return found


def option(parser, name):
    known = parser._option_string_actions
    if name in known:
        return known[name]
    if parser.allow_abbrev and name.startswith("--"):
        hits = {action for full, action in known.items() if full.startswith(name)}
        return hits.pop() if len(hits) == 1 else None


def command(args, starts=True):
    """(what is wrong, whether any name was looked up)"""
    parser, path, position, looked, at, faults = pw._parser(), [], 0, False, 0, []
    while at < len(args) and args[at] != "--":
        word, bracket = args[at].strip("[]"), args[at].startswith("[")
        at += 1
        here = " ".join(path)
        if word.startswith("-") and not re.match(r"-\.?\d", word):
            name, equals, _ = word.partition("=")
            if name in ANYWHERE or name in ("--option", "--options"):
                continue
            action = option(parser, name)
            if action is None:
                if re.match(r"--?[A-Za-z][\w-]*$", name):
                    faults.append(f"unknown option '{name}' of '{here or 'pw'}'")
                    looked = True
                    at += not equals and at < len(args) and not args[at].startswith("-")     # its value
                continue
            looked = True
            wanted = 0 if equals or action.nargs == 0 else len(args) if action.nargs in ("+", "*") else 1
            while wanted and at < len(args) and not args[at].lstrip("[").startswith("--"):
                at, wanted = at + 1, wanted - 1
            continue
        slots = [a for a in parser._actions if not a.option_strings]
        slot = slots[position] if position < len(slots) else None
        word = word.rstrip(".,:)\"'")
        choosing = isinstance(slot, argparse._SubParsersAction)
        if bracket or not NAME.match(word):      # a placeholder or a value
            if choosing:
                break
            position += bool(word) and not bracket and slot is not None and slot.nargs not in ("+", "*")
            continue
        if slot is None:
            if not starts:
                break       # words after a command in the middle of a sentence are the sentence
            return faults + [f"unexpected argument '{word}' after '{here}'"], True
        if slot.choices is not None:
            looked = True
            wrong = [w for w in word.split("|") if w not in slot.choices]
            if wrong:
                kind = f"subcommand '{wrong[0]}' of '{here}'" if path else f"command '{wrong[0]}'"
                faults.append("unknown " + kind)
                if choosing:
                    break
        if choosing:
            path.append(word.split("|")[0])
            parser, position = slot.choices[path[-1]], 0
        elif slot.nargs not in ("+", "*"):
            position += 1
    return faults, looked


def plan_fault(args):
    """What the CLI's own offline validation says against the steps of a quoted plan, or None."""
    args = [a for a in args if a not in ("...", "…")]
    if not any(a[0] in "\"'" for a in args):
        return None
    loose = any(ELLIPSIS.search(a) or PLACEHOLDER.search(a) for a in args)
    args = [a[1:-1] if a[0] in "\"'" else a.strip("[]") for a in args]
    said = io.StringIO()
    try:
        with contextlib.redirect_stderr(said):
            plan = pw.parse(["plan", "--validate", *[PLACEHOLDER.sub("1", a) for a in args]])
            if plan.steps.strip().startswith("parallel "):      # `--validate` refuses these
                for lane in peers.parallel(plan.steps, plan.timeout)["phases"][0]["parallel"]:
                    seat = dict(seat=lane["peer"], actions=[dict(name=ANY, handle="")])    # any action
                    for step in lane["steps"]:
                        if not ELLIPSIS.search(step):
                            peers.lane(seat, step)
            else:
                plan.steps = ";".join(s for s in plan.steps.split(";") if not ELLIPSIS.search(s))
                if plan.steps.strip():
                    pw._run_plan(None, plan)       # returns before it would talk to Unreal
    except (Exception, SystemExit) as error:
        lines = said.getvalue().strip().splitlines()
        reason = lines[-1].split("error: ")[-1] if lines else str(error)
        return None if loose and not WORDING.search(reason) else f"plan refused: {reason}"


def calls(line):
    """(arguments, whether it begins the line, the text they came from) of every call in one line of code."""
    if re.match(r"\s*plan\s", line) and re.search(r"""["']""", line):     # without the program, as in `shell`
        yield words(line), True, line
    for match in PROGRAM.finditer(line):
        before = line[:match.start()]
        # In a comment a bare `pw` is a word of a sentence, unless the comment starts with it.
        if match["bare"] and re.search(r"(?:^|\s)#", before) and not re.search(r"#\s*$", before):
            continue
        yield words(line[match.end():]), bool(START.search(before)), line[match.end():]


def code_lines(text):
    """(line number, code) for code blocks, with continued lines joined, and for code spans."""
    prose, block = split(text)
    held = None
    for number, line in block:
        number, line = (held[0], f"{held[1]} {line}") if held else (number, line)
        held = (number, line.rstrip()[:-1]) if re.search(r"[ \t][`\\^][ \t]*$", line) else None
        if not held:
            yield number, line
    if held:
        yield held
    for span in SPAN.finditer(prose):
        yield prose.count("\n", 0, span.start()) + 1, " ".join(span[2].split()).replace("\\|", "|")


def links(text):
    """(line number, target) of every link outside code."""
    prose = re.sub(r"<!--.*?-->", blank, SPAN.sub(blank, split(text)[0]), flags=re.S)
    for pattern in LINKS:
        for match in pattern.finditer(prose):
            yield prose.count("\n", 0, match.start(1)) + 1, match[1].strip("<>")


def check(root, every=False):
    """([(file, line, reason)], counts) for one tree."""
    root = Path(root)
    names = tracked(root)
    shown = public(root, names)
    folders = lambda files: {"."} | set(files) | {f[:i] for f in files for i, c in enumerate(f) if c == "/"}
    exists, visible, headings = folders(names), folders(shown), {}
    read = lambda name: (root / name).read_text(encoding="utf-8-sig", errors="replace").replace("\r\n", "\n")
    documents = sorted(n for n in (names if every else shown) if n.lower().endswith((".md", ".markdown")))
    problems, counts = [], dict(documents=len(documents), links=0, web=0, commands=0, plans=0)
    for source in documents:
        text = read(source)
        for number, target in links(text):
            counts["links"] += 1
            if LOCAL.match(target):
                problems.append((source, number, f"link to a path on one machine: {target}"))
                continue
            if re.match(r"[A-Za-z][A-Za-z0-9+.-]+:|//", target):
                counts["web"] += 1
                continue
            path, _, fragment = target.partition("#")
            path = unquote(path.partition("?")[0])
            start = "" if path.startswith("/") else posixpath.dirname(source)
            name = posixpath.normpath(posixpath.join(start, path.lstrip("/"))) if path else source
            if name not in exists:
                problems.append((source, number, f"missing file: {name}"))
            elif source in shown and name not in visible:
                problems.append((source, number, f"not public: {name}"))
            elif fragment and name.lower().endswith((".md", ".markdown")) and not re.fullmatch(r"L\d+(-L\d+)?", fragment):
                if name not in headings:
                    headings[name] = anchors(read(name))
                if unquote(fragment) not in headings[name]:
                    problems.append((source, number, f"missing heading: #{fragment} in {name}"))
        for number, line in code_lines(text):
            for args, starts, rest in calls(line):
                faults, looked = command(args, starts)
                counts["commands"] += looked
                if "plan" in args:
                    at = args.index("plan") + 1
                    try:        # a command that begins its line owns the rest of it, a stray quote included
                        shlex.split(rest[rest.find("plan"):] if starts else " ".join(args), comments=True)
                    except ValueError:
                        faults.append("missing quote in a plan")
                    else:
                        counts["plans"] += any(a[0] in "\"'" for a in args[at:])
                        # With an unknown option already reported, the steps cannot be told apart.
                        fault = None if faults else plan_fault(args[at:])
                        faults += [fault] if fault else []
                problems += [(source, number, fault) for fault in faults]
    return sorted(set(problems)), counts


def main(argv=None):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    options = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    options.add_argument("--all", action="store_true", help="read every tracked Markdown file")
    options.add_argument("--root", type=Path, default=HERE, help="the tree to check (default: this one)")
    args = options.parse_args(argv)
    try:
        problems, counts = check(args.root, args.all)
    except (OSError, subprocess.CalledProcessError) as error:
        print(f"ERROR: nothing was checked: {error}")
        return 1
    for name, line, reason in problems:
        print(f"{name}:{line}: {reason}")
    seen = (f"{counts['documents']} documents, {counts['links']} links ({counts['web']} to the web, "
            f"not followed), {counts['commands']} commands and {counts['plans']} quoted plans")
    if not counts["links"] + counts["commands"]:
        print(f"ERROR: nothing was checked: {seen}.")
        return 1
    print(f"FAIL: {len(problems)} problems. Checked {seen}." if problems else f"PASS. Checked {seen}.")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
