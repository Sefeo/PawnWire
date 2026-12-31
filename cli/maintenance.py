# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""Passive contract checks and offline, project-relative impact analysis."""
import json
import os
import re
import shlex
from pathlib import Path, PurePosixPath
from fnmatch import fnmatchcase
from functools import lru_cache

if __package__:
    from . import scenarios
else:
    import scenarios


def register(sub):
    catalog = sub.add_parser("adapters")
    modes = catalog.add_mutually_exclusive_group()
    modes.add_argument("--docs", action="store_true", help="read the selected editor project's generated capability index")
    modes.add_argument("--reference", action="store_true", help="create generated .pawnwire/adapter.md under the working directory")
    modes.add_argument("--check", action="store_true", help="compare with generated .pawnwire/adapter.md or --baseline JSON")
    modes.add_argument("--snapshot", type=Path, help="create a new JSON baseline")
    catalog.add_argument("--baseline", type=Path)
    adapter = sub.add_parser("adapter").add_subparsers(dest="mode", required=True)
    for op in ("read", "wait"):
        p = adapter.add_parser(op)
        if op=="read":
            p.add_argument("--peer")
        p.add_argument("name")
        p.add_argument("fields", nargs="*")
        if op=="wait":
            p.add_argument("--timeout", type=float, help="seconds in a plan before the step gives up, 10 unless set")
    verify = adapter.add_parser("verify")
    verify.add_argument("names", nargs="+")
    verify.add_argument("--args", type=json.loads, default={}, help="JSON object keyed by fact name")
    impact = adapter.add_parser("impact")
    impact.add_argument("--root", type=Path, default=Path.cwd())
    impact.add_argument("--audit", action="store_true", help="also check for unmatched source globs")
    selectors = impact.add_mutually_exclusive_group()
    selectors.add_argument("--changed", nargs="+")
    selectors.add_argument("--capability", nargs="+", help="find consumers of named capabilities")
    selectors.add_argument("--since", help="Git revision, defaults to HEAD")


def project_docs(location, catalog, reference):
    """Read only the bounded capability index beside a local project descriptor."""
    if location.get("status") != "ok":
        return location
    if catalog.get("status") != "ok":
        return catalog
    project = location.get("project")
    descriptor = Path(location.get("project_file", ""))
    if (not descriptor.is_absolute() or descriptor.drive.startswith("\\\\")
            or descriptor.suffix.lower() != ".uproject" or descriptor.stem != project
            or not descriptor.is_file()):
        raise ValueError("invalid local project descriptor from editor")
    root = descriptor.resolve(strict=True).parent
    result = dict(status="ok", project=project, root=str(root))
    path = root / ".pawnwire" / "adapter.md"
    row = result["schema"] = dict(path=str(path))
    if path.resolve() != path:
        row["status"] = "redirected"
    elif not path.is_file():
        row["status"] = "missing"
        result["hint"] = "From this project root, use adapters --reference to create the capability index."
    else:
        with path.open("rb") as stream:
            data = stream.read(65537)
        if len(data) > 65536:
            row["status"] = "too_large"
            return result
        try:
            body = data.decode("utf-8-sig").replace("\r\n", "\n")
        except UnicodeDecodeError:
            row["status"] = "invalid_utf8"
            return result
        row.update(text=body, status="current" if body == reference(catalog) else "drift")
    return result


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def signature(row):
    item = {key: row[key] for key in ("kind", "version", "watch", "query")}
    for key in ("args", "fields"):
        item[key] = sorted(filter(None, row.get(key, "").split(",")))
    item["meaning"] = " ".join(row["meaning"].split())
    for key in ("mapping", "binding", "subject", "capture", "multiplayer"):
        if key in row:
            item[key] = row[key]
    return item


# What a healthy describe can answer. Multiplayer PIE always answers ok. A single-player host
# without a usable world names the reason, and still lists its reports.
DESCRIBED = ("ok", "no_play_world", "requires_single_player", "requires_one_local_player", "no_viewport")


