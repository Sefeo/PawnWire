# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
param(
    [Parameter(Mandatory)][string]$EngineRoot,
    [Parameter(Mandatory)][string]$Destination,
    [switch]$WithMCP,
    [switch]$Full
)
$ErrorActionPreference = 'Stop'
if ($Full) { $WithMCP = $true }
if (Test-Path -LiteralPath $Destination) { throw 'Use a new, empty destination path.' }
$templates = Join-Path $EngineRoot 'Templates'
$template = Join-Path $templates 'TP_ThirdPersonBP'
$file = Join-Path $template 'TP_ThirdPersonBP.uproject'
$project = Get-Content -Raw -LiteralPath $file | ConvertFrom-Json
$project.EngineAssociation = '5.9'
$project.Plugins += @(
    @{ Name = 'ModelContextProtocol'; Enabled = [bool]$WithMCP },
    @{ Name = 'AllToolsets'; Enabled = [bool]$WithMCP }
)
# UE 5.9 enables MCP as a dependency of the default AI Assistant plugin.
if (!$WithMCP) { $project.Plugins += @{ Name = 'AIAssistant'; Enabled = $false } }
# -Full puts Epic's car and combat maps and the example adapters in one project, so one editor covers them all.
# See docs/playtests.md.
if ($Full) {
    $project.Plugins += foreach ($name in 'ChaosVehiclesPlugin','GameplayAbilities','CommonUI') { @{ Name = $name; Enabled = $true } }
}
$root = New-Item -ItemType Directory -Path $Destination
$project | ConvertTo-Json -Depth 10 | Set-Content -Encoding utf8 -LiteralPath "$root/WireTest.uproject"
Copy-Item -Recurse -LiteralPath "$template/Content" -Destination $root
New-Item -ItemType Directory -Path "$root/Config","$root/Plugins" | Out-Null
Copy-Item -Path "$template/Config/Default*.ini" -Destination "$root/Config"
if ($WithMCP) {
    Add-Content -LiteralPath "$root/Config/DefaultEditorPerProjectUserSettings.ini" -Value @"

[/Script/ModelContextProtocol.ModelContextProtocolSettings]
bAutoStartServer=True
ServerPortNumber=18591
"@
}
foreach ($pack in 'Characters','LevelPrototyping','Input') {
    Copy-Item -Recurse -LiteralPath "$templates/TemplateResources/High/$pack/Content" -Destination "$root/Content/$pack"
}
if ($Full) {
    $extra = "$templates/TemplateResources/Standard"
    Copy-Item -Recurse -LiteralPath "$extra/Vehicles/Content" -Destination "$root/Content/Vehicles"
    Copy-Item -Recurse -LiteralPath "$templates/TP_VehicleAdvBP/Content/VehicleTemplate" -Destination "$root/Content"
    Copy-Item -Recurse -LiteralPath "$extra/Variant_Combat/Content" -Destination "$root/Content/Variant_Combat"
    foreach ($kind in '__ExternalActors__','__ExternalObjects__') {
        Copy-Item -Recurse -LiteralPath "$templates/TP_VehicleAdvBP/Content/$kind/VehicleTemplate" -Destination "$root/Content/$kind"
        Copy-Item -Recurse -LiteralPath "$extra/Variant_Combat/$kind" -Destination "$root/Content/$kind/Variant_Combat"
    }
    $null = New-Item -ItemType Directory -Force -Path "$root/Plugins","$root/.pawnwire/adapters"
    Copy-Item -Recurse -LiteralPath "$PSScriptRoot/../tests/WireExample" -Destination "$root/Plugins"
    Copy-Item -Path "$PSScriptRoot/../examples/minimal/adapters/*.json" -Destination "$root/.pawnwire/adapters"
}
Write-Output "$root/WireTest.uproject"
