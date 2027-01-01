# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
# Opens a visible editor for a person to look at PawnWire's list of interrupted recordings. Its clip folder is new and
# holds four recordings left by the test host: one to recover, one to finish, one to clean up and one to discard.
# The person closes the editor; this script never does. -Rehearse does the same start without a window and ends by itself.
param(
    [Parameter(Mandatory)][string]$EngineRoot,
    [Parameter(Mandatory)][string]$HostRoot,
    [string]$ProjectName = "WireTest",
    [switch]$Rehearse
)
$ErrorActionPreference = 'Stop'
if (Get-Process UnrealEditor* -ErrorAction SilentlyContinue) { throw 'Close the other Unreal editor first' }
$project = (Resolve-Path -LiteralPath "$HostRoot/$ProjectName.uproject").Path
if (!(Test-Path -LiteralPath "$HostRoot/Plugins/PawnWire/Source/PawnWireRecorder/Private/TestHost.marker")) {
    throw 'This needs a disposable test host. Build it with Build-TestHost.ps1'
}
. "$PSScriptRoot/ReportBlock.ps1"
$id = [guid]::NewGuid().ToString('N')
$store = New-Item -ItemType Directory -Path "$HostRoot/PWPanelCheck-$id"
$log = Join-Path $HostRoot "PanelLook-$id.log"
$arguments = @(
    ('"' + $project + '"')
    '-DisablePlugins=AIAssistant,ModelContextProtocol,AllToolsets'
    '-nosound -nosplash -NoLiveCoding -NoSourceControl -NoP4 -NoCrashReports'
    '-PawnWireMode=Recorder -PawnWireTestHost -PawnWireLeaveEach'
    ('-abslog="' + $log + '"')
    $ReportBlock
    # An attended editor asks after a crash whether to send a report. With this it sends nothing and does not ask.
    '-ini:Engine:[ConsoleVariables]:WindowsPlatformCrashContext.ForceCrashReportDialogOff=1'
)
if ($Rehearse) {
    $arguments += '-nullrhi -unattended -ExecCmds="Automation RunTests PawnWire.Recorder.AlternatingContacts" -TestExit="Automation Test Queue Empty"'
}
$style = if ($Rehearse) { 'Hidden' } else { 'Normal' }
$oldStore = $env:LOCALAPPDATA
$env:LOCALAPPDATA = $store.FullName
try { $editor = Start-Process -WindowStyle $style -PassThru -FilePath "$EngineRoot/Engine/Binaries/Win64/UnrealEditor.exe" -ArgumentList $arguments } finally { $env:LOCALAPPDATA = $oldStore }
$null = $editor.Handle      # Without it the exit code is lost.
Write-Output "Editor $($editor.Id) is starting. Wait for 'Ready' here. Log $log"
$until = (Get-Date).AddMinutes(4)
while (!(Test-Path -LiteralPath $log) -or !(Select-String -LiteralPath $log -SimpleMatch 'PW_STARTUP interrupted=' -Quiet)) {
    if ($editor.HasExited) { throw "The editor ended early. Inspect $log" }
    if ((Get-Date) -gt $until) { throw "The editor is not ready after 4 minutes. Close it and inspect $log" }
    Start-Sleep -Milliseconds 500
}
Assert-ReportBlock $log
foreach ($line in 'PW_LEAVE done=1 crash_dialog_off=1','PW_STARTUP interrupted=4') {
    if (!(Select-String -LiteralPath $log -SimpleMatch $line -Quiet)) { throw "Close the editor and do not continue: no '$line' in $log" }
}
Write-Output 'Ready. Reports to Epic are off. Four interrupted recordings are in a folder of their own.'
$editor.WaitForExit()
Write-Output "The editor ended with code $($editor.ExitCode). Left in the clip folder:"
Get-ChildItem -LiteralPath "$store/PawnWire/Clips" -Directory | ForEach-Object {
    $kind = Select-String -LiteralPath $log -Pattern "PW_LEFT (\w+) $($_.Name)" | Select-Object -First 1 | ForEach-Object { $_.Matches[0].Groups[1].Value }
    $files = @(Get-ChildItem -LiteralPath $_.FullName -Name | Sort-Object) -join ','
    Write-Output "$($_.Name) $kind $files"
}
if ($editor.ExitCode) { throw "Inspect $log" }
