# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
# Adds the native test fixtures and the test host marker to a plugin staged with -TestHost.
# Build-TestHost.ps1 runs this. An install never contains tests/.
param([Parameter(Mandatory)][string]$Plugin)
$ErrorActionPreference='Stop'
$stamp=Get-Content -LiteralPath "$Plugin/profile.json" -Raw|ConvertFrom-Json
if(!$stamp.testHost){throw 'Test fixtures go into a test host only.'}
foreach($module in $stamp.modules) {
    if($module -eq 'PawnWire') {
        $marker="$Plugin/Source/PawnWire/Private/TestHost.marker"
        if (!(Test-Path $marker)) { Set-Content $marker 'Disposable test host' }
        continue
    }
    $feature=$module.Substring(8)
    $private="$Plugin/Source/$module/Private"
    Copy-Item -Force -LiteralPath "$PSScriptRoot/../tests/native/TestRecorder.inl" -Destination "$private/TestRecorder.inl"
    Copy-Item -Force "$PSScriptRoot/../tests/native/$feature/*" -Destination $private
    if (!(Test-Path "$private/TestHost.marker")) { Set-Content "$private/TestHost.marker" 'Disposable test host' }
}