def report_signatures(state):
    """Actor reports by name, or None when the host sends no list (multiplayer PIE, older plugins)."""
    rows = state.get("report_descriptors")
    if rows is None:
        return None
    return {row["name"]: {key: row[key] for key in ("kind", "access", "actor_class", "capture") if key in row}
            for row in rows}


def differences(before, after, **labels):
    for name in sorted(before.keys() | after.keys()):
        if name not in before or name not in after:
            yield dict(name=name, change="added" if name in after else "removed", **labels)
            continue
        a, b = before[name], after[name]
        for key in sorted(a.keys() | b.keys()):
            if a.get(key) != b.get(key):
                yield dict(name=name, change=key if key in ("meaning","binding","mapping") else "signature",
                           field=key, before=a.get(key), after=b.get(key), **labels)


def compare(catalog, args, call):
    if catalog["status"] != "ok":
        return catalog
    live, changes = {}, []
    for row in catalog.get("adapters", []):
        name = row["name"]
        if "query" not in row:
            raise ValueError("detailed query metadata missing, rebuild PawnWire")
        if row["status"] != "ok":
            changes.append(dict(name=name, change="availability", status=row["status"]))
        live[name] = signature(row)
    issues = catalog.get("adapter_errors", [])
    state = call("describe")
    if state.get("status") not in DESCRIBED:
        return state  # Unknown is not the same as no reports.
    reports = report_signatures(state)
    coverage, unchecked = {}, False
    if args.snapshot:
        if not changes and not issues:
            data = dict(version=1, capabilities=live)
            if reports is None:
                coverage = dict(reports="not_covered", reports_reason="this host sends no report list")
            else:
                data["reports"] = reports
                coverage = dict(reports="recorded", report_count=len(reports))
            with args.snapshot.open("x", encoding="utf8") as out:
                json.dump(data, out, indent=2, sort_keys=True)
                out.write("\n")
            return dict(status="ok", snapshot=str(args.snapshot), count=len(live), **coverage)
    else:
        saved = read_json(args.baseline)
        if (saved["version"] != 1 or not isinstance(saved["capabilities"], dict)
                or not isinstance(saved.get("reports", {}), dict)):
            raise ValueError("invalid baseline")
        # A baseline from before the catalog listed these two says nothing about them.
        for name, old in saved["capabilities"].items():
            for key in ("capture", "multiplayer"):
                if isinstance(old, dict) and key not in old:
                    live.get(name, {}).pop(key, None)
        changes.extend(differences(saved["capabilities"], live))
        if "reports" not in saved:
            coverage = dict(reports="not_covered", reports_reason="the baseline records none")
        elif reports is None:
            coverage = dict(reports="not_covered", reports_reason="this host sends no report list")
            unchecked = bool(saved["reports"])
        else:
            coverage = dict(reports="compared")
            changes.extend(differences(saved["reports"], reports, surface="report"))
    status = "adapter_drift" if changes or issues else "unverified" if unchecked else "ok"
    return dict(status=status, changes=changes, errors=issues, **coverage)


def verify(call, args):
    if not isinstance(args.args, dict) or set(args.args).difference(args.names) or any(
            not isinstance(obj, dict) for obj in args.args.values()):
        raise ValueError("--args needs objects keyed by requested names")
    catalog = call("adapters")
    if catalog["status"] != "ok":
        return catalog
    rows = {r["name"]: r for r in catalog.get("adapters", [])}
    results = {}
    for name in dict.fromkeys(args.names):
        row = rows.get(name, {})
        status = row.get("status", "missing")
        if status == "ok":
            if row["kind"] == "action":
                status = "mapped"
            elif row["kind"] == "event" or row.get("query") is False:
                status = "needs_case"
            elif "query" not in row:
                status = "unknown_query_support"
            elif row.get("args") and name not in args.args:
                status = "needs_arguments"
            else:
                reply = call("adapter", name=name, mode="read", args=args.args.get(name, {}))
                status = reply["status"]
                if status == "probe_unavailable":
                    status = reply.get("reason", status)
        results[name] = status
    ok = not catalog.get("adapter_errors") and all(v in ("ok", "mapped") for v in results.values())
    return dict(status="ok" if ok else "unverified", results=results, errors=catalog.get("adapter_errors", []))


