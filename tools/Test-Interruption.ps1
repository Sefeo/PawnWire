# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
param([Parameter(Mandatory)][string]$EngineRoot,[Parameter(Mandatory)][string]$HostRoot)
$ErrorActionPreference='Stop'
$project=(Resolve-Path "$HostRoot/WireTest.uproject").Path
$profile=Get-Content -Raw "$HostRoot/Plugins/PawnWire/profile.json" | ConvertFrom-Json
if(!$profile.testHost -or $profile.profile -ne 'Recorder'){throw 'Requires a disposable Recorder build'}
$store=New-Item -ItemType Directory -Path "$HostRoot/Interrupt-$([guid]::NewGuid())"
$clips=New-Item -ItemType Directory -Path "$store/PawnWire/Clips"
$fixture="$PSScriptRoot/../tests/fixtures/Clips/0123456789abcdef"
Copy-Item -Recurse -LiteralPath $fixture -Destination $clips
foreach($phase in 'Unsaved','DuringTail','PauseBeforePublish','PauseAfterPublish'){
    $log="$store/$phase.log"
    $existing=@(Get-ChildItem -LiteralPath $clips.FullName -Directory | ForEach-Object Name)
    $argsList=@(
        ('"'+$project+'"')
        '-DisablePlugins=AIAssistant,ModelContextProtocol,AllToolsets'
        '-game -nullrhi -unattended -nosound -nosplash -NoLiveCoding -NoSourceControl -NoP4 -forcelogflush'
        '-PawnWireMode=Recorder -PawnWireHistory=Lite -PawnWireTestHost -PawnWireRecorderSmoke -PawnWireInterruption'
        "-PawnWire$phase"
        '-ExecCmds="t.MaxFPS 60"'
        ('-abslog="'+$log+'"')
    )
    # The child inherits this. Start-Process -Environment would need PowerShell 7.
    $oldStore=$env:LOCALAPPDATA
    $env:LOCALAPPDATA=$store.FullName
    try { $child=Start-Process -WindowStyle Hidden -PassThru "$EngineRoot/Engine/Binaries/Win64/UnrealEditor.exe" -ArgumentList $argsList } finally { $env:LOCALAPPDATA=$oldStore }
    $hit=$false
    while(!$child.WaitForExit(30) -and ((Get-Date)-$child.StartTime).TotalSeconds -lt 120){
        if(!(Test-Path $log) -or !(Select-String -LiteralPath $log -SimpleMatch 'PW_ROLLING_READY' -Quiet)){continue}
        $new=@(Get-ChildItem -LiteralPath $clips.FullName -Directory | Where-Object Name -NotIn $existing)
        if($phase -eq 'Unsaved'){
            if($new.Count){throw 'Unexpected unsaved clip'}
        }else{
            if($new.Count -ne 1){continue}
            $dir=$new[0].FullName
            if($phase -eq 'DuringTail' -and !(Test-Path "$dir/blocks.bin.part")){continue}
            if($phase -eq 'PauseBeforePublish' -and !(Test-Path "$dir/manifest.json.part")){continue}
            if($phase -eq 'PauseAfterPublish' -and !(Test-Path "$dir/manifest.json")){continue}
        }
        # Terminate only this script's disposable child at the observed boundary.
        $child.Kill()
        if(!$child.WaitForExit(15000)){throw 'Child failed to exit'}
        $hit=$true
        break
    }
    if(!$hit){
        if(!$child.HasExited){$child.Kill(); $child.WaitForExit(15000) | Out-Null}
        throw "Missed boundary $phase in $log"
    }
    foreach($file in Get-ChildItem -LiteralPath $fixture -File){
        if((Get-FileHash $file.FullName).Hash -ne (Get-FileHash "$clips/0123456789abcdef/$($file.Name)").Hash){throw 'Existing clip changed'}
    }
    if($phase -ne 'Unsaved'){
        $row=& "$PSScriptRoot/Inspect-ClipStore.ps1" -Root $clips.FullName | Where-Object Id -EQ $new[0].Name
        $expected=if($phase -eq 'PauseAfterPublish'){'indexed'}else{'unpublished'}
        if($row.Status -ne $expected -or (Test-Path "$dir/shared.json")){throw "Unexpected publication state $dir"}
        if($expected -eq 'indexed'){
            Push-Location "$PSScriptRoot/.."
            try{
                py -3 -c "import sys,pathlib;from cli.clips import load,read_block;p=pathlib.Path(sys.argv[1]);m=load(p/'manifest.json');assert m['blocks'] and m['id']==p.name;[read_block(p,b) for b in m['blocks']]" $dir
                if($LASTEXITCODE){throw 'Incomplete published clip'}
            }finally{Pop-Location}
        }
    }
    Write-Output "PASS $phase $store"
}
