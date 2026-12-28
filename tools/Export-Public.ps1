# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
<#
.SYNOPSIS
Copies the public files into a new folder outside the repository, then scans the copy.
.DESCRIPTION
Only what tools/export-allow.txt names is copied, so a new or forgotten file stays private.
In a Git checkout every listed file must be committed, and the exported commit is printed.
A picture passes only when its own line in the allow list reads PATH sha256=HEX and the file has
that SHA-256. Its bytes are then not scanned, so look at the picture before you write the line.
The copy is made in DESTINATION.unchecked and takes the name DESTINATION only after a clean pass.
The general rules live in tools/export-patterns.txt. Private names live in
tools/export-private.local.txt, which Git ignores: one .NET regular expression per line,
case ignored unless the line starts with (?-i). A name is also found when a space, - or _
splits its letters.

Exit codes: 0 clean pass. 1 findings. 2 no findings, but private names were not checked.
3 the export could not run.
.EXAMPLE
powershell -ExecutionPolicy Bypass -File tools/Export-Public.ps1 -Destination ..\..\PawnWire-public
.EXAMPLE
powershell -ExecutionPolicy Bypass -File tools/Export-Public.ps1 -Scan .
Scans an existing tree (its tracked files) without copying, for CI and for a release candidate.
Each file the allow list does not cover is a finding, so a new document cannot slip in.
#>
[CmdletBinding()]
param(
    [string]$Destination,
    [string]$Scan,
    [string]$Source,
    [string]$Allow,
    [string]$Patterns,
    [string]$PrivateNames
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version 2
try { [Console]::OutputEncoding = New-Object Text.UTF8Encoding($false) } catch {}

function Say([string]$Text) { [Console]::Out.WriteLine($Text) }
function Stop-Export([string]$Text) { Say "ERROR: $Text"; exit 3 }
trap { Say "ERROR: $($_.Exception.Message)"; exit 3 }

function Resolve-Full([string]$Path) {
    $full = [IO.Path]::GetFullPath($ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($Path))
    if ($full.Length -gt 3) { $full = $full.TrimEnd('\') }
    $full
}

function Join-Tree([string]$Root, [string]$Name) { [IO.Path]::Combine($Root, $Name.Replace('/', '\')) }

function Read-List([string]$Path) {
    if (![IO.File]::Exists($Path)) { Stop-Export "list not found: $Path" }
    $number = 0
    foreach ($line in [IO.File]::ReadAllLines($Path, [Text.Encoding]::UTF8)) {
        $number++
        $text = $line.Trim()
        if ($text -and !$text.StartsWith('#')) { [pscustomobject]@{ Line = $number; Text = $text } }
    }
}

function New-Rule([string]$Type, [string]$Kind, [string]$Expression, [string]$Where) {
    try { $regex = [regex]::new($Expression, [Text.RegularExpressions.RegexOptions]'IgnoreCase, CultureInvariant') }
    catch { Stop-Export "$Where is not a valid regular expression" }
    [pscustomobject]@{ Type = $Type; Kind = $Kind; Regex = $regex; Split = $false }
}

# The same expression with an optional separator between neighbouring literal letters, so that
# a split name is found while case, anchors and look-arounds keep their meaning.
function ConvertTo-Split([string]$Expression) {
    $out = New-Object Text.StringBuilder
    $letterBefore = $false
    foreach ($token in [regex]::Matches($Expression, '\\x[0-9A-Fa-f]{2}|\\u[0-9A-Fa-f]{4}|\\[kp](?:<\w+>|\{\w+\})|\\.|\[(?:\\.|[^\]\\])*\]|\(\?(?:<[=!]|<\w+>|[a-z-]*:|[=!>]|[a-z-]+\))|\{\d*,?\d*\}|.')) {
        $letter = $token.Value -match '^[A-Za-z0-9]$'
        if ($letter -and $letterBefore) { [void]$out.Append('[ _-]?') }
        [void]$out.Append($token.Value)
        $letterBefore = $letter
    }
    $out.ToString()
}

function Test-Checkout([string]$Root) { [IO.Directory]::Exists("$Root\.git") -or [IO.File]::Exists("$Root\.git") }

# Runs a Git command whose output is separated by NUL characters.
function Get-GitFields([string]$Root, [string[]]$Arguments) {
    $raw = & git --no-optional-locks -C $Root @Arguments
    if ($LASTEXITCODE -ne 0) { Stop-Export "git $($Arguments[0]) failed in $Root" }
    @(($raw -join "`n").Split([char]0) | Where-Object { $_ })
}

# Tracked files when the folder is a Git checkout, so ignored and untracked files stay behind.
function Get-TreeFiles([string]$Root) {
    if (Test-Checkout $Root) { return Get-GitFields $Root 'ls-files', '-z' }
    @(Get-ChildItem -LiteralPath $Root -Recurse -File -Force |
        ForEach-Object { $_.FullName.Substring($Root.Length).TrimStart('\').Replace('\', '/') } |
        Where-Object { $_ -notmatch '(^|/)(\.git|__pycache__)/|\.pyc$' })
}

if ([bool]$Destination -eq [bool]$Scan) { Stop-Export 'give either -Destination (export) or -Scan (check a tree)' }
if (!$Source) { $Source = if ($Scan) { $Scan } else { Split-Path -Parent $PSScriptRoot } }
$Source = Resolve-Full $Source
if (![IO.Directory]::Exists($Source)) { Stop-Export "source folder not found: $Source" }
if (!$Allow) { $Allow = Join-Tree $Source 'tools/export-allow.txt' } else { $Allow = Resolve-Full $Allow }
if (!$Patterns) { $Patterns = Join-Tree $Source 'tools/export-patterns.txt' } else { $Patterns = Resolve-Full $Patterns }
if (!$PrivateNames) { $PrivateNames = Join-Tree $Source 'tools/export-private.local.txt' } else { $PrivateNames = Resolve-Full $PrivateNames }

# ---- word lists ----
$textRules = New-Object Collections.ArrayList
$pathRules = New-Object Collections.ArrayList
$exempt = New-Object Collections.ArrayList
foreach ($entry in @(Read-List $Patterns)) {
    $parts = @($entry.Text -split '\s+', 3)
    if ($parts.Count -ne 3 -or @('text', 'path', 'allow') -notcontains $parts[0]) {
        Stop-Export "$Patterns line $($entry.Line): expected 'text|path|allow KIND REGEX'"
    }
    $rule = New-Rule $parts[0] $parts[1] $parts[2] "$Patterns line $($entry.Line)"
    if ($parts[0] -eq 'text') { [void]$textRules.Add($rule) }
    elseif ($parts[0] -eq 'path') { [void]$pathRules.Add($rule) }
    else { [void]$exempt.Add($rule) }
}
if (!$textRules.Count -or !$pathRules.Count) { Stop-Export "$Patterns holds no rules" }

$privateCount = 0
if ([IO.File]::Exists($PrivateNames)) {
    foreach ($entry in @(Read-List $PrivateNames)) {
        $rule = New-Rule 'text' 'private-name' $entry.Text "$PrivateNames line $($entry.Line)"
        [void]$textRules.Add($rule)
        $split = ConvertTo-Split $entry.Text
        if ($split -cne $entry.Text) {
            $rule = New-Rule 'text' 'private-name' $split "$PrivateNames line $($entry.Line)"
            $rule.Split = $true
            [void]$textRules.Add($rule)
        }
        $privateCount++
    }
}

# ---- allow list ----
$documents = '\.(md|markdown|txt|html?|pdf|docx?)$'
$listedFiles = @{}
$pinned = @{}           # pictures that may be public, by path: their SHA-256
$listedFolders = @()
$problems = @()
foreach ($entry in @(Read-List $Allow)) {
    $name = $entry.Text.Replace('\', '/')
    $hash = $null
    if ($name -match '^(.*?)\s+sha256=(\S*)$') { $name = $Matches[1]; $hash = $Matches[2] }
    if ($name -match '^/|:|(^|/)\.\.?(/|$)|[*?]') { $problems += "allow list line $($entry.Line): not a plain path inside the repository: $name" }
    elseif ($null -ne $hash -and ($hash -notmatch '^[0-9a-f]{64}$' -or
            !@($pathRules | Where-Object { $_.Kind -eq 'image' -and $_.Regex.IsMatch($name) }).Count)) {
        $problems += "allow list line $($entry.Line): sha256= takes a picture file and 64 hex digits: $name"
    }
    elseif ($name.EndsWith('/')) { $listedFolders += $name }
    else {
        $listedFiles[$name] = $entry.Line
        if ($hash) { $pinned[$name] = $hash }
    }
}
if ($problems.Count) { $problems | ForEach-Object { Say "ERROR: $_" }; exit 3 }
if (!$listedFiles.Count -and !$listedFolders.Count) { Stop-Export 'the allow list names no files' }

# A named file, or code under a named folder. Documents and machine-local files must be named.
function Test-Listed([string]$File) {
    if ($listedFiles.ContainsKey($File)) { return $true }
    if ($File -match $documents -or $File -match '\.local\.' -or $File -match '(^|/)\.claude/') { return $false }
    foreach ($folder in $listedFolders) {
        if ($File.StartsWith($folder, [StringComparison]::OrdinalIgnoreCase)) { return $true }
    }
    $false
}

# ---- copy ----
$leftOut = @()
$commit = $null
if ($Destination) {
    $Destination = Resolve-Full $Destination
    $working = "$Destination.unchecked"
    foreach ($folder in $Destination, $working) {
        if (Test-Path -LiteralPath $folder) { Stop-Export "the destination already exists, choose a new folder: $folder" }
    }
    $inside = "$Destination\".StartsWith("$Source\", [StringComparison]::OrdinalIgnoreCase)
    for ($dir = $Destination; $dir; $dir = [IO.Path]::GetDirectoryName($dir)) {
        if (Test-Path -LiteralPath (Join-Path $dir '.git')) { $inside = $true }
    }
    if ($inside) { Stop-Export "the destination must be outside the repository: $Destination" }

    if (Test-Checkout $Source) {
        $changed = @(Get-GitFields $Source 'status', '--porcelain', '-z', '--untracked-files=no', '--no-renames' |
            ForEach-Object { $_.Substring(3) } | Where-Object { Test-Listed $_ })
        if ($changed.Count) {
            $changed | ForEach-Object { Say "ERROR: not committed: $_" }
            Stop-Export 'commit or undo the changes to these listed files first'
        }
        $commit = & git -C $Source rev-parse HEAD
        if ($LASTEXITCODE -ne 0) { Stop-Export "git found no commit in $Source" }
    }

    $tracked = @(Get-TreeFiles $Source)
    $selected = @{}
    foreach ($file in $tracked) { if (Test-Listed $file) { $selected[$file] = $true } }
    foreach ($name in $listedFiles.Keys) {
        if (!$selected.ContainsKey($name)) { $problems += "allow list line $($listedFiles[$name]): not a tracked file: $name" }
    }
    foreach ($folder in $listedFolders) {
        if (!@($selected.Keys | Where-Object { $_.StartsWith($folder, [StringComparison]::OrdinalIgnoreCase) }).Count) {
            $problems += "allow list: folder holds no tracked code files: $folder"
        }
    }
    if ($problems.Count) { $problems | ForEach-Object { Say "ERROR: $_" }; exit 3 }
    $leftOut = @($tracked | Where-Object { !$selected.ContainsKey($_) } | Sort-Object)

    [void][IO.Directory]::CreateDirectory($working)
    foreach ($file in $selected.Keys) {
        $to = Join-Tree $working $file
        [void][IO.Directory]::CreateDirectory([IO.Path]::GetDirectoryName($to))
        [IO.File]::Copy((Join-Tree $Source $file), $to)
    }
    $root = $working
    $files = @($selected.Keys)   # scan exactly what was copied
} else {
    $root = $Source
    $files = @(Get-TreeFiles $root)
}
if (!$files.Count) { Stop-Export "nothing to scan in $root" }

# ---- scan ----
$findings = New-Object Collections.ArrayList

function Add-Finding([string]$File, [int]$Line, [string]$Kind, [string]$Detail) {
    if ($Detail.Length -gt 120) { $Detail = $Detail.Substring(0, 120) + '...' }
    [void]$findings.Add([pscustomobject]@{ File = $File; Line = $Line; Kind = $Kind; Detail = $Detail })
}

# Reports each kind once per line, naming every different match.
function Test-Line([string]$File, [int]$Number, [string]$Text, $Rules) {
    $hits = [ordered]@{}
    foreach ($rule in $Rules) {
        foreach ($match in $rule.Regex.Matches($Text)) {
            $value = $match.Value
            if ($rule.Split) {
                # Only a really split match that does not run into a longer ordinary word.
                $after = $match.Index + $match.Length
                if ($value -notmatch '[ _-]' -or ($match.Index -and $Text[$match.Index - 1] -match '[A-Za-z]') -or
                    ($after -lt $Text.Length -and $Text[$after] -cmatch '[a-z]')) { continue }
            }
            if (@($exempt | Where-Object { $_.Kind -eq $rule.Kind -and $_.Regex.IsMatch($value) }).Count) { continue }
            if ($rule.Kind -eq 'private-name') {
                # Show the whole identifier around the match.
                $from = $match.Index; $end = $match.Index + $match.Length
                while ($from -gt 0 -and $Text[$from - 1] -match '\w') { $from-- }
                while ($end -lt $Text.Length -and $Text[$end] -match '\w') { $end++ }
                $value = $Text.Substring($from, $end - $from)
            }
            if (!$hits.Contains($rule.Kind)) { $hits[$rule.Kind] = New-Object Collections.ArrayList }
            if ($hits[$rule.Kind] -cnotcontains $value) { [void]$hits[$rule.Kind].Add($value) }
        }
    }
    foreach ($kind in $hits.Keys) { Add-Finding $File $Number $kind ($hits[$kind] -join ', ') }
}

$sha = [Security.Cryptography.SHA256]::Create()
foreach ($file in ($files | Sort-Object)) {
    if (!$Destination -and !(Test-Listed $file)) { Add-Finding $file 0 'not-listed' 'not on the allow list' }
    foreach ($rule in $pathRules) {
        if ($rule.Kind -eq 'image' -and $pinned.ContainsKey($file)) { continue }
        if ($rule.Regex.IsMatch($file)) { Add-Finding $file 0 $rule.Kind 'this file must not be public' }
    }
    Test-Line $file 0 $file $textRules
    $bytes = [IO.File]::ReadAllBytes((Join-Tree $root $file))
    if ($pinned.ContainsKey($file)) {
        $actual = [BitConverter]::ToString($sha.ComputeHash($bytes)).Replace('-', '').ToLowerInvariant()
        if ($actual -ne $pinned[$file]) { Add-Finding $file 0 'image' "changed picture, its bytes are now sha256=$actual" }
        continue
    }
    if ([Array]::IndexOf($bytes, [byte]0) -ge 0) { Add-Finding $file 0 'binary' 'binary content cannot be checked'; continue }
    # Every rule runs on every line, so that ^ and $ in a private rule mean the line.
    $lines = [Text.Encoding]::UTF8.GetString($bytes).Split("`n")
    for ($i = 0; $i -lt $lines.Count; $i++) { Test-Line $file ($i + 1) $lines[$i].TrimEnd("`r") $textRules }
}

# ---- report ----
if ($Destination) {
    if (!$findings.Count -and $privateCount) { [IO.Directory]::Move($working, $Destination); $root = $Destination }
    Say "Copied $($files.Count) files to $root"
    if ($commit) { Say "Exported commit: $commit" }
} else { Say "Scanned $($files.Count) tracked files in $root" }
if ($leftOut.Count) {
    Say "Left private, tracked files the allow list does not cover: $($leftOut.Count)"
    # A folder from which nothing was copied is one line with its count.
    $used = @{}
    foreach ($file in $files) {
        for ($i = $file.IndexOf('/'); $i -ge 0; $i = $file.IndexOf('/', $i + 1)) { $used[$file.Substring(0, $i + 1)] = $true }
    }
    $summary = [ordered]@{}
    foreach ($file in $leftOut) {
        $key = $file
        for ($i = $file.IndexOf('/'); $i -ge 0; $i = $file.IndexOf('/', $i + 1)) {
            if (!$used.ContainsKey($file.Substring(0, $i + 1))) { $key = $file.Substring(0, $i + 1); break }
        }
        $summary[$key] = 1 + $summary[$key]
    }
    foreach ($key in $summary.Keys) {
        $count = if ($key.EndsWith('/')) { " ($($summary[$key]) files)" } else { '' }
        Say "  left: $key$count"
    }
}
$checked = if ($privateCount) { "Private names: checked, $privateCount rules." }
    else { "Private names: NOT CHECKED. No rules found in $PrivateNames" }

if ($findings.Count) {
    foreach ($item in $findings) {
        $place = if ($item.Line) { "$($item.File):$($item.Line)" } else { $item.File }
        Say "${place}: $($item.Kind): $($item.Detail)"
    }
    Say "FAIL: $($findings.Count) findings in $(@($findings | Group-Object File).Count) files."
    foreach ($group in ($findings | Group-Object Kind | Sort-Object Name)) { Say "  $($group.Name): $($group.Count)" }
    Say $checked
    if ($Destination) { Say "Do not publish $working" }
    exit 1
}
if (!$privateCount) {
    Say 'INCOMPLETE, NOT A CLEAN RESULT: the general rules found nothing, but private names were not checked.'
    Say $checked
    if ($Destination) { Say "Do not publish $working" }
    exit 2
}
Say 'PASS: no findings.'
Say $checked
exit 0
