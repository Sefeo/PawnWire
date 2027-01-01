# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
# Opens PawnWire's panel in an editor that has a clip folder of its own, with a clip whose manifest nests very deep.
# Build the host first with Build-TestHost.ps1. Without -Nesting it uses the most levels that a manifest of 8 MB can hold.
param(
    [Parameter(Mandatory)][string]$EngineRoot,
    [Parameter(Mandatory)][string]$HostRoot,
    [string]$ProjectName = "WireTest",
    [string]$LegacyReader,
    [switch]$KeepLog,
    [switch]$JournalTrial,
    # Only measures: six pairs of a busy writer, without and with the disk copy of recent history. About four minutes.
    [switch]$Backlog,
    # The store which Test-Interruption.ps1 left. Its recordings are recovered in place, and then compared with its witnesses.
    [string]$KilledStore,
    # Starts the editor with Unreal's memory tracker, which slows it: take no timings from such a run.
    [switch]$Memory,
    # Keeps a copy of the clip of fixed rows in this folder. -FixedBlocks sets its length in blocks of 2 s.
    [string]$FixedClip,
    [ValidateRange(1,300)][int]$FixedBlocks = 8,
    [ValidateRange(1,4194000)][int]$Nesting = 4194000
)
$ErrorActionPreference = 'Stop'
# The journal trials read every save back on the writer's queue, which hides what is measured.
if ($Backlog -and ($JournalTrial -or $KilledStore -or $Memory -or $FixedClip)) { throw '-Backlog runs alone' }
$project = (Resolve-Path -LiteralPath "$HostRoot/$ProjectName.uproject").Path
if ($JournalTrial) {
    $profileFile = Join-Path $HostRoot 'Plugins/PawnWire/profile.json'
    $stamp = Get-Content -LiteralPath $profileFile -Raw | ConvertFrom-Json
    if (!$stamp.testHost -or $stamp.modules -notcontains 'PawnWireRecorder' -or
        !(Test-Path -LiteralPath "$HostRoot/Plugins/PawnWire/Source/PawnWireRecorder/Private/TestHost.marker")) {
        throw 'Journal trials require a disposable Recorder test host'
    }
    foreach ($path in @($HostRoot,$project)) {
        if ((Get-Item -LiteralPath $path).Attributes -band [IO.FileAttributes]::ReparsePoint) {throw "Linked path $path"}
    }
}
. "$PSScriptRoot/ReportBlock.ps1"
$id = [guid]::NewGuid().ToString('N')
$store = New-Item -ItemType Directory -Path "$HostRoot/PWPanelCheck-$id"
$log = Join-Path $HostRoot "ClipPanel-$id.log"
$arguments = @(
    ('"' + $project + '"')
    '-DisablePlugins=AIAssistant,ModelContextProtocol,AllToolsets'
    '-nullrhi -unattended -nosound -nosplash -NoLiveCoding -NoSourceControl -NoP4 -NoCrashReports'
    "-PawnWireMode=Recorder -PawnWireTestHost -PawnWirePanelCheck -PawnWireNesting=$Nesting"
    '-TestExit="Automation Test Queue Empty"'
    ('-abslog="' + $log + '"')
    $ReportBlock
)
if ($Memory) { $arguments += '-LLM' }
$tests = 'PawnWire.Recorder.AlternatingContacts','PawnWire.TestHost.ClipPanel','PawnWire.TestHost.ForeignClips','PawnWire.TestHost.CopyCommand'
if ($Backlog) {
    $tests = @('PawnWire.TestHost.ClipPanel')
    $arguments += '-PawnWireBacklog'
}
if ($KilledStore) {
    $KilledStore = (Resolve-Path -LiteralPath $KilledStore).Path
    $tests += 'PawnWire.TestHost.KilledStore'
    $arguments += ('-PawnWireKilledStore="' + $KilledStore + '"')
}
$arguments += ('-ExecCmds="Automation RunTests ' + ($tests -join '+') + '"')
if ($FixedClip) {
    $kept = (New-Item -ItemType Directory -Force -Path $FixedClip).FullName
    $arguments += ('-PawnWireFixedClip="' + $kept + '"')
}
$arguments += "-PawnWireFixedBlocks=$FixedBlocks"
# Only the editor inherits this.
$python = py -3 -B -c "import sys;print(sys.executable)"
if ($LASTEXITCODE -or !(Test-Path -LiteralPath $python)) {throw "Python 3 is required"}
# The Reader is staged first: the journal trials ask it, from inside the editor, what an agent could read.
& "$PSScriptRoot/../install/Stage-Reader.ps1" -Destination "$store/Reader"
if ($JournalTrial) {
    $arguments += '-PawnWireJournalTrial'
    $arguments += ('-PawnWirePython="' + $python + '"')
    Write-Output "Journal store $store log $log"
}
$oldStore = $env:LOCALAPPDATA
$env:LOCALAPPDATA = $store.FullName
try { $editor = Start-Process -WindowStyle Hidden -PassThru -FilePath "$EngineRoot/Engine/Binaries/Win64/UnrealEditor.exe" -ArgumentList $arguments } finally { $env:LOCALAPPDATA = $oldStore }
$null = $editor.Handle      # Without it the exit code is lost.
Write-Output "Clip panel in $ProjectName process $($editor.Id), nesting $Nesting"
if (!$editor.WaitForExit($(if ($Backlog) { 480000 } else { 240000 }))) { throw "Process $($editor.Id) did not end. Inspect $log" }
Assert-ReportBlock $log
Select-String -LiteralPath $log -Pattern 'PW_STARTUP|PW_STORAGE|PW_JOURNAL|PW_REVIEW|PW_CONSENT|PW_MENU|PW_COMPACT|PW_FOREIGN|PW_SEAL|PW_KILLED|PW_MEMORY|PW_BACKLOG|PW_FIXED|Test Completed|EXCEPTION_|Unhandled Exception|Error: LogAutomationController|LogAutomationController: Error' | ForEach-Object { $_.Line }
if ($editor.ExitCode) { throw "Editor exited with code $($editor.ExitCode). Inspect $log" }
foreach ($test in $tests) {
    $name = $test.Split('.')[-1]
    if (@(Select-String -LiteralPath $log -Pattern "Test Completed. Result=\{Success\}.*$name").Count -ne 1) { throw "$name did not pass once. Inspect $log" }
}
if (@(Select-String -LiteralPath $log -Pattern 'Test Completed. Result=').Count -ne $tests.Count) { throw "Unexpected tests. Inspect $log" }
# The editor's own start looked for interrupted recordings in the new store.
if (!(Select-String -LiteralPath $log -SimpleMatch 'PW_STARTUP interrupted=0')) { throw "No startup scan in $log" }
if ($JournalTrial) {
    foreach ($case in 0,5,6,7,8,9,10,11,12,13,14,16,17,20) {
        if (!(Select-String -LiteralPath $log -SimpleMatch "LogTemp: Display: PW_STORAGE case=$case ")) {
            throw "Missing publication trial $case in $log"
        }
    }
    if (!(Select-String -LiteralPath $log -SimpleMatch 'PW_JOURNAL SWEEP') -or
        !(Select-String -LiteralPath $log -SimpleMatch 'PW_JOURNAL SEMANTICS') -or
        !(Select-String -LiteralPath $log -SimpleMatch 'PW_JOURNAL PRESS saves=5') -or
        @(Select-String -LiteralPath $log -SimpleMatch 'PW_JOURNAL EVIDENCE').Count -ne 2 -or
        !(Select-String -LiteralPath $log -SimpleMatch 'PW_JOURNAL STAGED passed=1') -or
        !(Select-String -LiteralPath $log -SimpleMatch 'PW_CONSENT errors=0') -or
        @(Select-String -LiteralPath $log -SimpleMatch 'PW_JOURNAL KEEP').Count -ne 8 -or
        !(Select-String -LiteralPath $log -Pattern 'PW_JOURNAL OK .*result=0 .*records=0/0') -or
        (Select-String -LiteralPath $log -Pattern 'Error: PW_JOURNAL')) {throw "Journal replay failed in $log"}
    if (!(Select-String -LiteralPath $log -SimpleMatch 'PW_REVIEW steps=') -or
        (Select-String -LiteralPath $log -SimpleMatch 'PW_REVIEW step ')) {throw "Interrupted recording trial failed in $log"}
}
if ($Backlog) {
    if (@(Select-String -LiteralPath $log -Pattern 'PW_BACKLOG pairs=6 ratio=').Count -ne 1) { throw "No backlog result in $log" }
    Write-Output "Store $store log $log"
    Write-Output 'PASS'
    return
}
$ids = @(Select-String -LiteralPath $log -Pattern 'LogTemp: Display: PW_CUSTOM ([a-f0-9]{16})' | ForEach-Object { $_.Matches[0].Groups[1].Value })
if ($ids.Count -ne 2) {throw "Missing Custom fixtures in $log"}
if ($KilledStore) {
    Push-Location "$PSScriptRoot/.."
    try {
        & $python -B -m tests.interruption_trial --verify $KilledStore $log "$store/Reader/cli/pw.py" cli/pw.py
        if ($LASTEXITCODE) { throw "What was recovered is not what was witnessed. Store $KilledStore log $log" }
    } finally { Pop-Location }
}
try {
    $env:LOCALAPPDATA=$store.FullName
    if ($JournalTrial) {
        & $python -B "$PSScriptRoot/../tests/reopen_trial.py" $store.FullName
        if ($LASTEXITCODE) {throw "Recovered F9 grant checks failed in $store"}
    }
    foreach ($key in $ids) {
        $result = & $python -B "$store/Reader/cli/pw.py" clip coverage $key --json | ConvertFrom-Json
        if ($LASTEXITCODE -or !$result) {throw "Cannot read $key"}
        $contacts=@($result.rows | Where-Object track -eq contacts)
        if ($contacts.Count -ne 1 -or $contacts[0].status -ne 'disabled' -or $contacts[0].reason -ne 'custom' -or
            $null -ne $contacts[0].PSObject.Properties['count']) {throw "Incorrect contact coverage"}
        $decoded = & $python -B "$store/Reader/cli/pw.py" clip read $key --tracks markers,keys --json | ConvertFrom-Json
        if ($LASTEXITCODE -or !$decoded.rows) {throw "Cannot decode $key"}
        if ($result.mode -eq 'Custom' -and !($result.rows | Where-Object { $_.track -eq 'keys' -and $_.partial })) {
            throw "Missing partial input coverage"
        }
        $keys=@($decoded.rows | ForEach-Object { $_.key })
        if ($keys -contains 'X' -or ($result.mode -eq 'Custom' -and $keys -notcontains 'Z')) {
            throw "Custom input protection failed"
        }
        if ($LegacyReader) {
            # Windows PowerShell 5.1 stops at a native error line, which is what a refusal writes.
            $ErrorActionPreference = 'Continue'
            $legacy = & $python -B $LegacyReader clip coverage $key --json 2>&1
            $code = $LASTEXITCODE
            $ErrorActionPreference = 'Stop'
            if ($code -ne 2 -or "$legacy" -notmatch 'clip_format') {throw "Legacy reader failed open"}
        }
        Write-Output "Checked $($result.mode) Custom coverage $key"
    }
    # The recordings which stopped by themselves, and the two with values which are not finite.
    $ended=@(Select-String -LiteralPath $log -Pattern 'LogTemp: Display: PW_ENDED ([a-f0-9]{16}) ([a-z_]+)' | ForEach-Object { ,$_.Matches[0].Groups })
    if ($ended.Count -ne 9) {throw "Expected nine clips from the save faults in $log"}
    $env:LOCALAPPDATA="$store/Stopped"
    foreach ($groups in $ended) {
        $key=$groups[1].Value; $why=$groups[2].Value
        $overview = & $python -B "$store/Reader/cli/pw.py" clip show $key --json | ConvertFrom-Json
        if ($LASTEXITCODE -or !$overview) {throw "Cannot show $key"}
        $result = & $python -B "$store/Reader/cli/pw.py" clip coverage $key --json | ConvertFrom-Json
        if ($LASTEXITCODE -or !$result) {throw "Cannot read $key"}
        $decoded = & $python -B "$store/Reader/cli/pw.py" clip read $key --tracks markers,motion --json | ConvertFrom-Json
        if ($LASTEXITCODE -or !$decoded.rows) {throw "Cannot decode $key"}
        $summary = & $python -B "$store/Reader/cli/pw.py" clip summarize $key --tracks motion --json
        if ($LASTEXITCODE -or !$summary) {throw "Cannot summarize $key"}
        if ($why -eq 'bad_value') {
            if ($overview.ended_early -or !($decoded.rows | Where-Object { $_.invalid -contains 'pos' }) -or
                !($decoded.rows | Where-Object { $_.invalid -contains 'data.lost' })) {throw "A value which is not finite was lost silently"}
        } elseif ($overview.ended_early -ne $why -or $result.ended_early -ne $why) {
            throw "The Reader does not say why $key ended"
        }
        Write-Output "Checked $why $key"
    }
} finally {$env:LOCALAPPDATA=$oldStore}
if ($store.FullName -ne (Join-Path (Resolve-Path -LiteralPath $HostRoot).Path "PWPanelCheck-$id") -or
    ((Get-Item -LiteralPath $store.FullName).Attributes -band [IO.FileAttributes]::ReparsePoint) -or
    (Get-ChildItem -LiteralPath $store.FullName -Recurse -Force -Attributes ReparsePoint)) {
    throw "Unexpected panel store $store"
}
Remove-Item -LiteralPath $store.FullName -Recurse -Force
if ($KeepLog) { Write-Output "Panel log $log" } else { Remove-Item -LiteralPath $log }
Write-Output 'PASS'
