# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
param(
    [Parameter(Mandatory)][string]$EngineRoot,
    [Parameter(Mandatory)][string]$HostRoot,
    [string]$ProjectName = "WireTest",
    [switch]$Multiplayer,
    [ValidateRange(1,600)][int]$WindowSeconds,
    [switch]$Ticks      # instead of the usual run: only approved reports reach a recording of every tick
)
$ErrorActionPreference = 'Stop'
if ($WindowSeconds -and ($Ticks -or $Multiplayer)) {throw "Run the Custom window trial separately."}
if ($Ticks -and $Multiplayer) { throw 'Use -Ticks and -Multiplayer in separate runs.' }
$project = (Resolve-Path -LiteralPath "$HostRoot/$ProjectName.uproject").Path
$store=New-Item -ItemType Directory -Path "$HostRoot/RecorderStore-$([guid]::NewGuid())"
$log = Join-Path $HostRoot "RecorderSmoke-$([guid]::NewGuid().ToString('N')).log"
$arguments = @(
    ('"' + $project + '"')
    if (!$Multiplayer) { '-game' }
    if ($ProjectName -eq 'WireTest') {
        '-DisablePlugins=AIAssistant,ModelContextProtocol,AllToolsets'
        # Full hosts enable CommonUI on the stock ThirdPerson template.
        if ((Get-Content -LiteralPath $project -Raw | ConvertFrom-Json).Plugins |
            Where-Object { $_.Name -eq 'CommonUI' -and $_.Enabled }) {
            '-ini:Engine:[/Script/Engine.Engine]:GameViewportClientClassName=/Script/CommonUI.CommonGameViewportClient'
        }
    }
    '-nullrhi -unattended -nosound -nosplash -NoLiveCoding -NoSourceControl -NoP4'
    '-PawnWireMode=Recorder -PawnWire -PawnWireDrive -PawnWireSetup -PawnWireScreenshots'
    if ($Ticks) { '-PawnWireHistory=Full -PawnWireTestHost -PawnWireSnapshotSmoke -PawnWireTickSmoke' }
    else { '-PawnWireHistory=Lite -PawnWireTestHost -PawnWireRecorderSmoke' }
    if ($WindowSeconds) { "-PawnWireWindowTrial=$WindowSeconds" }
    if ($Multiplayer) {
        '-PawnWirePackTrial'
        '-ExecCmds="t.MaxFPS 60,Automation RunTests PawnWire.TestHost.RecorderPeers"'
        '-TestExit="Automation Test Queue Empty"'
    } else { '-ExecCmds="t.MaxFPS 60"' }
    ('-abslog="' + $log + '"')
)
# The editor inherits this. Start-Process -Environment would need PowerShell 7.
$oldStore = $env:LOCALAPPDATA
$cachePaths = @{'UE-LocalDataCachePath'='DerivedDataCache'; 'UE-ZenDataPath'='Zen/Data'}
$added = @()
try {
    foreach ($name in $cachePaths.Keys) {
        $path = Join-Path $oldStore "UnrealEngine/Common/$($cachePaths[$name])"
        if (![Environment]::GetEnvironmentVariable($name) -and (Test-Path -LiteralPath $path -PathType Container)) {
            [Environment]::SetEnvironmentVariable($name, $path, 'Process')
            $added += $name
        }
    }
    $env:LOCALAPPDATA = $store.FullName
    $editor = Start-Process -WindowStyle Hidden -PassThru -FilePath "$EngineRoot/Engine/Binaries/Win64/UnrealEditor.exe" -ArgumentList $arguments
} finally {
    $env:LOCALAPPDATA = $oldStore
    foreach ($name in $added) { [Environment]::SetEnvironmentVariable($name, $null, 'Process') }
}
Write-Output "Recorder-only test in $ProjectName process $($editor.Id)"
$seen=$false
try {
    while (!$editor.WaitForExit(300)) {
        $editor.Refresh()
        if ((Get-Date)-$editor.StartTime -gt [timespan]::FromSeconds(200+$WindowSeconds)) {throw "Test host timeout, inspect $log"}
        if (Test-Path "$store/PawnWire/Sessions/$($editor.Id).json") {throw 'Unexpected ticket'}
        $modules=$editor.Modules.ModuleName
        if ($modules -contains 'UnrealEditor-PawnWireBridge.dll') {throw 'Unexpected Bridge DLL'}
        if ($modules -contains 'UnrealEditor-PawnWireRecorder.dll') {$seen=$true}
    }
} finally {
    # A failed isolation check must not leave this disposable game running.
    if (!$editor.HasExited) {
        $editor.Kill()
        if (!$editor.WaitForExit(30000)) { throw "Recorder host $($editor.Id) did not exit. Inspect $log" }
    }
}
if (!$seen) {throw 'Recorder did not load'}
if ($editor.ExitCode) { throw "Editor exited with code $($editor.ExitCode)" }
if (Select-String -LiteralPath $log -Pattern 'PawnWire: local session ready' -Quiet) { throw 'Unexpected live session' }
if ($WindowSeconds) {
    $saved=Select-String -LiteralPath $log -Pattern 'PW_WINDOW_SAVE ([0-9a-f]{16}) Saved .* peak=(\d+) queued=0'
    if (!$saved -or [long]$saved.Matches[0].Groups[2].Value -gt 64MB) {throw "Window trial failed, inspect $log"}
    Write-Output $saved.Line
    Push-Location "$PSScriptRoot/.."
    try {
        py -3 -m tests.smoke --store $store.FullName --window $WindowSeconds $saved.Matches[0].Groups[1].Value
        if ($LASTEXITCODE) {throw "Window verification failed"}
    } finally { Pop-Location }
    return
}
if ($Multiplayer) {
    if (!(Select-String -LiteralPath $log -SimpleMatch 'Result={Success} Name={RecorderPeers}' -Quiet)) {
        throw "RecorderPeers automation failed, inspect $log"
    }
    if (!(Select-String -LiteralPath $log -SimpleMatch 'PW_PEER_PRIVATE PASS' -Quiet)) {throw "Private input checks failed, inspect $log"}
    $pack=Select-String -LiteralPath $log -SimpleMatch 'PW_PACK_TRIAL PASS'
    if (!$pack -or (Select-String -LiteralPath $log -SimpleMatch 'PW_PACK_TRIAL FAIL' -Quiet)) {
        throw "Packed history trial failed, inspect $log"
    }
    Write-Output $pack.Line
    $match=Select-String -LiteralPath $log -Pattern 'PW_PEER_F9 ([0-9a-f]{16})'
    $manual=Select-String -LiteralPath $log -Pattern 'PW_PEER_MANUAL ([0-9a-f]{16})'
} elseif ($Ticks) {
    if (!(Select-String -LiteralPath $log -SimpleMatch 'PW_TICK_UNAPPROVED registered=1' -Quiet)) {throw "No unapproved report to refuse, inspect $log"}
    $match=Select-String -LiteralPath $log -Pattern 'PW_SNAPSHOT_ROLLING ([0-9a-f]{16}) Saved'
    $manual=Select-String -LiteralPath $log -Pattern 'PW_SNAPSHOT_MANUAL ([0-9a-f]{16}) Saved'
} else {
    if (!(Select-String -LiteralPath $log -Pattern 'PW_LITE_READS 0$' -Quiet) -or
        !(Select-String -LiteralPath $log -Pattern 'PW_FULL_READS [34]$' -Quiet)) {
        throw "Unexpected report sample count, inspect $log"
    }
    $match = Select-String -LiteralPath $log -Pattern 'PW_RECORDER_SMOKE ([0-9a-f]{16}) Saved'
    $manual=Select-String -LiteralPath $log -Pattern 'PW_MANUAL_SMOKE ([0-9a-f]{16}) Saved.*withdrawn=1'
}
if (!$manual) {throw "Manual save or withdrawal failed, inspect $log"}
if (!$match) { throw "No receipt. Inspect $log" }
Push-Location "$PSScriptRoot/.."
try {
    $ids=@($match.Matches[0].Groups[1].Value,$manual.Matches[0].Groups[1].Value)
    if ($Multiplayer) {
        $keys=Select-String -LiteralPath $log -Pattern 'PW_PEER_KEYS ([0-9a-f]{16}) ([0-9a-f]{16})'
        if (!$keys) {throw "Missing peer key recordings, inspect $log"}
        if (!(Select-String -LiteralPath $log -SimpleMatch 'PW_FIRST_FX PASS' -Quiet)) {
            throw "First input effect failed, inspect $log"
        }
        $ids+=@('--multiplayer',$keys.Matches[0].Groups[1].Value,$keys.Matches[0].Groups[2].Value)
    }
    if ($Ticks) { $ids=@('--ticks')+$ids }
    py -3 -m tests.smoke --store $store.FullName @ids
    if ($LASTEXITCODE) { throw "Recorder validation failed" }
} finally {
    Pop-Location
}
