# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
param(
    [Parameter(Mandatory)][string]$EngineRoot,
    [Parameter(Mandatory)][string]$HostRoot,
    [ValidateSet("WireTest")][string]$ProjectName = "WireTest",
    [ValidateSet("Both","Recorder","Bridge")][string]$Profile="Both",
    [ValidatePattern('^[0-9]+\.[0-9]+\.[0-9]+$')][string]$CompilerVersion
)
$ErrorActionPreference = 'Stop'
$project = (Resolve-Path -LiteralPath "$HostRoot/$ProjectName.uproject").Path
$null = & "$PSScriptRoot/Get-EngineAssociation.ps1" -EngineRoot $EngineRoot -Project $project
$plugin = Join-Path $HostRoot 'Plugins/PawnWire'
function Get-SourceHash {
    $found = @{}
    if (Test-Path -LiteralPath "$plugin/Source") {
        Get-ChildItem -LiteralPath "$plugin/Source" -Recurse -File | ForEach-Object { $found[$_.FullName] = (Get-FileHash -LiteralPath $_.FullName).Hash }
    }
    $found
}
$before = Get-SourceHash
& "$PSScriptRoot/../install/Stage-Profile.ps1" -Destination $plugin -Profile $Profile -TestHost
& "$PSScriptRoot/Add-TestFixtures.ps1" -Plugin $plugin
# A copied file keeps its date. Unreal compiles only what is newer than the last build, so it would miss a file that went
# back to an older version, for example from another checkout.
$after = Get-SourceHash
foreach ($file in $after.Keys) {
    if ($before[$file] -ne $after[$file]) { [IO.File]::SetLastWriteTimeUtc($file, [DateTime]::UtcNow) }
}
$compilerArgs = @()
if ($CompilerVersion) { $compilerArgs = @("-CompilerVersion=$CompilerVersion") }
& "$EngineRoot/Engine/Build/BatchFiles/Build.bat" UnrealEditor Win64 Development "-Project=$project" @compilerArgs -WaitMutex -NoHotReloadFromIDE -MaxParallelActions=4
if ($LASTEXITCODE) { throw "UnrealBuildTool exited with code $LASTEXITCODE" }
