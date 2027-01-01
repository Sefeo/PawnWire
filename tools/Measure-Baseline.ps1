# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
param([Parameter(Mandatory)][string]$EngineRoot,[Parameter(Mandatory)][string]$HostRoot)
$ErrorActionPreference='Stop'
. "$PSScriptRoot/ReportBlock.ps1"
$project=(Resolve-Path "$HostRoot/WireTest.uproject").Path
$profile=(Get-Content -Raw "$HostRoot/Plugins/PawnWire/profile.json" | ConvertFrom-Json).profile
if($profile -notin 'Recorder','Bridge','Both'){throw 'Missing staged profile'}
foreach ($case in ([ordered]@{
    absent='-DisablePlugins=PawnWire,AIAssistant,ModelContextProtocol,AllToolsets'
    idle=''
    lite='-PawnWireHistory=Lite'
    live='-PawnWire -PawnWireHistory=Off'
    both='-PawnWire -PawnWireHistory=Lite'
}).GetEnumerator()) {
    $disable=if($case.Key -ne 'absent'){'-DisablePlugins=AIAssistant,ModelContextProtocol,AllToolsets'}else{''}
    $log="$HostRoot/$($case.Key)-$([guid]::NewGuid()).log"
    $argsList=@(('"' + $project + '"'),'-game -nullrhi -unattended -nosound -nosplash -NoLiveCoding -NoSourceControl -NoP4 -forcelogflush -seconds=30 -ExecCmds="t.MaxFPS 60"',$case.Value,$disable,$ReportBlock,('-abslog="'+$log+'"'))
    $proc=Start-Process -WindowStyle Hidden -PassThru "$EngineRoot/Engine/Binaries/Win64/UnrealEditor.exe" -ArgumentList $argsList
    Wait-ReportBlock $proc
    $cpu=$null
    while (!$proc.WaitForExit(250)) {
        if ((Get-Date)-$proc.StartTime -gt [timespan]::FromMinutes(4)) { throw "Timeout $log" }
        $proc.Refresh()
        $modules=@($proc.Modules.ModuleName -like 'UnrealEditor-PawnWire*.dll')
        if ($null -eq $cpu -and (Test-Path $log) -and (Select-String -LiteralPath $log -SimpleMatch 'Engine is initialized' -Quiet)) {
            $cpu=$proc.TotalProcessorTime
            $start=Get-Date
        }
        if ($null -ne $cpu -and ((Get-Date)-$start).TotalSeconds -lt 9) {
            $elapsed=((Get-Date)-$start).TotalSeconds
            $cost=($proc.TotalProcessorTime-$cpu).TotalSeconds
            $peak=$proc.PeakWorkingSet64
            $loaded=$modules -join ','
        }
    }
    if ($proc.ExitCode -or $null -eq $cpu -or $elapsed -lt 8) { throw "Invalid run $log $cpu $elapsed $($proc.ExitCode)" }
    if(Select-String -LiteralPath $log -Pattern 'Mounting .* plugin (ModelContextProtocol|AllToolsets)$' -Quiet){
        throw "Unexpected toolset dependency $log"
    }
    $live=Select-String -LiteralPath $log -SimpleMatch 'PawnWire: local session ready' -Quiet
    $expected=@()
    if($case.Key -ne 'absent'){
        $expected+='UnrealEditor-PawnWire.dll'
        if($profile -ne 'Recorder'){$expected+='UnrealEditor-PawnWireBridge.dll'}
        if($profile -ne 'Bridge'){$expected+='UnrealEditor-PawnWireRecorder.dll'}
    }
    if ($live -ne ($profile -ne 'Recorder' -and $case.Key -in 'live','both') -or (Compare-Object $expected @($loaded -split ',' | Where-Object {$_}))) {throw "Unexpected startup $log"}
    [pscustomobject]@{Profile=$profile;Mode=$case.Key;CpuSecondsPerSecond=[math]::Round($cost/$elapsed,3);PeakMiB=[math]::Round($peak/1MB);Live=$live;Modules=$loaded}
}
