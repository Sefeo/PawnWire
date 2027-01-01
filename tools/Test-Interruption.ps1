# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
# Kills a disposable test editor at chosen points. One store keeps what every phase leaves; -Store continues an earlier one.
# Test-ClipPanel.ps1 -KilledStore then opens it. -RecoveryTrial and -ExitTrial are the older separate trials.
param(
    [Parameter(Mandatory)][string]$EngineRoot,
    [Parameter(Mandatory)][string]$HostRoot,
    [ValidateSet('Unsaved','DuringTail','PauseBeforePublish','PauseAfterPublish','Record')]
    [string[]]$Phase=@('Unsaved','DuringTail','PauseBeforePublish','PauseAfterPublish','Record'),
    [string]$Store,
    [switch]$RecoveryTrial,
    [switch]$ExitTrial
)
$ErrorActionPreference='Stop'
$project=(Resolve-Path "$HostRoot/WireTest.uproject").Path
$profile=Get-Content -Raw "$HostRoot/Plugins/PawnWire/profile.json" | ConvertFrom-Json
if($ExitTrial) {
    if(!$profile.testHost -or $profile.profile -notin 'Recorder','Both'){throw 'Requires a disposable recorder build'}
} elseif(!$profile.testHost -or $profile.profile -ne 'Recorder'){throw 'Requires a disposable Recorder build'}
if (Get-Process UnrealEditor,UnrealEditor-Cmd,UnrealBuildTool,cl -ErrorAction SilentlyContinue) {
    throw 'Trials require an idle machine'
}
$null=& "$PSScriptRoot/Get-EngineAssociation.ps1" -EngineRoot $EngineRoot -Project $project
$trial=@($EngineRoot,$HostRoot)
$module = if ($ExitTrial) {'tests.exit_trial'} elseif ($RecoveryTrial) {'tests.recovery_trial'} else {'tests.interruption_trial'}
if (!$ExitTrial -and !$RecoveryTrial) {
    $trial+=$Phase -join ','
    if ($Store) { $trial+=(Resolve-Path -LiteralPath $Store).Path }
}
Push-Location "$PSScriptRoot/.."
try {
    py -3 -B -m $module @trial
    if ($LASTEXITCODE) { throw "$module failed" }
} finally { Pop-Location }
