# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""What the release rehearsal judges: answers, files, receipts, logs and clips. Nothing here starts a program.

Each judge returns a list of problems, and an empty list is a pass.
"""
import getpass
import hashlib
import json
from pathlib import Path
import re

from cli import installer

CACHES = ("Intermediate", "Saved", "DerivedDataCache")      # Unreal writes these on its own


def file_hash(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def snapshot(folder):
    """{path: hash} of every file below `folder`, and {path: None} of every folder."""
    folder = Path(folder)
    return {p.relative_to(folder).as_posix(): file_hash(p) if p.is_file() else None
            for p in folder.rglob("*")}


def is_build(name):
    """A place that Unreal, a build or Python writes."""
    parts = name.split("/")
    return (parts[0] in ("Binaries", *CACHES) or "__pycache__" in parts
            or parts[0] == "Plugins" and len(parts) > 2 and parts[2] in ("Binaries", "Intermediate"))


def differences(before, now):
    return sorted(n for n in {*before, *now} if (n in before) != (n in now) or before.get(n) != now.get(n))


def answer(code, said, status, **wanted):
    """An installer's JSON answer. `wanted` are members it must have, such as modules="bridge"."""
    if said is None:
        return [f"no JSON answer, exit code {code}"]
    bad = []
    expected_code = 0 if status in ("planned", "installed", "updated", "rebuilt", "removed") else 1
    if code != expected_code:
        bad.append(f"exit code {code}, expected {expected_code}")
    for key, value in {"status": status, **wanted}.items():
        found = said.get("previous", {}).get("modules") if key == "previous" else said.get(key)
        if found != value:
            bad.append(f"answer says {key}={found!r}, expected {value!r}" +
                       (f": {said.get('message') or said.get('reason')}" if key == "status" else ""))
    return bad


def content_tree(project):
    """Snapshot Content around each editor launch without following junctions."""
    project = Path(project)
    pending, result = [project / "Content"], {}
    while pending:
        path = pending.pop()
        name = path.relative_to(project).as_posix()
        if installer.linked(path) or path.is_symlink():
            raise ValueError(f"linked content path: {name}")
        if path.is_dir():
            result[name] = None
            pending.extend(path.iterdir())
        elif path.exists():
            result[name] = hashlib.sha256(path.read_bytes()).hexdigest()
    return result


def collection_dirs(before, after):
    """Only new collection directories for this account, never files or other changes."""
    user = "Content/Developers/" + getpass.getuser()
    allowed = {"Content/Collections", "Content/Developers", user, user + "/Collections"}
    created = set(differences(before, after))
    for name in sorted(created):
        if name in before or name not in allowed or after[name] is not None:
            raise ValueError(f"unexpected editor change: {name}")
    return created


def uninstalled(before, now, kept=(), editor_dirs=()):
    """(problems, what Unreal or a build wrote) of a project after an uninstall. `before` is from before the first install.
    `kept` are new folders that the installer is meant to leave."""
    bad, written = [], []
    for name in differences(before, now):
        if name in before:
            if name.split("/")[0] in CACHES:
                written.append(name)
            else:
                bad.append(("the user's file is gone: " if name not in now else "the user's file is changed: ") + name)
        elif is_build(name) or (name in editor_dirs and now[name] is None):
            written.append(name)
        elif not any(name == k or name.startswith(k + "/") for k in kept):
            bad.append(f"left in the project: {name}")
    return bad, written


def project_entry(before, now, installed):
    """The .uproject, as text, is the one from before plus PawnWire's own entry, or the same without the plugin."""
    try:
        was, is_now = json.loads(before), json.loads(now)
        mine = [p for p in is_now.get("Plugins", []) if p.get("Name") == "PawnWire"]
        others = [p for p in is_now.get("Plugins", []) if p.get("Name") != "PawnWire"]
    except (ValueError, AttributeError):
        return ["the .uproject cannot be read"]
    bad = []
    if mine != ([installer.ENTRY] if installed else []):
        bad.append(f"the .uproject's PawnWire entry is {mine}")
    if {**is_now, "Plugins": others} != {**was, "Plugins": was.get("Plugins", [])}:
        bad.append("the .uproject changed beyond PawnWire's entry")
    return bad


def user_files(before, now, installed, record, kept=(), editor_dirs=()):
    """(problems) while PawnWire is installed: the user's files are untouched and every new file is the install's own."""
    bad = [f"the user's file {'is gone' if n not in now else 'changed'}: {n}" for n in before
           if before[n] is not None and before[n] != now.get(n) and not n.endswith(".uproject") and n.split("/")[0] not in CACHES]
    own = {*record, installer.MANIFEST, installer.LOCAL} if installed else set()
    folders = set(installer.parents(own))
    bad += [f"written but not in the install record: {n}" for n in now
            if n not in before and n not in own and n not in folders and not is_build(n)
            and not (n in editor_dirs and now[n] is None)
            and not any(n == k or n.startswith(k + "/") for k in kept)]
    return sorted(bad)