def state_name(path):
    """A state path as a source group lists it, without the machine and player it is read from."""
    path = re.sub(r"^@(?:s|c[0-9]+)/", "", path.strip(), flags=re.I)
    return re.sub(r"^(pawn|ps)\(@c[0-9]+\)", r"\1", path, flags=re.I)


def capability_name(name):
    """A name that a case reads. A state path loses its machine and player, others stay."""
    return state_name(name) if scenarios.is_path(name) else name


def match_key(name):
    """What two names are compared by. Unreal ignores letter case in every part of a state path,
    so machine, player and case are dropped there. Adapter and report names are exact."""
    return state_name(name).casefold() if scenarios.is_path(name) else name


# What a state path can start with: ResolveWorldSubject in StatePath.cpp, or a live handle.
SUBJECT = re.compile(r"pawn|pc|ps|gs|gm|gi|actor\([^)]*\)|[tw][0-9a-f]{8}-[0-9]+", re.I)


def covers(listed, used):
    """By matching keys. A listed state path also covers what is read inside it: ps:Items covers
    ps:Items[0].Count and ps:Items.num, never ps:ItemsMax. A listed subject covers its paths and its
    components' paths."""
    if used == listed:
        return True
    if scenarios.is_path(listed):
        return used.startswith((listed+".", listed+"["))
    # A listed object. It may also be an adapter's exact name, which the line above has matched.
    subject = state_name(listed)
    return (bool(SUBJECT.fullmatch(subject)) and scenarios.is_path(used)
            and used.startswith(tuple(subject.casefold()+mark for mark in ":#/")))


def read_path(expression):
    """The name a path or a condition on it reads: ps:Score for both ps:Score and ps:Score=1."""
    condition = scenarios.path_condition(expression)
    return state_name(condition["path"] if condition else expression)


def option_values(words, *flags):
    for i, word in enumerate(words):
        flag, equals, value = word.partition("=")
        if flag in flags and (equals or i+1 < len(words)):
            yield value if equals else words[i+1]


def multiplayer(doc):
    return type(doc.get("version")) is int and doc["version"] == 2


def case_variants(doc):
    if multiplayer(doc):
        return {"main": {}}
    variants = doc.get("variants", {"main": {}})
    if not isinstance(variants, dict) or not variants:
        raise ValueError("expected named variants")
    return variants


def peer_dependencies(doc):
    """What a multiplayer case reads: observed events, state checks and lane waits."""
    def objects(value):
        if not isinstance(value, list) or not all(isinstance(item, dict) for item in value):
            raise ValueError("expected a list of objects")
        return value

    names = {item["event"] for item in objects(doc.get("observe", [])) if "event" in item}
    names.update(read_path(check["path"]) for check in objects(doc.get("checks", [])) if "path" in check)
    for phase in objects(doc["phases"]):
        for lane in objects(phase["parallel"]):
            if not isinstance(lane["steps"], list):
                raise ValueError("expected a list of lane steps")
            for step in lane["steps"]:
                wait = re.fullmatch(r"\s*until\s+(.+?)(?:\s+within=[0-9.]+)?\s*", step, re.S)
                if wait:
                    names.add(read_path(wait[1].strip("\"'")))
    return names


