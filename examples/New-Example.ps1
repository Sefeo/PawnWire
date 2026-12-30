# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
# Builds an Unreal project from your own engine's templates, with PawnWire and one or more examples in it.
#   .\examples\New-Example.ps1 -EngineRoot 'C:\Program Files\Epic Games\UE_5.9' -Destination C:\Temp\PWCar -Genre car
# Nothing of Epic's is part of PawnWire. The files are copied from your engine and not changed.
param(
    [Parameter(Mandatory)][string]$EngineRoot,
    [Parameter(Mandatory)][string]$Destination,
    [Parameter(Mandatory)][ValidateSet('minimal','car','combat','strategy','groups')][string[]]$Genre,
    [switch]$NoBuild,
    [switch]$TemplateOnly,
    [ValidatePattern('^14\.(?!51\.)[0-9]+\.[0-9]+$')][string]$CompilerVersion
)
$ErrorActionPreference = 'Stop'
if (Test-Path -LiteralPath $Destination) { throw 'Use a new destination path.' }
$association = & "$PSScriptRoot/../tools/Get-EngineAssociation.ps1" -EngineRoot $EngineRoot
$templates = Join-Path $EngineRoot 'Templates'
$packs = Join-Path $templates 'TemplateResources'
# Each level's own template, the shared content it uses, and the variant that holds the level.
$recipes = @{
    minimal  = @{ Template='TP_ThirdPersonBP'; Packs='High/LevelPrototyping','High/Characters','High/Input'
                  Map='/Game/ThirdPerson/Lvl_ThirdPerson' }
    car      = @{ Template='TP_VehicleAdvBP'; Packs='Standard/Vehicles','High/Input'
                  Map='/Game/VehicleTemplate/Maps/Lvl_VehicleBasic' }
    combat   = @{ Template='TP_ThirdPersonBP'; Packs='High/LevelPrototyping','High/Characters','High/Input'
                  Variant='Variant_Combat'; Map='/Game/Variant_Combat/Lvl_Combat' }
    strategy = @{ Template='TP_TopDownBP'; Packs='High/LevelPrototyping','High/Characters','High/Input','Standard/Cursor'
                  Variant='Variant_Strategy'; Map='/Game/Variant_Strategy/LVL_Strategy' }
    groups   = @{ Template='TP_ThirdPersonBP'; Packs='High/LevelPrototyping','High/Characters','High/Input'
                  Map='/Game/ThirdPerson/Lvl_ThirdPerson' }
}
$Genre = @($Genre | Select-Object -Unique)
# Look for everything first. A project with a missing part would build for minutes and then show an empty level.
$missing = foreach ($name in $Genre) {
    $recipe = $recipes[$name]
    $template = "$templates/$($recipe.Template)"
    $needed = @("$template/$($recipe.Template).uproject", "$template/Config/DefaultEngine.ini", "$template/Content/*")
    $needed += foreach ($pack in $recipe.Packs) { "$packs/$pack/Content/*" }
    if ($recipe.Variant) { $needed += "$packs/Standard/$($recipe.Variant)/Content/*" }
    $level = if ($recipe.Variant) {
        "$packs/Standard/$($recipe.Variant)/Content/$(Split-Path -Leaf $recipe.Map).umap"
    } else { "$template/Content/$($recipe.Map.Substring(6)).umap" }
    if (!(Test-Path -LiteralPath $level -PathType Leaf)) { $level }
    $needed | Where-Object { !(Test-Path -Path $_) }
}
if ($missing) {
    $list = ($missing | Select-Object -Unique) -replace '/\*$' -join ', '
    throw "This engine lacks: $list. Add 'Templates and Feature Packs' in the Epic Games Launcher."
}
function Copy-Into([string]$From, [string]$To) {
    New-Item -ItemType Directory -Force -Path $To | Out-Null
    Copy-Item -Recurse -Force -Path "$From/*" -Destination $To
}

