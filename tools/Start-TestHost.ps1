# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
param(
    [Parameter(Mandatory)][string]$EngineRoot,
    [Parameter(Mandatory)][string]$HostRoot,
    [ValidateSet("WireTest")][string]$ProjectName = "WireTest",
    [switch]$Setup,
    [switch]$Screenshots
)
# Unlike the test suites, leave a playable offscreen game running for later commands.
$ErrorActionPreference = 'Stop'
. "$PSScriptRoot/ReportBlock.ps1"
$project = (Resolve-Path -LiteralPath "$HostRoot/$ProjectName.uproject").Path
if (!(Test-Path -LiteralPath "$HostRoot/Plugins/PawnWire/Binaries/Win64/UnrealEditor-PawnWireBridge.dll")) {
    throw 'Build the disposable host with the Both or Bridge profile first.'
}
$cli = (Resolve-Path -LiteralPath "$PSScriptRoot/../cli/pw.py").Path
$running = @(Get-CimInstance Win32_Process -Filter "Name='UnrealEditor.exe'" | Where-Object {
    $_.CommandLine -and $_.CommandLine.Replace('/','\').IndexOf($project,[StringComparison]::OrdinalIgnoreCase) -ge 0
})
if ($running.Count -gt 1) { throw "Multiple hosts for this project. Select --pid from $($running.ProcessId -join ', ')" }
if ($running.Count) {
    $game = Get-Process -Id $running[0].ProcessId
    if ($running[0].CommandLine -notmatch '(?i)\s-PawnWireTestHost(\s|$)' -or
        $running[0].CommandLine -notmatch '(?i)\s-game(\s|$)') {
        throw "Project already open in PID $($game.Id). No second instance started."
    }
} else {
    $arguments = @(
        ('"' + $project + '"')
        '-game -RenderOffscreen -ResX=1280 -ResY=720 -windowed -nosound -unattended -NoLiveCoding -NoP4'
        '-PawnWire -PawnWireDrive -PawnWireTestHost'
        if ($Setup) { '-PawnWireSetup' }
        if ($Screenshots) { '-PawnWireScreenshots' }
        '-ExecCmds="t.MaxFPS 50"'
        $ReportBlock
    )
    $game = Start-Process -WindowStyle Hidden -PassThru -FilePath "$EngineRoot/Engine/Binaries/Win64/UnrealEditor.exe" -ArgumentList $arguments
}
Write-Output "Waiting for $ProjectName PID $($game.Id)"
$timer = [Diagnostics.Stopwatch]::StartNew()
while ($timer.Elapsed.TotalSeconds -lt 120 -and !$game.HasExited) {
    Start-Sleep -Milliseconds 500
    if (!(Test-Path -LiteralPath "$env:LOCALAPPDATA/PawnWire/Sessions/$($game.Id).json")) { continue }
    $reply = & py -3 $cli --pid $game.Id describe 2>$null
    if ($LASTEXITCODE -ne 0) { continue }
    $state = $reply | ConvertFrom-Json
    if ($state.status -ne 'ok' -or $state.paused -or !$state.grounded -or !$state.actions) { continue }
    if ($Screenshots -and !$state.capabilities.frame_capture) { throw "Rendered capture unavailable on this host." }
    if ($state.project -ne $ProjectName -or !$state.drive -or !$state.capabilities.batch -or
        ($Setup -and !$state.capabilities.setup)) {
        throw "PID $($game.Id) does not match the requested project or capabilities. Check describe."
    }
    Wait-ReportBlock $game
    Write-Output "Ready PID=$($game.Id) map=$($state.map) drive=$($state.drive) batch=$($state.capabilities.batch) setup=$($state.capabilities.setup) modified=$([bool]$state.modified)"
    return
}
throw "PID $($game.Id) did not become ready. Check $HostRoot/Saved/Logs/$ProjectName.log before retrying."
