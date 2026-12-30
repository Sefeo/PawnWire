# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
# For development projects. Release support is decided by the installer.
param(
    [Parameter(Mandatory)][string]$EngineRoot,
    [string]$Project
)
$ErrorActionPreference = 'Stop'
$version = Get-Content -Raw -LiteralPath "$EngineRoot/Engine/Build/Build.version" | ConvertFrom-Json
foreach ($field in 'MajorVersion','MinorVersion','PatchVersion') {
    if (($version.$field -isnot [int] -and $version.$field -isnot [long]) -or $version.$field -lt 0) {
        throw "Invalid $field in Build.version"
    }
}
$association = "$($version.MajorVersion).$($version.MinorVersion)"
if ($Project) {
    $hint = (Get-Content -LiteralPath $Project -Raw | ConvertFrom-Json).EngineAssociation
    if ($hint -match '^\d+\.\d+$' -and $hint -ne $association) {
        throw "Project uses Unreal Engine $hint but the selected engine is $association. Use separate hosts."
    }
}
$association
