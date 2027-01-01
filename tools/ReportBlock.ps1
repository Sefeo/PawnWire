# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
# Dot-source this. A test editor sends nothing to Epic, and is never killed while its crash reporter watches it.
# Unreal reports a crashed or killed unattended editor by default, whatever -NoCrashReports says. These flags turn
# that off for one launch only. tests/report_block.py is the same for the Python trials.
$ReportBlock = @(
    '-ini:EditorSettings:[/Script/UnrealEd.CrashReportsPrivacySettings]:bSendUnattendedBugReports=False'
    '-ini:EditorSettings:[/Script/UnrealEd.AnalyticsPrivacySettings]:bSendUsageData=False'
)
$ReportLine = 'PW_REPORTS reports=false usage=false reporter_reports=false reporter_usage=false'

function Assert-ReportBlock([string]$Log) {
    $found = @(Select-String -LiteralPath $Log -Pattern 'PW_REPORTS .*$' | ForEach-Object { $_.Matches[0].Value })
    if ($found.Count -ne 1 -or $found[0] -cne $ReportLine) { throw "Reports to Epic are not proven off. Inspect $Log" }
}

# For an editor which does not log PW_REPORTS, such as a product build or another project. This file is the crash
# reporter's own copy. Before Unreal has read its settings the file says false as well, and a file left behind by an
# earlier editor can have the same process number.
function Get-ReportProblem([int]$Editor, [datetime]$Started, [string]$Folder = [IO.Path]::GetTempPath()) {
    $path = Join-Path $Folder "UECrashContext-$Editor.xml"
    if (!(Test-Path -LiteralPath $path)) { return "there is no $path" }
    if ((Get-Item -LiteralPath $path).LastWriteTime -lt $Started) { return "$path is from an earlier editor" }
    try {
        # Unreal writes this file again. Reading must not get in its way.
        $stream = [IO.File]::Open($path, 'Open', 'Read', 'ReadWrite, Delete')
        try { $text = (New-Object IO.StreamReader $stream).ReadToEnd() } finally { $stream.Dispose() }
    } catch { return "$path could not be read" }
    foreach ($name in 'SendUnattendedBugReports', 'SendUsageData') {
        $found = @([regex]::Matches($text, "<$name>([^<]*)</$name>") | ForEach-Object { $_.Groups[1].Value })
        if ($found.Count -ne 1 -or $found[0] -cne 'false') { return "$name is '$($found -join ',')' in $path" }
    }
}

# Returns once it is proven that this editor sends nothing. Unreal loads its graphics module by name after the settings,
# also with -nullrhi and in a cook, so the values are final once that module is there (read in 5.7, 5.8 and 5.9).
function Wait-ReportBlock([Diagnostics.Process]$Editor, [int]$Seconds = 240, [string]$Folder = [IO.Path]::GetTempPath(),
                          [string]$Ready = '^UnrealEditor-(NullDrv|D3D1[12]RHI|VulkanRHI)\.dll$') {
    $until = (Get-Date).AddSeconds($Seconds)
    $problem = 'it did not get far enough to tell'
    $loaded = $false
    while ((Get-Date) -lt $until -and !$Editor.HasExited) {
        if (!$loaded) {
            $Editor.Refresh()
            try { $loaded = [bool]@($Editor.Modules.ModuleName -match $Ready).Count } catch { }
            if ($loaded) { $until = (Get-Date).AddSeconds(5) }
        }
        if ($loaded) {
            $problem = Get-ReportProblem $Editor.Id $Editor.StartTime $Folder
            if (!$problem) { return }
        }
        Start-Sleep -Milliseconds 250
    }
    # Ask it to close, never kill it: a killed editor is what gets reported. Without a window it ends by itself.
    if (!$Editor.HasExited) { $null = $Editor.CloseMainWindow() }
    throw "Reports to Epic are not proven off for editor $($Editor.Id): $problem. Do not kill it, let it close."
}

# The same for an editor which another program starts, such as a cook or a suite. Set UE-CmdLineArgs to $ReportBlock for
# that program: Unreal adds it to its command line.
function Watch-ReportBlock([string]$Project, [int]$Seconds = 1800) {
    $wanted = $Project.Replace('/', '\')
    $until = (Get-Date).AddSeconds($Seconds)
    while ((Get-Date) -lt $until) {
        $found = @(Get-CimInstance Win32_Process -Filter "Name LIKE 'UnrealEditor%'" | Where-Object {
            $_.CommandLine -and $_.CommandLine.Replace('/', '\').IndexOf($wanted, [StringComparison]::OrdinalIgnoreCase) -ge 0 })
        if ($found.Count) { Wait-ReportBlock (Get-Process -Id $found[0].ProcessId); return }
        Start-Sleep -Milliseconds 500
    }
    throw "No editor for $Project was seen, so its reports are not proven off."
}

# The reporter starts a second copy of itself outside the editor's process tree, so it is found by its command line.
# A trial which times its kill calls this just after the launch, with -Starting to wait until it has appeared.
function Stop-EditorReporter([int]$Editor, [switch]$Starting) {
    $until = (Get-Date).AddSeconds(30)
    $quiet = 0
    $seen = !$Starting
    while ($quiet -lt 2) {
        $found = @(Get-CimInstance Win32_Process | Where-Object {
            $_.Name -like 'CrashReportClient*' -and $_.CommandLine -match "-MONITOR=$Editor(\s|$)" })
        if ($found.Count) {
            $quiet = 0
            $seen = $true
            $found | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
        } elseif ($seen) { $quiet++ }
        if ((Get-Date) -gt $until) { throw "Could not end the crash reporter of editor $Editor. Do not kill the editor." }
        Start-Sleep -Milliseconds 700
    }
}

function Stop-TestEditor([Diagnostics.Process]$Editor) {
    if ($Editor.HasExited) { return }
    Stop-EditorReporter $Editor.Id
    if (!$Editor.HasExited) { $Editor.Kill() }
    if (!$Editor.WaitForExit(30000)) { throw "Editor $($Editor.Id) did not exit." }
}