# The installed files against the wheel that should have written them ------------------------------

def source_of(name, record):
    """The wheel member an installed file comes from, or None for a file the installer makes."""
    example = record.get("example")
    modules = record.get("modules")
    if name.startswith(installer.CLI + "/"):
        rest = name[len(installer.CLI) + 1:]
        if rest == "pw":
            return "install/pw.sh"
        if rest == "cli/pw.py" and modules == "reader":
            return "cli/clips.py"
        return rest if rest.startswith(("cli/", "skills/")) else None
    if name == installer.PLUGIN + "/LICENSE":
        return "LICENSE"
    if name.startswith((installer.PLUGIN + "/Source/", installer.PLUGIN + "/Resources/")):
        return "PawnWire/" + name[len(installer.PLUGIN) + 1:]
    for place in record.get("skills", []):
        if name.startswith(place + "/"):
            return "skills/" + name[len(place) + 1:]
    if example:
        source, destination = installer.EXAMPLES[example]
        if name.startswith(destination + "/"):
            return f"examples/{example}/{source}/{name[len(destination) + 1:]}"
        if name.startswith(installer.CASES + "/"):
            return f"examples/{example}/{name[len(installer.CASES) + 1:]}"
    return None


def wanted_files(members, record):
    """Every file the wheel has for these choices, by its installed name."""
    modules, example = record.get("modules"), record.get("example")
    reader = modules == "reader"
    wanted = {f"{installer.PLUGIN}/LICENSE": "LICENSE", f"{installer.CLI}/pw": "install/pw.sh"}
    if reader:
        wanted[f"{installer.CLI}/cli/pw.py"] = "cli/clips.py"
    guides = record.get("skills", []) + ([] if reader else [installer.CLI + "/skills"])
    for member in members:
        parts = member.split("/")
        if not reader and parts[0] == "cli":
            wanted[f"{installer.CLI}/{member}"] = member
        if not reader and (member.startswith("PawnWire/Resources/") or
                           member.startswith("PawnWire/Source/") and parts[2] in installer.MODULES[modules]):
            wanted[f"{installer.PLUGIN}/{member[len('PawnWire/'):]}"] = member
        if parts[0] == "skills":
            wanted.update({f"{place}/{'/'.join(parts[1:])}": member for place in guides})
        if example and parts[:2] == ["examples", example]:
            if len(parts) > 3 and parts[2] == installer.EXAMPLES[example][0]:
                wanted[f"{installer.EXAMPLES[example][1]}/{'/'.join(parts[3:])}"] = member
            elif len(parts) == 3 and parts[2].endswith(".pw.json"):
                wanted[f"{installer.CASES}/{parts[2]}"] = member
    return wanted


def installed_as(data, member):
    return installer.digest(installer.installed_skill(data) if member.startswith("skills/") else data)


def record_matches(record, members):
    """An install record against the wheel: the same files, with the same content."""
    bad, recorded = [], record.get("files", {})
    for name, mark in recorded.items():
        member = source_of(name, record)
        if member and member not in members:
            bad.append(f"not in the wheel: {name}")
        elif member and mark != installed_as(members[member], member):
            bad.append(f"differs from the wheel: {name}")
    return bad + [f"in the wheel but not installed: {name}" for name in wanted_files(members, record) if name not in recorded]


def install(files, record, members, modules, example):
    """An installed project against its wheel. `files` is {path: bytes}, `members` the wheel's files without `pawnwire/`."""
    if not record:
        return ["there is no install.json"]
    bad = [f"install.json says {key}={record.get(key)!r}, expected {value!r}"
           for key, value in (("state", "complete"), ("modules", modules), ("example", example)) if record.get(key) != value]
    for name, mark in record.get("files", {}).items():
        if name not in files:
            bad.append(f"recorded but not there: {name}")
        elif installer.digest(files[name]) != mark:
            bad.append(f"not as recorded: {name}")
    bad += record_matches(record, members)
    descriptor = files.get(installer.PLUGIN + "/PawnWire.uplugin")
    found = sorted(m["Name"] for m in json.loads(descriptor)["Modules"]) if descriptor else []
    if found != sorted(installer.MODULES[modules]):
        bad.append(f"PawnWire.uplugin names the modules {found}")
    return bad


# The editor's log ---------------------------------------------------------------------------------