def dependencies(doc, variant):
    if multiplayer(doc):
        return peer_dependencies(doc)
    program, checks = scenarios.expand(doc, variant)
    names = {n for n in doc.get("requires", []) if "." in n}
    if "start" in doc:
        names.update(doc["start"]["contracts"])
    for cmd in program:
        words = shlex.split(cmd)
        op = words[0]
        if op in ("bind", "adapter"):
            if len(words) < 3:
                raise ValueError("missing capability in " + cmd)
            names.add(capability_name(words[2]))
        elif op in ("if_fact", "expect", "sample", "do"):
            if len(words) < 2:
                raise ValueError("missing operand in " + cmd)
            if op == "expect" and scenarios.is_path(words[1]):
                names.add(read_path(" ".join(w for w in words[1:] if not w.startswith("within="))))
            elif op == "sample" and all(map(scenarios.is_path, words[1:])):
                names.update(map(state_name, words[1:]))
            elif op != "do" or words[1].startswith("@"):
                names.add(words[1].removeprefix("@"))
        elif op == "state":
            names.update(state_name(w) for w in words[1:] if scenarios.is_path(w))
        elif op in ("observe", "discover"):
            names.update(option_values(words, "--report"))
        waits = list(option_values(words, "--until", "--field"))
        if op == "until" and len(words) > 1 and not words[1].startswith("-"):
            waits.append(words[1])
        names.update(read_path(w) for w in waits if scenarios.is_path(w))
    for key, _, value in checks:
        for ref in [key] + ([value[1:]] if isinstance(value, str) and value.startswith("$") else []):
            name = ref.rpartition(".")[0]
            if "." in name:
                names.add(name)
    return names


def git(root, *args):
    import subprocess
    # Only from PATH: Windows looks in the current folder first, and that can be a downloaded project. Such a project can
    # also bring a repository whose configuration names a program for Git to start.
    places = (Path(place, "git.exe") for place in os.environ.get("PATH", "").split(os.pathsep) if os.path.isabs(place))
    program = next((str(p) for p in places if p.is_file()), None) if os.name == "nt" else "git"
    if not program:
        raise ValueError("git_missing: Git is not on PATH")
    result = subprocess.run([program, "-c", "core.fsmonitor=false", *args], cwd=root, capture_output=True)
    if result.returncode:
        raise ValueError(result.stderr.decode(errors="replace").strip() or "Git failed")
    return result.stdout.decode("utf8")


def relative(path):
    path = str(path).replace("\\", "/")
    if ":" in path or path.startswith("/") or ".." in Path(path).parts or not path.strip():
        raise ValueError("expected a project-relative path")
    return PurePosixPath(path).as_posix()


def matches(path, pattern):
    # Match complete segments. ** may also match zero directories.
    parts = pattern.casefold().split("/")
    segments = path.casefold().split("/")

    @lru_cache(None)
    def match(i, j):
        if i == len(parts):
            return j == len(segments)
        if parts[i] == "**":
            return match(i+1, j) or (j < len(segments) and match(i, j+1))
        return j < len(segments) and fnmatchcase(segments[j], parts[i]) and match(i+1, j+1)

    return match(0, 0)


def prior_json(root, revision, path):
    prefix = git(root, "rev-parse", "--show-prefix").rstrip("\r\n")
    if git(root, "ls-tree", "--name-only", revision, "--", ":(literal)"+path):
        return json.loads(git(root, "show", revision+":"+prefix+path).removeprefix("\ufeff"))
    return None


def effective_case(doc, variant):
    if multiplayer(doc):
        return doc
    steps, checks = scenarios.expand(doc, variant)
    common = {k: v for k, v in doc.items() if k not in ("steps", "checks", "variants")}
    return common, steps, checks


