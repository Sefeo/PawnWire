# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
param([Parameter(Mandatory)][string]$EngineRoot,[Parameter(Mandatory)][string]$HostRoot,[switch]$PressureOnly)
$ErrorActionPreference='Stop'
. "$PSScriptRoot/ReportBlock.ps1"
$project=(Resolve-Path "$HostRoot/WireTest.uproject").Path
$profile=Get-Content -Raw "$HostRoot/Plugins/PawnWire/profile.json" | ConvertFrom-Json
if(!$profile.testHost -or $profile.profile -notin 'Recorder','Both'){throw 'Requires a disposable Recorder or Both test build'}
$store=New-Item -ItemType Directory -Path "$HostRoot/Writer-$([guid]::NewGuid())"
$clips=New-Item -ItemType Directory -Path "$store/PawnWire/Clips"
Copy-Item -Recurse -LiteralPath "$PSScriptRoot/../tests/fixtures/Clips/0123456789abcdef" -Destination $clips
Push-Location "$PSScriptRoot/.."
try {
    $phases=if($PressureOnly){'pressure'}else{'block','manifest','quota'}
    foreach($phase in $phases){
        $log="$store/$phase.log"
        $argsList=@(
            ('"'+$project+'"')
            '-DisablePlugins=AIAssistant,ModelContextProtocol,AllToolsets'
            '-game -nullrhi -unattended -nosound -nosplash -NoLiveCoding -NoSourceControl -NoP4'
            '-PawnWireMode=Recorder -PawnWireHistory=Lite -PawnWireTestHost -PawnWireRecorderSmoke'
            if($phase -eq 'pressure'){'-PawnWirePressure'}elseif($phase -eq 'quota'){'-PawnWireQuotaSmoke'}else{'-PawnWireWriterSmoke'}
            if($phase -eq 'manifest'){'-PawnWireFailManifest'}
            '-ExecCmds="t.MaxFPS 60"'
            ('-abslog="'+$log+'"')
            $ReportBlock
        )
        # The child inherits this. Start-Process -Environment would need PowerShell 7.
        $oldStore=$env:LOCALAPPDATA
        $env:LOCALAPPDATA=$store.FullName
        try { $process=Start-Process -WindowStyle Hidden -PassThru "$EngineRoot/Engine/Binaries/Win64/UnrealEditor.exe" -ArgumentList $argsList } finally { $env:LOCALAPPDATA=$oldStore }
        Wait-ReportBlock $process
        if(!$process.WaitForExit(180000) -or $process.ExitCode){throw "Editor failed, inspect $log"}
        if($phase -eq 'pressure'){
            $hit=Select-String -LiteralPath $log -Pattern 'PW_PRESSURE PASS ticks=\d+ peak=\d+ queued=0'
            if(!$hit){throw "Pressure check failed, inspect $log"}
            Write-Output $hit.Line
        } elseif($phase -eq 'quota'){
            if(!(Select-String -LiteralPath $log -Pattern 'PW_QUOTA [0-9a-f]{16} quota queued=0' -Quiet) -or
               !(Select-String -LiteralPath $log -SimpleMatch 'PW_INTERRUPTED queued=0' -Quiet)){
                throw "Quota failure or tail interruption missing, inspect $log"
            }
        } elseif(!(Select-String -LiteralPath $log -Pattern "PW_FAULT [0-9a-f]{16} ${phase}_write_failed queued=0" -Quiet) -or
           !(Select-String -LiteralPath $log -SimpleMatch 'PW_RECOVERED queued=0' -Quiet)){
            throw "Missing failure or recovery, inspect $log"
        }
        $services='PawnWire: local session ready|Mounting .* plugin (ModelContextProtocol|AllToolsets)$|InternalLoadLibrary: .(ModelContextProtocol|AllToolsets).'
        if(Select-String -LiteralPath $log -Pattern $services -Quiet){
            throw "Unexpected live service or toolset, inspect $log"
        }
        py -3 -m tests.writer_fault $phase $clips.FullName
        if($LASTEXITCODE){throw "Clip verification failed, inspect $store"}
    }
} finally {
    Pop-Location
}
