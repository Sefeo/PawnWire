# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
param(
    [Parameter(Mandatory)][string]$EngineRoot,
    [Parameter(Mandatory)][string]$Destination,
    [switch]$WithMCP,
    [switch]$Full,
    [switch]$WithMover
)
$ErrorActionPreference = 'Stop'
if (Test-Path -LiteralPath $Destination) { throw 'Use a new, empty destination path.' }
$association = & "$PSScriptRoot/Get-EngineAssociation.ps1" -EngineRoot $EngineRoot
$templates = Join-Path $EngineRoot 'Templates'
$template = Join-Path $templates 'TP_ThirdPersonBP'
$file = Join-Path $template 'TP_ThirdPersonBP.uproject'
$project = Get-Content -Raw -LiteralPath $file | ConvertFrom-Json
$project | Add-Member -Force NoteProperty EngineAssociation $association
$optional = 'ModelContextProtocol','AllToolsets','AIAssistant'
$required = @()
if ($Full) { $required = 'ChaosVehiclesPlugin','GameplayAbilities','CommonUI' }
if ($WithMover) { $required += 'MoverExamples' }
$plugins = @($project.Plugins | Where-Object { $_ -and $_.Name -notin $optional -and $_.Name -notin $required })
$available = @(Get-ChildItem -LiteralPath "$EngineRoot/Engine/Plugins" -Filter '*.uplugin' -Recurse -File |
    Where-Object { $_.BaseName -in $optional -or $_.BaseName -in $required } | Select-Object -ExpandProperty BaseName)
# Preserve full benchmark hosts on engines with stock tools. -WithMCP:$false opts out.
if ($Full -and !$PSBoundParameters.ContainsKey('WithMCP')) {
    $WithMCP = 'ModelContextProtocol' -in $available -and 'AllToolsets' -in $available
}
foreach ($name in $optional) {
    if ($WithMCP -and $name -eq 'AIAssistant') { continue }
    if ($name -in $available) { $plugins += @{ Name = $name; Enabled = [bool]$WithMCP } }
    elseif ($WithMCP) { throw "Requested -WithMCP but $name is missing from $EngineRoot" }
}
$project | Add-Member -Force NoteProperty Plugins $plugins
$needed = @("$template/Content/ThirdPerson/Lvl_ThirdPerson.umap","$template/Config/DefaultEngine.ini")
if ($WithMover) {
    $needed += "$EngineRoot/Engine/Plugins/Experimental/MoverExamples/Content/Maps/L_CharacterMovementBasics.umap"
}
foreach ($pack in 'Characters','LevelPrototyping','Input') {
    $needed += "$templates/TemplateResources/High/$pack/Content/*"
}
if ($Full) {
    $extra = "$templates/TemplateResources/Standard"
    $vehicle = "$templates/TP_VehicleAdvBP/Content"
    $needed += @("$extra/Vehicles/Content/*","$extra/Variant_Combat/Content/Lvl_Combat.umap",
                 "$vehicle/VehicleTemplate/Maps/Lvl_VehicleBasic.umap")
    foreach ($kind in '__ExternalActors__','__ExternalObjects__') {
        $needed += @("$vehicle/$kind/VehicleTemplate","$extra/Variant_Combat/$kind")
    }
}
foreach ($path in $needed) {
    if (!(Test-Path -Path $path)) { throw "Missing template input $path. Install Templates and Feature Packs." }
}
# -Full puts Epic's car and combat maps and the example adapters in one project, so one editor covers them all.
# See docs/playtests.md.
foreach ($name in $required) {
    if ($name -notin $available) { throw "Missing required full host plugin $name in $EngineRoot" }
    $project.Plugins += @{ Name = $name; Enabled = $true }
}
$root = New-Item -ItemType Directory -Path $Destination
$project | ConvertTo-Json -Depth 10 | Set-Content -Encoding utf8 -LiteralPath "$root/WireTest.uproject"
Copy-Item -Recurse -LiteralPath "$template/Content" -Destination $root
New-Item -ItemType Directory -Path "$root/Config","$root/Plugins" | Out-Null
Copy-Item -Path "$template/Config/Default*.ini" -Destination "$root/Config"
if ($WithMCP) {
    # UModelContextProtocolSettings moved to ModelContextProtocol in 5.9.
    $settingsModule = if ($association -eq '5.8') { 'ModelContextProtocolEngine' } else { 'ModelContextProtocol' }
    Add-Content -LiteralPath "$root/Config/DefaultEditorPerProjectUserSettings.ini" -Value @"

[/Script/$settingsModule.ModelContextProtocolSettings]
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
