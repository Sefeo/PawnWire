# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
param(
    [Parameter(Mandatory)][string]$EngineRoot,
    [Parameter(Mandatory)][string]$HostRoot,
    [string]$ProjectName = "WireTest",
    [switch]$Multiplayer,
    [switch]$Benchmark,
    [switch]$Faults,
    [switch]$StartupDiagnostics,
    [ValidateRange(1,999999999)][int]$LaunchAttempt = 1,
    [ValidateRange(10,86400)][int]$TimeoutSeconds = 1200,
    [switch]$RenderedUI,
    [switch]$Traversal,
    [switch]$Motion,
    [switch]$Adapters,
    [ValidateSet("Generic","Frames")][string]$Scenario,
    [switch]$FindSetup,
    [switch]$ReadOnly,
    # With -Benchmark: the editor draws on the screen, for a check which needs a real window, such as a minimized one.
    [switch]$Visible,
    [switch]$NoSetup,
    [ValidateRange(5,1800)][int]$ReadinessTimeoutSeconds = 150,
    [string]$PythonExe
)
$ErrorActionPreference = 'Stop'
. "$PSScriptRoot/ReportBlock.ps1"
# Isolated warm workers must use the caller's interpreter even with a different LOCALAPPDATA.
$client = '.\pw.cmd'
$clientArgs = @()
if ($PythonExe) {
    $client = (Resolve-Path -LiteralPath $PythonExe).Path
    $clientArgs = @("$PSScriptRoot/../cli/pw.py")
}
if ($StartupDiagnostics -and !$Benchmark) { throw '-StartupDiagnostics requires -Benchmark' }
if ($Faults -and !$Benchmark) { throw '-Faults requires -Benchmark. -Scenario Generic already has them.' }
if ($NoSetup -and !$Benchmark) { throw "-NoSetup is for the warm editor only" }
if ($Benchmark -and ($Multiplayer -or $ReadOnly -or $Scenario -or $Traversal -or $Motion -or $Adapters -or $FindSetup)) {
    throw 'Run -Benchmark separately. It starts a rendered single-player PIE session with drive and setup.'
}
if ($Multiplayer -and ($FindSetup -or $Traversal -or $Motion -or $Adapters -or $Scenario)) { throw 'Run multiplayer separately' }
if ($FindSetup -and ($ReadOnly -or $Traversal -or $RenderedUI)) { throw 'Run -FindSetup separately' }
if ($Scenario) {
    if ($ReadOnly -or $FindSetup -or $Adapters -or $Traversal -or $Motion -or $RenderedUI) {
        throw 'Use -Scenario separately. Frames enables offscreen rendering.'
    }
    $RenderedUI = $Scenario -eq 'Frames'
    $cases = switch ($Scenario) {
        Generic { 'projectile.pw.json#main'; 'panel.pw.json#main' }
        Frames { 'panel.pw.json#frames'; 'projectile.pw.json#frames' }
    }
}
$project = (Resolve-Path -LiteralPath "$HostRoot/$ProjectName.uproject").Path
$association = & "$PSScriptRoot/Get-EngineAssociation.ps1" -EngineRoot $EngineRoot -Project $project
if ($Benchmark) {
    $launchLog = Join-Path (Split-Path $project) "Saved/Logs/PawnWire-$([guid]::NewGuid().ToString('N')).log"
}
$arguments = @(
    ('"' + $project + '"')
    # Chromium exclusively locks files under Saved on 5.7. The menu privacy
    # check must be able to read every candidate file during the session.
    if ($Benchmark -and $association -eq '5.7') { '-nocef' }
    if ($Benchmark) { if ($Visible) { '-ResX=1280 -ResY=720' } else { '-RenderOffscreen -ResX=1280 -ResY=720' } }
    elseif ($RenderedUI) { '-RenderOffscreen -ResX=960 -ResY=540' } else { '-nullrhi' }
    if (!$Multiplayer) { '-ini:EditorPerProjectUserSettings:[/Script/UnrealEd.LevelEditorPlaySettings]:PlayNetMode=PIE_Standalone,PlayNumberOfClients=1,bLaunchSeparateServer=False' }
    '-unattended -nosound -nosplash -NoLiveCoding -NoSourceControl -NoP4'
    '-PawnWire -PawnWireTestHost'
    $ReportBlock
    if ($Benchmark -or $RenderedUI) { '-PawnWireScreenshots' }
    if ($Faults -or $Scenario -eq 'Generic') { '-PawnWireFaultTests -NoCrashReports' }
    if ($Multiplayer) { '-PawnWireMultiplayer'; if (!$ReadOnly) { '-PawnWireSetup' } }
    if (!$ReadOnly) { '-PawnWireDrive' }
    if (($Benchmark -and !$NoSetup) -or $FindSetup -or $Scenario) { '-PawnWireSetup' }
    if ($Benchmark) {
        ('-abslog="' + $launchLog + '"')
        "-PawnWireBenchmark -PawnWireLifetime=$TimeoutSeconds"
        # Pin the reset route to this editor, including later warm invocations.
        $plugins = (Get-Content -LiteralPath $project -Raw | ConvertFrom-Json).Plugins
        if ($Faults -and !($plugins | Where-Object { $_.Name -eq 'ModelContextProtocol' -and $_.Enabled })) {
            '-PawnWireLocalReset'
        }
        # tests.warm reads this to refuse an editor that runs another checkout's plugin.
        ('-PawnWireCheckout="' + (Resolve-Path -LiteralPath "$PSScriptRoot/..").Path + '"')
        $ensures = if ($Faults) { 'core.EnsuresAreErrors 0,' }
        "-ExecCmds=`"t.MaxFPS 60,${ensures}Automation RunTests PawnWire.TestHost.Benchmark`""
    } elseif ($Scenario -eq 'Generic') {
        '-ExecCmds="t.MaxFPS 60,core.EnsuresAreErrors 0,Automation RunTests PawnWire.TestHost.PlayTwice"'
    } elseif ($Multiplayer -and $RenderedUI) {
        '-ExecCmds="t.MaxFPS 60,r.ScreenPercentage 40,r.ShadowQuality 0,r.DynamicGlobalIlluminationMethod 0,r.ReflectionMethod 0,r.AntiAliasingMethod 1,r.VolumetricFog 0,r.PostProcessAAQuality 1,Automation RunTests PawnWire.TestHost.PlayTwice"'
    } else { '-ExecCmds="t.MaxFPS 60,Automation RunTests PawnWire.TestHost.PlayTwice"' }
    '-TestExit="Automation Test Queue Empty"'
)
$oldPhase = $env:PAWNWIRE_PHASE
$oldWorld = $env:PAWNWIRE_WORLD
$window = if ($Visible) { 'Normal' } else { 'Hidden' }
$editor = Start-Process -WindowStyle $window -PassThru -FilePath "$EngineRoot/Engine/Binaries/Win64/UnrealEditor.exe" -ArgumentList $arguments
Write-Output "Testing PIE in $ProjectName process $($editor.Id) multiplayer=$Multiplayer"
Push-Location "$PSScriptRoot/.."
try {
    if ($Benchmark) {
        Write-Output "Benchmark editor log=$launchLog"
        $env:PAWNWIRE_PHASE = 'startup'
        $env:PAWNWIRE_WORLD = $null
        $timer = [Diagnostics.Stopwatch]::StartNew()
        $lastHealth = $null
        $lastProbe = -10
        $seenManifest = $false
        $seenPipe = $false
        function Get-PawnWireStartupSignal {
            # Only the unique log assigned to this attempt. Never emit log text.
            try {
                $lines = Get-Content -LiteralPath $launchLog -Tail 300 -ErrorAction Stop
                switch -Regex ($lines) {
                    'Ran out of memory allocating|paging file is too small|Out of video memory' { return 'memory_exhaustion' }
                    'Access is denied|Permission denied|ERROR_ACCESS_DENIED' { return 'access_denied' }
                    'Failed to initialize plugin|Unable to load plugin' { return 'plugin_initialization' }
                    'Missing or incompatible modules|Module .+ could not be found' { return 'missing_module' }
                    'Failed to compile global shader|Failed to initialize shader' { return 'shader_initialization' }
                    'DXGI_ERROR_DEVICE_(REMOVED|HUNG|RESET)|Failed to create D3D.+device' { return 'graphics_device' }
                    'Assertion failed:' { return 'assertion' }
                }
                return 'no_match'
            } catch { return 'log_unavailable' }
        }
        function Read-PawnWireHealth {
            try {
                $probe = & $client @clientArgs --pid $editor.Id doctor --local 2>$null
                if ($LASTEXITCODE -eq 0 -and $probe) {
                    $sample = $probe | ConvertFrom-Json
                    if ($sample.pid -eq $editor.Id) { return $sample }
                }
            } catch {
                # Telemetry is optional. Keep reporting the editor's own exit code.
            }
            return $null
        }
        function Write-PawnWireHealth([string]$Stage) {
            $summary = [ordered]@{stage=$Stage; attempt=$LaunchAttempt; pid=$editor.Id; elapsed_ms=$timer.ElapsedMilliseconds;
                manifest_seen=$seenManifest; pipe_seen=$seenPipe; last_readiness=$lastReason; health=$lastHealth}
            if ($editor.HasExited) { $summary.exit_code = $editor.ExitCode }
            if ($Stage -in 'failed','cli_failed','rejected') {
                $summary.status = 'startup_failed'
                $summary.failure_stage = if ($seenPipe) { 'readiness' } elseif ($seenManifest) { 'before_pipe' } else { 'before_session' }
                $summary.failure_kind = if ($Stage -eq 'cli_failed') { $lastReason }
                    elseif ($Stage -eq 'rejected') { 'readiness_rejected' }
                    elseif ($editor.HasExited) { 'editor_exited' } else { 'readiness_timeout' }
                $summary.process = if ($Stage -eq 'cli_failed') { [IO.Path]::GetFileName($client) } else { 'UnrealEditor.exe' }
                $summary.root_cause = 'unknown'
                if ($StartupDiagnostics -and $Stage -eq 'failed') {
                    $summary.log_signal = Get-PawnWireStartupSignal
                }
            }
            Write-Output "BenchmarkHealth $($summary | ConvertTo-Json -Compress -Depth 4)"
        }
        $lastReason = 'starting'
        $lastUpdate = -30
        $lastError = $null
        while ($timer.Elapsed.TotalSeconds -lt $ReadinessTimeoutSeconds) {
            if ($timer.Elapsed.TotalSeconds - $lastProbe -ge 10) {
                $probe = Read-PawnWireHealth
                if ($probe) {
                    $lastHealth = $probe
                    $seenManifest = $seenManifest -or $lastHealth.manifest
                    $seenPipe = $seenPipe -or ($lastHealth.pipe -in 'available','busy')
                }
                if ($lastProbe -lt 0) { Write-PawnWireHealth 'launch' }
                $lastProbe = $timer.Elapsed.TotalSeconds
            }
            if ($editor.HasExited) { break }
            Start-Sleep -Seconds 2
            if ($editor.HasExited) { break }
            $reply = & $client @clientArgs --pid $editor.Id describe --benchmark-ready $ProjectName 2>$null
            if (!$reply) {
                $lastReason = if ($LASTEXITCODE -eq 3) { 'cli_import_memory_exhausted' } else { 'cli_no_response' }
                Write-PawnWireHealth 'cli_failed'
                throw "No readiness response from $([IO.Path]::GetFileName($client)) for PID $($editor.Id) (exit $LASTEXITCODE)" }
            $state = $reply | ConvertFrom-Json
            $reason = $state.readiness
            # benchmark_readiness checks host, character, actions and pause first.
            # This warm variant requires the opposite setup grant, with all other guards intact.
            if ($NoSetup -and $reason -in 'ready','missing_capabilities') {
                $caps = $state.capabilities
                if ($state.drive -and $caps.frame_capture -and $false -eq $caps.setup -and
                    $false -eq $caps.legacy_setup -and $false -eq $caps.lab -and
                    $state.world -and $state.target -and $state.benchmark_remaining_s -gt 0) {
                    $reason = 'ready'
                } else { $reason = 'missing_capabilities' }
            }
            if ($reason -and $reason -notin 'no_session','error') {
                $seenManifest = $seenPipe = $true
            }
            if (!$reason -or $reason -in 'wrong_host','missing_capabilities','invalid_benchmark' -or
                ($reason -eq 'error' -and $state.status -ne 'error')) {
                $lastReason = $reason
                Write-PawnWireHealth 'rejected'
                throw "Benchmark rejected PID $($editor.Id) readiness=$reason status=$($state.status)"
            }
            if ($reason -ne 'ready') {
                $elapsed = [int]$timer.Elapsed.TotalSeconds
                if ($reason -eq 'error') { $lastError = $state.error }
                if ($reason -ne $lastReason -or $elapsed - $lastUpdate -ge 30) {
                    $detail = if ($reason -eq 'error') { " $lastError" } else { '' }
                    Write-Output "Startup PID=$($editor.Id) elapsed_s=$elapsed waiting=$reason$detail"
                    $lastUpdate = $elapsed
                }
                $lastReason = $reason
                continue
            }
            Wait-ReportBlock $editor
            $lastReason = 'ready'
            $seenManifest = $seenPipe = $true
            $probe = Read-PawnWireHealth
            if ($probe) { $lastHealth = $probe }
            Write-PawnWireHealth 'ready'
            Write-Output "Ready PID=$($editor.Id) map=$($state.map) WORLD=$($state.world) TARGET=$($state.target) launch_ms=$($timer.ElapsedMilliseconds) remaining_s=$([int]$state.benchmark_remaining_s)"

            return
        }
        Write-PawnWireHealth 'failed'
        $outcome = if ($editor.HasExited) { "editor exited ($($editor.ExitCode))" } else { "timeout after $ReadinessTimeoutSeconds s" }
        $detail = if ($lastError) { " Last readiness error=$lastError." } else { '' }
        throw "PIE startup failed in PID $($editor.Id) ($outcome) elapsed_ms=$($timer.ElapsedMilliseconds). Last state=$lastReason.$detail Editor log (if created)=$launchLog"
    }
    Wait-ReportBlock $editor
    $suite = if ($Multiplayer) { "tests.peers_live" } elseif ($Adapters) { "tests.adapters" } elseif ($Motion) { "tests.motion" } elseif ($FindSetup) { "tests.find_setup" } elseif ($RenderedUI) { "tests.rendered" } elseif ($Traversal) { "tests.traversal" } else { "tests.pie" }
    if ($Scenario) {
        $folder = "Saved/PawnWire/Cases/$Scenario-$($editor.Id)-$([guid]::NewGuid().ToString('N'))"
        Write-Output "Case receipts in $folder"
        $suiteArgs = @("tests.scenario_live", $editor.Id, $folder, "examples/cases/$($cases[0])", "examples/cases/$($cases[1])")
    } else {
        $suiteArgs = @($suite, $editor.Id)
    }
    if ($PythonExe) { & $client -u -m @suiteArgs }
    else { py -3 -u -m @suiteArgs }
    $clientCode = $LASTEXITCODE
    if (!$editor.WaitForExit(205000)) { throw "$ProjectName did not exit. Inspect $HostRoot/Saved/Logs." }
    if ($clientCode) { throw "PIE client exited with code $clientCode" }
    if ($editor.ExitCode) { throw "Editor exited with code $($editor.ExitCode)" }
} finally {
    $env:PAWNWIRE_PHASE = $oldPhase
    $env:PAWNWIRE_WORLD = $oldWorld
    Pop-Location
}
