# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
param(
    [Parameter(Mandatory)][string]$Plugin,
    [Parameter(Mandatory)][string]$Destination,
    [string]$EngineRoot,
    [switch]$TestHost
)
$ErrorActionPreference='Stop'
if(Test-Path -LiteralPath $Destination) {throw 'Choose a fresh plugin destination.'}
$stamp=Get-Content -LiteralPath "$Plugin/profile.json" -Raw|ConvertFrom-Json
if($stamp.testHost -ne [bool]$TestHost) {throw 'Test host and distribution artifacts cannot be mixed.'}
$expected=switch($stamp.profile) {
    Both {'PawnWire','PawnWireBridge','PawnWireRecorder'}
    Recorder {'PawnWire','PawnWireRecorder'}
    Bridge {'PawnWire','PawnWireBridge'}
    default {throw 'Unknown build profile'}
}
$descriptor=Get-Content -LiteralPath "$Plugin/PawnWire.uplugin" -Raw|ConvertFrom-Json
$bin="$Plugin/Binaries/Win64"
$map=Get-Content -LiteralPath "$bin/UnrealEditor.modules" -Raw|ConvertFrom-Json
if(!$map.BuildId){throw 'Missing engine build ID'}
if($EngineRoot){
    $engineMap=Get-Content -Raw -LiteralPath "$EngineRoot/Engine/Binaries/Win64/UnrealEditor.modules" | ConvertFrom-Json
    if($map.BuildId -cne $engineMap.BuildId){throw 'Prebuilt engine build ID mismatch'}
}
foreach($names in @($stamp.modules),@($descriptor.Modules.Name),@($map.Modules.PSObject.Properties.Name),@((Get-ChildItem "$bin/*.dll").BaseName -replace '^UnrealEditor-','')) {
    if(Compare-Object $expected $names -CaseSensitive) {throw "Unexpected module list $names"}
}
foreach($module in $expected) {
    if($map.Modules.$module -cne "UnrealEditor-$module.dll") {throw "Unexpected DLL for $module"}
}
$target=New-Item -ItemType Directory "$Destination/Binaries/Win64"
Copy-Item -LiteralPath "$bin/UnrealEditor.modules" -Destination $target
foreach($module in $expected) {
    Copy-Item -LiteralPath "$bin/UnrealEditor-$module.dll" -Destination $target
}
Copy-Item -LiteralPath "$Plugin/PawnWire.uplugin","$Plugin/profile.json" -Destination $Destination
if(Test-Path -LiteralPath "$Plugin/Resources") {Copy-Item -Recurse -LiteralPath "$Plugin/Resources" -Destination $Destination}
Write-Output "Staged $($stamp.profile) for engine build $($map.BuildId) with $expected"
