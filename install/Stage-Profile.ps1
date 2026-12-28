# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
param(
    [Parameter(Mandatory)][string]$Destination,
    [ValidateSet("Both","Recorder","Bridge")][string]$Profile="Both",
    [switch]$TestHost
)
$ErrorActionPreference='Stop'
$Profile=@('Both','Recorder','Bridge') -eq $Profile | Select-Object -First 1
$source="$PSScriptRoot/../PawnWire"
$descriptor=Get-Content -Raw "$source/PawnWire.uplugin" | ConvertFrom-Json
$descriptor.Modules=@($descriptor.Modules | Where-Object {
    $Profile -eq 'Both' -or $_.Name -in 'PawnWire',"PawnWire$Profile"
})
$stamp="$Destination/profile.json"
if(Test-Path -LiteralPath $Destination) {
    if(!$TestHost -or !(Test-Path -LiteralPath $stamp)) {throw 'Choose a fresh plugin destination.'}
    $existing=Get-Content -LiteralPath $stamp -Raw|ConvertFrom-Json
    if(!$existing.testHost -or $existing.profile -ne $Profile) {throw 'Use a fresh host for each profile.'}
}
New-Item -ItemType Directory -Force "$Destination/Source" |Out-Null
foreach($module in $descriptor.Modules.Name) {
    Copy-Item -Force -Recurse -LiteralPath "$source/Source/$module" -Destination "$Destination/Source"
}
if(Test-Path -LiteralPath "$source/Resources") {
    Copy-Item -Force -Recurse -LiteralPath "$source/Resources" -Destination $Destination
}
$descriptor |ConvertTo-Json -Depth 10|Set-Content -LiteralPath "$Destination/PawnWire.uplugin"
@{profile=$Profile;modules=$descriptor.Modules.Name;testHost=[bool]$TestHost} |ConvertTo-Json|Set-Content -LiteralPath $stamp
