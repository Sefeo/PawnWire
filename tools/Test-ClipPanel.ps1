# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
# Opens PawnWire's panel in an editor that has a clip folder of its own, with a clip whose manifest nests very deep.
# Build the host first with Build-TestHost.ps1. Without -Nesting it uses the most levels that a manifest of 8 MB can hold.
param(
    [Parameter(Mandatory)][string]$EngineRoot,
    [Parameter(Mandatory)][string]$HostRoot,
    [string]$ProjectName = "WireTest",
    [ValidateRange(1,4194000)][int]$Nesting = 4194000
)
$ErrorActionPreference = 'Stop'
$project = (Resolve-Path -LiteralPath "$HostRoot/$ProjectName.uproject").Path
$id = [guid]::NewGuid().ToString('N')
$store = New-Item -ItemType Directory -Path "$HostRoot/PWPanelCheck-$id"
$log = Join-Path $HostRoot "ClipPanel-$id.log"
$arguments = @(
    ('"' + $project + '"')
    '-DisablePlugins=AIAssistant,ModelContextProtocol,AllToolsets'
    '-nullrhi -unattended -nosound -nosplash -NoLiveCoding -NoSourceControl -NoP4 -NoCrashReports'
    "-PawnWireMode=Recorder -PawnWireTestHost -PawnWirePanelCheck -PawnWireNesting=$Nesting"
    '-ExecCmds="Automation RunTests PawnWire.TestHost.ClipPanel+PawnWire.TestHost.ForeignClips+PawnWire.TestHost.CopyCommand"'
    '-TestExit="Automation Test Queue Empty"'
    ('-abslog="' + $log + '"')
)
# Only the editor inherits this.
$oldStore = $env:LOCALAPPDATA
$env:LOCALAPPDATA = $store.FullName
try { $editor = Start-Process -WindowStyle Hidden -PassThru -FilePath "$EngineRoot/Engine/Binaries/Win64/UnrealEditor.exe" -ArgumentList $arguments } finally { $env:LOCALAPPDATA = $oldStore }
$null = $editor.Handle      # Without it the exit code is lost.
Write-Output "Clip panel in $ProjectName process $($editor.Id), nesting $Nesting"
if (!$editor.WaitForExit(240000)) { throw "Process $($editor.Id) did not end. Inspect $log" }
Select-String -LiteralPath $log -Pattern 'PW_FOREIGN|Test Completed|EXCEPTION_|Unhandled Exception' | ForEach-Object { $_.Line }
if ($editor.ExitCode) { throw "Editor exited with code $($editor.ExitCode). Inspect $log" }
if (@(Select-String -LiteralPath $log -Pattern 'Test Completed. Result=\{Success\}').Count -ne 3) { throw "Expected three passed tests. Inspect $log" }
Remove-Item -LiteralPath $store.FullName -Recurse -Force
Remove-Item -LiteralPath $log
Write-Output 'PASS'
