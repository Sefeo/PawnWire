# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
# Opens PawnWire's panel in an editor that has a clip folder of its own, with a clip whose manifest nests very deep.
# Build the host first with Build-TestHost.ps1. Without -Nesting it uses the most levels that a manifest of 8 MB can hold.
param(
    [Parameter(Mandatory)][string]$EngineRoot,
    [Parameter(Mandatory)][string]$HostRoot,
    [string]$ProjectName = "WireTest",
    [string]$LegacyReader,
    [switch]$KeepLog,
    # Starts the editor with Unreal's memory tracker, which slows it: take no timings from such a run.
    [switch]$Memory,
    # Keeps a copy of the clip of fixed rows in this folder. -FixedBlocks sets its length in blocks of 2 s.
    [string]$FixedClip,
    [ValidateRange(1,300)][int]$FixedBlocks = 8,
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
    '-ExecCmds="Automation RunTests PawnWire.Recorder.AlternatingContacts+PawnWire.TestHost.ClipPanel+PawnWire.TestHost.ForeignClips+PawnWire.TestHost.CopyCommand"'
    '-TestExit="Automation Test Queue Empty"'
    ('-abslog="' + $log + '"')
)
if ($Memory) { $arguments += '-LLM' }
if ($FixedClip) {
    $kept = (New-Item -ItemType Directory -Force -Path $FixedClip).FullName
    $arguments += ('-PawnWireFixedClip="' + $kept + '"')
}
$arguments += "-PawnWireFixedBlocks=$FixedBlocks"
# Only the editor inherits this.
$python = py -3 -B -c "import sys;print(sys.executable)"
if ($LASTEXITCODE -or !(Test-Path -LiteralPath $python)) {throw "Python 3 is required"}
$oldStore = $env:LOCALAPPDATA
$env:LOCALAPPDATA = $store.FullName
try { $editor = Start-Process -WindowStyle Hidden -PassThru -FilePath "$EngineRoot/Engine/Binaries/Win64/UnrealEditor.exe" -ArgumentList $arguments } finally { $env:LOCALAPPDATA = $oldStore }
$null = $editor.Handle      # Without it the exit code is lost.
Write-Output "Clip panel in $ProjectName process $($editor.Id), nesting $Nesting"
if (!$editor.WaitForExit(240000)) { throw "Process $($editor.Id) did not end. Inspect $log" }
Select-String -LiteralPath $log -Pattern 'PW_MENU|PW_COMPACT|PW_FOREIGN|PW_SEAL|PW_MEMORY|PW_FIXED|Test Completed|EXCEPTION_|Unhandled Exception|Error: LogAutomationController|LogAutomationController: Error' | ForEach-Object { $_.Line }
if ($editor.ExitCode) { throw "Editor exited with code $($editor.ExitCode). Inspect $log" }
if (@(Select-String -LiteralPath $log -Pattern 'Test Completed. Result=\{Success\}').Count -ne 4) { throw "Expected four passed tests. Inspect $log" }
$ids = @(Select-String -LiteralPath $log -Pattern 'LogTemp: Display: PW_CUSTOM ([a-f0-9]{16})' | ForEach-Object { $_.Matches[0].Groups[1].Value })
if ($ids.Count -ne 2) {throw "Missing Custom fixtures in $log"}
& "$PSScriptRoot/../install/Stage-Reader.ps1" -Destination "$store/Reader"
try {
    $env:LOCALAPPDATA=$store.FullName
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
Remove-Item -LiteralPath $store.FullName -Recurse -Force
if ($KeepLog) { Write-Output "Panel log $log" } else { Remove-Item -LiteralPath $log }
Write-Output 'PASS'