def log(text, expected, profile):
    """One headless start. `expected` is the installed profile, "disabled" or "removed"."""
    bad = []
    if not re.search(r"Engine is initialized|Game Engine Initialized", text):
        bad.append("the engine did not finish starting")
    if "PawnWire: local session ready" in text:
        bad.append("a PawnWire session opened")
    if re.search(r"Mounting .* plugin (ModelContextProtocol|AllToolsets)\b", text):
        bad.append("an MCP plugin was loaded")
    if expected == "removed":
        if found := re.search(r"PawnWire:|Mounting .* plugin (PawnWire|Wire\w+)\b|UnrealEditor-PawnWire", text):
            bad.append(f"PawnWire is still there: {found[0]}")
    elif expected == "disabled":
        if f"PawnWire: incompatible mode Both for {profile}, features disabled" not in text:
            bad.append("the other mode was not refused")
    else:
        line = (f"PawnWire: installed={expected} mode={expected} recorder={int(expected != 'Bridge')} "
                f"bridge={int(expected != 'Recorder')} history=0 keys=0")
        if line not in text:
            found = re.findall(r"PawnWire: (?:installed|incompatible).*", text)
            bad.append(f"expected the line '{line}', found {found or 'none'}")
    return bad


# Shipping -----------------------------------------------------------------------------------------

def descriptors(project):
    """{name: (path, descriptor)} of the project's own plugins."""
    return {p.stem: (p, json.loads(p.read_text(encoding="utf-8-sig"))) for p in sorted(Path(project, "Plugins").rglob("*.uplugin"))
            if not {"Binaries", "Intermediate"} & set(p.parts)}


def adapters(project):
    """The plugins that use PawnWire, directly or through one another."""
    found, plugins = {"PawnWire"}, descriptors(project)
    while True:
        more = {name for name, (_, d) in plugins.items() if name not in found
                and any(r.get("Name") in found for r in d.get("Plugins", []))}
        if not more:
            return {name: plugins[name] for name in found - {"PawnWire"}}
        found |= more


def unlimited(project):
    """Plugin references of adapters that are not limited to the editor. Each can bring a descriptor into a game."""
    return [f"{name}: its reference to {r['Name']} has no TargetAllowList [\"Editor\"]"
            for name, (_, d) in sorted(adapters(project).items()) for r in d.get("Plugins", [])
            if r.get("Enabled") and r.get("TargetAllowList") != ["Editor"]]


def forbidden(project):
    """What no part of a packaged game may be named."""
    names = {"PawnWire"}
    for name, (_, d) in adapters(project).items():
        names |= {name, *(m["Name"] for m in d.get("Modules", []))}
    return re.compile("|".join(map(re.escape, sorted(names))), re.IGNORECASE)


def shipping(receipt, names, staged=None, manifests=None):
    """A Shipping receipt, and after a cook the staged files and {manifest name: text}."""
    bad = [] if receipt.get("Configuration") == "Shipping" else [f"the receipt is for {receipt.get('Configuration')}"]
    for part in ("BuildProducts", "RuntimeDependencies"):
        bad += [f"receipt {part}: {row['Path']}" for row in receipt.get(part, []) if names.search(row["Path"])]
    # This list names every enabled plugin, an editor-only adapter too, whether or not anything of it is built.
    # PawnWire's own entry is limited to the editor, so its name here would mean that the limit failed.
    bad += [f"receipt BuildPlugins: {name}" for name in receipt.get("BuildPlugins", []) if "pawnwire" in name.lower()]
    if staged is None:
        return bad
    if not staged:
        bad.append("nothing was staged")
    bad += [f"staged: {name}" for name in staged if names.search(name)]
    for kind in ("Manifest_UFSFiles", "Manifest_NonUFSFiles"):
        if not any(name.startswith(kind) for name in manifests):
            bad.append(f"there is no {kind} manifest")
    bad += [f"{name}: {line.strip()}" for name, text in sorted(manifests.items()) for line in text.splitlines()
            if names.search(line)]
    return bad


# Clips and release inputs -------------------------------------------------------------------------

def clips(before, after):
    """Saved clips of the rehearsal's store. New ones are fine, a lost or changed one is not."""
    return [f"{'lost' if name not in after else 'changed'} in the clip store: {name}"
            for name, mark in sorted(before.items()) if mark is not None and after.get(name) != mark]


def same_files(recorded, found, what):
    """Two {path: hash} lists that must be equal, names by their case too."""
    bad = [f"{what}: gone: {n}" for n in sorted(set(recorded) - set(found))]
    bad += [f"{what}: new: {n}" for n in sorted(set(found) - set(recorded))]
    bad += [f"{what}: changed: {n}" for n in sorted(set(recorded) & set(found)) if recorded[n] != found[n]]
    return bad