# The first example supplies the project settings. The others only add sections that it does not have.
$root = (New-Item -ItemType Directory -Path $Destination).FullName
New-Item -ItemType Directory -Path "$root/Config","$root/Plugins" | Out-Null
$first = $recipes[$Genre[0]]
Copy-Item -Path "$templates/$($first.Template)/Config/Default*.ini" -Destination "$root/Config"
$engineIni = "$root/Config/DefaultEngine.ini"
$settings = (Get-Content -Raw -LiteralPath $engineIni) -replace '(?m)^((EditorStartupMap|GameDefaultMap)=).*$', "`${1}$($first.Map)"
$project = [ordered]@{ FileVersion=3; EngineAssociation=$association; Plugins=@() }
foreach ($name in $Genre) {
    $recipe = $recipes[$name]
    $template = "$templates/$($recipe.Template)"
    foreach ($plugin in (Get-Content -Raw "$template/$($recipe.Template).uproject" | ConvertFrom-Json).Plugins) {
        if ($project.Plugins.Name -notcontains $plugin.Name) { $project.Plugins += $plugin }
    }
    foreach ($section in [regex]::Matches((Get-Content -Raw "$template/Config/DefaultEngine.ini"), '(?ms)^(\[[^\]]+\]).*?(?=^\[|\z)')) {
        if (!$settings.Contains($section.Groups[1].Value)) { $settings += "`r`n" + $section.Value }
    }
    Copy-Into "$template/Content" "$root/Content"
    foreach ($pack in $recipe.Packs) { Copy-Into "$packs/$pack/Content" "$root/Content/$(Split-Path -Leaf $pack)" }
    if ($recipe.Variant) {
        Copy-Into "$packs/Standard/$($recipe.Variant)/Content" "$root/Content/$($recipe.Variant)"
        foreach ($kind in '__ExternalActors__','__ExternalObjects__') {
            # Only levels that keep each actor in its own file have these.
            $from = "$packs/Standard/$($recipe.Variant)/$kind"
            if (Test-Path -LiteralPath $from) { Copy-Into $from "$root/Content/$kind/$($recipe.Variant)" }
            else { Write-Warning "$from does not exist. If this level stores its actors there, it will look empty." }
        }
    }
    # The adapter: a plugin, or JSON files for the project's .pawnwire folder. An example may bring its game too.
    foreach ($plugin in Get-ChildItem -Path "$PSScriptRoot/$name/*/*.uplugin") {
        # Content-only Shipping stages default-enabled descriptors unless the project restricts them.
        if ($name -in 'combat','car','strategy') {
            $project.Plugins += [ordered]@{Name=$plugin.BaseName; Enabled=$true; Optional=$true; TargetAllowList=@('Editor')}
        }
        if (!$TemplateOnly) { Copy-Item -Recurse -LiteralPath $plugin.Directory.FullName -Destination "$root/Plugins" }
    }
    if ($TemplateOnly) { continue }
    if (Test-Path -LiteralPath "$PSScriptRoot/$name/adapters") {
        Copy-Into "$PSScriptRoot/$name/adapters" "$root/.pawnwire/adapters"
    }
}
[IO.File]::WriteAllText($engineIni, $settings)
[IO.File]::WriteAllText("$root/PawnWireExample.uproject", ($project | ConvertTo-Json -Depth 10))
if ($TemplateOnly) {
    Write-Output "Template project: $root\PawnWireExample.uproject"
    return
}
& "$PSScriptRoot/../install/Stage-Profile.ps1" -Destination "$root/Plugins/PawnWire" -Profile Both

if (!$NoBuild) {
    $compilerArgs = @()
    if ($CompilerVersion) { $compilerArgs = @("-CompilerVersion=$CompilerVersion") }
    & "$EngineRoot/Engine/Build/BatchFiles/Build.bat" UnrealEditor Win64 Development "-Project=$root/PawnWireExample.uproject" @compilerArgs -WaitMutex -NoHotReloadFromIDE -MaxParallelActions=4
    if ($LASTEXITCODE) { throw "UnrealBuildTool exited with code $LASTEXITCODE" }
}
Write-Output "Project: $root\PawnWireExample.uproject"
foreach ($name in $Genre) { Write-Output "Level for ${name}: $($recipes[$name].Map)" }
