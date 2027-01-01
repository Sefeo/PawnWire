# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
param([Parameter(Mandatory)][string]$EngineRoot,[Parameter(Mandatory)][string]$HostRoot,
      [ValidateRange(1,20)][int]$Minutes=10,[ValidateSet(30,60,120)][int]$Hz=30,
      [string[]]$Modes=@('Off','Lite','Sparse','Dense'),[string]$TrialRoot,[string]$CacheRoot,
      [switch]$Balanced,[ValidateRange(0,100)][int]$Cycles=0,[ValidateRange(0,3600)][int]$ChurnSeconds=0,
      [switch]$Replicated)
$ErrorActionPreference='Stop'
. "$PSScriptRoot/ReportBlock.ps1"
$project=(Resolve-Path "$HostRoot/WireTest.uproject").Path
$profile=Get-Content -Raw "$HostRoot/Plugins/PawnWire/profile.json" | ConvertFrom-Json
if(!$profile.testHost -or $profile.profile -ne 'Recorder'){throw 'Use a Recorder test host'}
if(!$TrialRoot){$TrialRoot="$HostRoot/PeerTrial-$([guid]::NewGuid())"}
if($CacheRoot){
    $cache=New-Item -Force -ItemType Directory -Path $CacheRoot
    if($cache.PSDrive.Free -lt 2GB){throw 'Insufficient local cache space'}
}
$seconds=$Minutes*60
if($Replicated -and ($Balanced -or $Cycles)){throw 'Run the listen-server comparison separately'}
if($Replicated){
    foreach($file in 'PeerTrial.inl','RecorderPIE.inl'){
        $staged="$HostRoot/Plugins/PawnWire/Source/PawnWireRecorder/Private/$file"
        if((Get-FileHash -LiteralPath $staged).Hash -ne (Get-FileHash -LiteralPath "$PSScriptRoot/../tests/native/Recorder/$file").Hash){
            throw 'Rebuild the Recorder test host with the current replication fixture'
        }
    }
}
if($Balanced -and $Cycles){throw "Select one workload"}
if($ChurnSeconds -and ($Cycles -ne 1 -or $ChurnSeconds%60)){throw "Churn requires one session and whole minutes"}
if($Balanced -and $Minutes -gt 10){throw "Balanced trials support up to ten minutes per arm"}
if($Balanced){$Modes=@("Off")}
if($Cycles){$Modes=@("Dense")}
foreach($mode in $Modes){
    if($mode -notin 'Off','Lite','Sparse','Dense'){throw 'Unknown trial'}
    if((Get-Item $HostRoot).PSDrive.Free -lt 1GB){throw 'Less than 1 GiB free on the test volume'}
    $history=if($mode -in 'Dense','Sparse'){'Full'}else{$mode}
    $dir=New-Item -ItemType Directory -Path "$TrialRoot/$mode"
    $argsList=@(
        ('"'+$project+'"')
        '-DisablePlugins=AIAssistant,ModelContextProtocol,AllToolsets'
        '-RenderOffscreen -unattended -nosound -nosplash -NoLiveCoding -NoSourceControl -NoP4 -LLM -FixedSeed'
        if($CacheRoot){
            '-DDC=(EnginePak=InstalledEnginePak,Local)'
            ('-LocalDataCachePath="'+$cache.FullName+'"')
        }
        if($Cycles){"-PawnWireTestHost -PawnWireMode=Recorder -PawnWireCycles=$Cycles -PawnWireChurn=$ChurnSeconds"}
        else{"-PawnWireTestHost -PawnWirePeerTrial -PawnWireMode=Recorder"}
        if($Balanced){"-PawnWireBalanced"}
        if($Replicated){"-PawnWireReplicatedTrial"}
        "-PawnWireHistory=$history -PawnWireTrialHz=$Hz -PawnWireTrialSeconds=$seconds"
        if($mode -eq 'Dense'){'-PawnWireTickSmoke'}
        ('-ExecCmds="t.MaxFPS '+$Hz+',r.VSync 0,r.ScreenPercentage 40,sg.ShadowQuality 0,sg.GlobalIlluminationQuality 0,sg.ReflectionQuality 0,Automation RunTests PawnWire.TestHost.RecorderPeers"')
        '-TestExit="Automation Test Queue Empty"'
        ('-abslog="'+$dir+'/run.log"')
        $ReportBlock
    )
    Write-Output "Starting $dir"
    # The child inherits this. Start-Process -Environment would need PowerShell 7.
    $oldStore=$env:LOCALAPPDATA
    $env:LOCALAPPDATA=$dir.FullName
    try { $process=Start-Process -WindowStyle Hidden -PassThru "$EngineRoot/Engine/Binaries/Win64/UnrealEditor.exe" -ArgumentList $argsList } finally { $env:LOCALAPPDATA=$oldStore }
    Wait-ReportBlock $process
    $timeout=240+3*$seconds
    if($Balanced){$timeout=240+12*($seconds+30)}
    if($Cycles){$timeout=240+60*$Cycles+3*$ChurnSeconds}
    if(!$process.WaitForExit(1000*$timeout)){
        Stop-TestEditor $process
        throw "Timeout, inspect $dir"
    }
    if($process.ExitCode -or
       !(Select-String -LiteralPath "$dir/run.log" -SimpleMatch "Result={Success} Name={RecorderPeers}" -Quiet)){
        throw "Invalid $mode run, inspect $dir"
    }
    if(Select-String -LiteralPath "$dir/run.log" -Pattern 'Mounting .* plugin (ModelContextProtocol|AllToolsets)$|PawnWire: local session ready' -Quiet){
        throw "Unexpected optional dependency or endpoint in $dir"
    }
    if(Select-String -LiteralPath "$dir/run.log" -SimpleMatch 'Insufficient Storage (507)' -Quiet){
        throw "Shared cache unavailable. Retry with -CacheRoot on a volume with room for shaders."
    }
    if($Cycles -or $Balanced){
        if($Balanced){
            foreach($i in 0..3){Copy-Item -LiteralPath "$HostRoot/Saved/Balanced$i.csv" -Destination $dir}
        }
        Push-Location "$PSScriptRoot/.."
        try{
            if($Balanced){py -3 -m tests.balanced $dir $Hz $Minutes}
            else{py -3 -m tests.recorder_stress $dir $Cycles $ChurnSeconds}
            if($LASTEXITCODE){throw "Validation failed in $dir"}
        }finally{Pop-Location}
        return
    }
    Copy-Item -LiteralPath "$HostRoot/Saved/PeerTrial.csv" -Destination "$dir/frames.csv"
    Select-String -LiteralPath "$dir/run.log" -SimpleMatch "PW_PEER_TRIAL frames=" | ForEach-Object Line
    if($Replicated){
        $result=Select-String -LiteralPath "$dir/run.log" -Pattern 'PW_REPLICATION samples=(\d+) travel_cm=([\d.]+) max_cm=([\d.]+) max_z_cm=([\d.]+)'
        if(@($result).Count -ne 1 -or [int]$result.Matches[0].Groups[1].Value -ne $seconds*$Hz -or
           [double]$result.Matches[0].Groups[2].Value -lt 10){throw "Incomplete replication workload in $dir"}
        Write-Output $result.Line
    }
}
# Natural movement trajectories cannot be paired like the scripted timing fixture.
if($Replicated){return}
$missing='Off','Lite','Sparse','Dense' | Where-Object { !(Test-Path "$TrialRoot/$_/frames.csv") }
if(!$missing){
    Push-Location "$PSScriptRoot/.."
    try{
        py -3 -m tests.peer_cost $TrialRoot $Hz $Minutes
        if($LASTEXITCODE){throw 'Comparison failed'}
    }finally{Pop-Location}
}
