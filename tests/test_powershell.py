# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""The scripts in tools/ and install/ must run on Windows PowerShell 5.1, the one that Windows ships with."""
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
POWERSHELL = shutil.which("powershell.exe")

# Runs inside 5.1: its own parser, then its own parameter lists for each cmdlet called by name.
CHECK = r"""
param([Parameter(Mandatory)][string]$Folder)
$ErrorActionPreference = 'Stop'
foreach ($file in Get-ChildItem -LiteralPath $Folder -Filter *.ps1 -File) {
    $tokens = $null; $errors = $null
    $ast = [System.Management.Automation.Language.Parser]::ParseFile($file.FullName, [ref]$tokens, [ref]$errors)
    foreach ($problem in $errors) { "$($file.Name):$($problem.Extent.StartLineNumber): syntax: $($problem.Message)" }
    foreach ($call in $ast.FindAll({ param($node) $node -is [Management.Automation.Language.CommandAst] }, $true)) {
        $name = $call.GetCommandName()
        if (!$name) { continue }
        $command = @(Get-Command -Name ([Management.Automation.WildcardPattern]::Escape($name)) -ErrorAction SilentlyContinue)[0]
        if ($command -is [Management.Automation.AliasInfo]) { $command = $command.ResolvedCommand }
        if ($command -isnot [Management.Automation.CmdletInfo]) { continue }
        foreach ($element in $call.CommandElements) {
            if ($element -isnot [Management.Automation.Language.CommandParameterAst]) { continue }
            $wanted = $element.ParameterName
            if (!($command.Parameters.Values | Where-Object { $_.Name -like "$wanted*" -or $_.Aliases -contains $wanted })) {
                "$($file.Name):$($element.Extent.StartLineNumber): $($command.Name) has no -$wanted"
            }
        }
    }
}
"""


@unittest.skipUnless(POWERSHELL, "needs Windows PowerShell")
class WindowsPowerShellTest(unittest.TestCase):
    def problems(self, folder):
        with tempfile.TemporaryDirectory() as work:
            check = Path(work, "check.ps1")
            check.write_text(CHECK, encoding="utf-8")
            run = subprocess.run([POWERSHELL, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                                  "-File", str(check), str(folder)], capture_output=True, timeout=120)
        self.assertEqual(run.returncode, 0, run.stderr.decode("utf-8", "replace"))
        return run.stdout.decode("utf-8", "replace").splitlines()

    def test_every_tool_parses_and_uses_only_parameters_it_has(self):
        for folder in ("tools", "install"):
            self.assertEqual(self.problems(ROOT / folder), [], folder)

    def test_version_7_code_is_reported(self):
        planted = {
            "environment.ps1": "Start-Process -Environment @{A='1'} whoami",
            "hashtable.ps1": "'{}' | ConvertFrom-Json -AsHashtable",
            "depth.ps1": "'{}' | ConvertFrom-Json -Depth 64",
            "coalesce.ps1": "$a = $env:PATH ?? 'none'",
            "chain.ps1": "whoami && whoami",
            "ternary.ps1": "$a = $true ? 1 : 2",
            "conditional.ps1": "$a = ${env:PATH}?.Length",
        }
        with tempfile.TemporaryDirectory() as folder:
            for name, code in planted.items():
                Path(folder, name).write_text(code, encoding="utf-8")
            Path(folder, "good.ps1").write_text(
                "Get-ChildItem -File | Where-Object Name -CEQ 'x' | ? { $_ } | ConvertTo-Json -Depth 5",
                encoding="utf-8")
            reported = {line.split(":")[0] for line in self.problems(folder)}
        self.assertEqual(reported, set(planted))

    def test_clip_store_statuses(self):
        fixture = ROOT / "tests/fixtures/Clips/0123456789abcdef"
        manifest = json.loads((fixture / "manifest.json").read_text(encoding="utf-8"))
        block = manifest["blocks"][0]
        with tempfile.TemporaryDirectory() as store:
            def clip(number, status, blocks=(block,), files=("00001.json",), text=None, **changes):
                folder = Path(store, f"{number:016x}")
                folder.mkdir()
                meta = dict(manifest, id=folder.name, blocks=list(blocks), **changes)
                body = json.dumps(meta, ensure_ascii=False) if text is None else text
                Path(folder, "manifest.json").write_text(body, encoding="utf-8")
                for name in files:
                    shutil.copyfile(fixture / "00001.json", folder / name)
                expected[folder.name] = status

            expected = {}
            clip(1, "indexed")
            clip(10, "indexed", schema=2, files=("00001.json", "withdrawn.json"))
            clip(11, "indexed", schema=3)
            clip(12, "invalid manifest", schema=True)
            def packed(number, status, length, record=dict(offset=0, stored=10)):
                clip(number, status, blocks=(record,), files=(), schema=4, data_bytes=62)
                if length is not None:
                    Path(store, f"{number:016x}", "blocks.bin").write_bytes(bytes(length))

            packed(13, "indexed", 62)
            packed(14, "invalid or missing block", 61)
            packed(15, "invalid or missing block", None)
            packed(16, "invalid or missing block", 62, record=dict(offset=1, stored=10))
            clip(2, "indexed", blocks=(block, dict(block, file="00002.json")), files=("00001.json", "00002.json"))
            clip(3, "indexed", blocks=(), files=())
            clip(4, "indexed", map="\u041a\u0430\u0440\u0442\u0430 \u201e\u0412\u043e\u0440\u043e\u0442\u0430\u201d")
            clip(5, "invalid or missing block", files=())
            clip(6, "extra files", files=("00001.json", "00002.json"))
            clip(7, "unreadable manifest", text='{"id": ')
            clip(8, "invalid manifest", text="{}")
            clip(9, "invalid manifest", text=json.dumps(dict(manifest, id=f"{9:016x}", blocks=block)))
            out = subprocess.run([POWERSHELL, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                                  "-Command", "& $env:PW_SCRIPT -Root $env:PW_STORE | ForEach-Object { $_.Id + '=' + $_.Status }"],
                                 capture_output=True, timeout=120, check=True,
                                 env=dict(os.environ, PW_SCRIPT=str(ROOT / "tools/Inspect-ClipStore.ps1"), PW_STORE=store))
        self.assertEqual(dict(line.split("=", 1) for line in out.stdout.decode("ascii").splitlines()), expected)


if __name__ == "__main__":
    unittest.main()
