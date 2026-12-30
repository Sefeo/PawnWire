# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
# Opens one rendered test editor and keeps it open for tests.warm. Run it in the background.
# Close the previous editor first with "py -3 -m tests.warm --close". See docs/playtests.md.
param(
    [Parameter(Mandatory)][string]$EngineRoot,
    [Parameter(Mandatory)][string]$HostRoot,
    [ValidateSet("Both","Bridge")][string]$Profile = "Both",
    [switch]$Build,
    [switch]$Visible,
    [switch]$NoSetup,
    [ValidateRange(1,1440)][int]$Minutes = 120,
    [ValidateRange(1,600)][int]$WaitSeconds = 60,
    [string]$PythonExe
)
$ErrorActionPreference = 'Stop'
# One build or editor at a time on this machine. Windows frees the mutex if this process dies, so it cannot go stale.
# The wait lets the launcher of an editor that has just closed finish.
$machine = New-Object Threading.Mutex($false, 'PawnWireTestEditor')
try { $free = $machine.WaitOne($WaitSeconds*1000) } catch [Threading.AbandonedMutexException] { $free = $true }
if (!$free) { throw 'Another test editor is building or open. Wait until its chat closes it.' }
try {
if ($Build) { & "$PSScriptRoot/Build-TestHost.ps1" -EngineRoot $EngineRoot -HostRoot $HostRoot -Profile $Profile }
$env:UE_SKIP_UBT_SDK_SETUP = '1'
& "$PSScriptRoot/Test-PIE.ps1" -EngineRoot $EngineRoot -HostRoot $HostRoot -PythonExe $PythonExe -Benchmark -Faults -NoSetup:$NoSetup -Visible:$Visible -TimeoutSeconds ($Minutes*60) |
    Tee-Object -Variable log
# The editor ends with the shell that started it, so stay until it closes.
Wait-Process -Id ([int][regex]::Match(($log -join "`n"),'Ready PID=(\d+)').Groups[1].Value)
} finally { $machine.ReleaseMutex() }