def impact(args):
    root = args.root.resolve(strict=True)
    config = root / ".pawnwire/maintenance.json"
    cfg = read_json(config) if config.is_file() else {"version": 1}
    if cfg["version"] != 1:
        raise ValueError("unknown maintenance configuration version")
    revision = None
    if args.changed:
        paths = {relative(p) for p in args.changed}
    elif args.capability or (args.audit and not args.since):
        paths = set()
    else:
        revision = git(root, "rev-parse", "--verify", "--end-of-options", (args.since or "HEAD")+"^{commit}").strip()
        diff = git(root, "diff", "--no-renames", "--relative", "--name-only", "-z", revision, "--", ".")
        extra = git(root, "ls-files", "--others", "--exclude-standard", "-z", "--", ".")
        paths = {relative(p) for p in (diff+extra).split("\0") if p}
    written = {}  # Matching key to the name as first written, which is what the answer shows.

    def listed(name):
        key = match_key(name)
        written.setdefault(key, name)
        return key

    reasons = {listed(name): ["requested"] for name in args.capability or []}
    unknown, selected = set(), set()
    rules, previous = [], {}
    for group in cfg.get("sources", []):
        if not all(isinstance(group[k], list) and group[k] and all(isinstance(x,str) and x for x in group[k])
                   for k in ("paths", "capabilities")):
            raise ValueError("invalid source group")
        for pattern in group["paths"]:
            pattern = relative(pattern)
            if any("**" in part and part != "**" for part in pattern.split("/")):
                raise ValueError("use ** as a complete directory segment")
            rules.append((pattern, [listed(c) for c in group["capabilities"]]))
    for path in sorted(paths):
        if path.casefold() == ".pawnwire/gameplay.md":
            continue  # Ignore legacy notes even with broad source globs.
        names = {name for pattern, caps in rules if matches(path, pattern) for name in caps}
        file = root/path
        if matches(path, ".pawnwire/adapters/*.json"):
            try:
                if file.is_file():
                    names.add(listed(read_json(file)["name"]))
                if revision:
                    old = prior_json(root, revision, path)
                    if old:
                        names.add(listed(old["name"]))
                elif not file.is_file():
                    unknown.add(path)
            except Exception:  # One broken binding must not stop the analysis.
                unknown.add(path+" unreadable")
        if path.endswith(".pw.json"):
            unknown.add(path)  # removed below for cases in the configured suite
            if revision:
                try:
                    old = prior_json(root, revision, path)
                    before = {} if old is None else case_variants(old)
                except Exception:
                    old, before = None, {}
                    unknown.add(path+" prior revision unreadable")
                if old is not None:
                    previous[path] = old
                    try:
                        current = case_variants(scenarios.load_case(file)) if file.is_file() else {}
                    except Exception:
                        current = before  # The case scan below reports the unreadable file.
                    unknown.update(path+"#"+v+" removed" for v in before if v not in current)
        elif not names and (file.suffix.lower() in (".cpp",".h",".hpp",".inl",".uasset",".umap",".ini",".uplugin",".uproject")
                            or file == config):
            unknown.add(path)
        for name in sorted(names):
            reasons.setdefault(name, []).append(path)
    dirs = cfg.get("case_dirs", [".pawnwire/cases"])
    if not isinstance(dirs, list):
        raise ValueError("case_dirs must be a list")
    if not args.audit and not reasons and not any(p.endswith(".pw.json") for p in paths):
        return dict(status="ok", capabilities=[], cases=[], reasons={}, uncovered=[], unknown=sorted(unknown))
    covered = set()
    for directory in dirs:
        folder = root / relative(directory)
        if not folder.is_dir():
            if "case_dirs" in cfg:
                unknown.add(str(directory))
            continue
        for file in folder.rglob("*.pw.json"):
            path = file.relative_to(root).as_posix()
            unknown.discard(path)
            # One unreadable case or variant is reported and the others are still checked.
            try:
                doc = scenarios.load_case(file)
                variants = case_variants(doc)
            except Exception as exc:
                unknown.add(path+" unreadable: "+str(getattr(exc, "strerror", None) or exc)[:120])
                continue
            for variant in variants:
                try:
                    used = set(map(match_key, dependencies(doc, variant)))
                except Exception as exc:
                    unknown.add(path+"#"+variant+" unreadable: "+str(exc)[:120])
                    continue
                hit = {name for name in reasons if any(covers(name, read) for read in used)}
                covered.update(hit)
                changed = path in paths
                old = previous.get(path)
                if old is not None:
                    try:
                        if variant in case_variants(old):
                            changed = effective_case(old, variant) != effective_case(doc, variant)
                    except Exception:
                        pass  # The prior case cannot be compared, so the changed file selects it.
                if changed or hit:
                    selected.add(path+"#"+variant)
    if args.audit:
        for pattern, _ in rules:
            if not any(p.is_file() for p in root.glob(pattern + ("/*" if pattern.endswith("/**") else ""))):
                unknown.add(pattern)
    return dict(status="ok", capabilities=sorted(written[k] for k in reasons), cases=sorted(selected),
                reasons={written[k]: v for k, v in reasons.items()},
                uncovered=sorted(written[k] for k in set(reasons)-covered), unknown=sorted(unknown))
