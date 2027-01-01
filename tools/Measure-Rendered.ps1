# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
param(
    [Parameter(Mandatory)][string]$EngineRoot,
    [Parameter(Mandatory)][string]$HostRoot,
    [ValidateSet('Off','Lite','Full','Dense','Manual','ManualDense')][string]$Treatment='Lite',
    [ValidateSet(30,60,120)][int]$Hz=60,
    [ValidateRange(1,20)][int]$Minutes=10,
    [switch]$Reverse
)
$ErrorActionPreference='Stop'
. "$PSScriptRoot/ReportBlock.ps1"
$project=(Resolve-Path "$HostRoot/WireTest.uproject").Path
$profile=Get-Content -Raw "$HostRoot/Plugins/PawnWire/profile.json" | ConvertFrom-Json
if(!$profile.testHost -or $profile.profile -notin 'Recorder','Both'){throw 'Requires a disposable Recorder or Both build'}
$trial=New-Item -ItemType Directory -Path "$HostRoot/Trial-$([guid]::NewGuid())"
$seconds=$Minutes*60
$order=@('control','treatment')
if($Reverse){[array]::Reverse($order)}
foreach($arm in $order){
    $mode=if($arm -eq 'control'){'Off'}else{$Treatment}
    $history=if($mode -like 'Manual*'){'Off'}elseif($mode -eq 'Dense'){'Full'}else{$mode}
    $dir=New-Item -ItemType Directory -Path "$trial/$arm"
    $argsList=@(
        ('"'+$project+'"')
        '-DisablePlugins=AIAssistant,ModelContextProtocol,AllToolsets'
        '-game -RenderOffscreen -ResX=960 -ResY=540 -unattended -nosound -nosplash -NoLiveCoding -NoSourceControl -NoP4'
        '-PawnWireTestHost -PawnWireSnapshotSmoke -PawnWireCostTrial'
        "-PawnWireHistory=$history -PawnWireTrialHz=$Hz -PawnWireTrialSeconds=$seconds"
        if($mode -like 'Manual*'){'-PawnWireTrialManual'}
        if($mode -like '*Dense'){'-PawnWireTickSmoke'}
        ('-ExecCmds="t.MaxFPS '+$Hz+'"')
        ('-abslog="'+$dir+'/run.log"')
        $ReportBlock
    )
    # The child inherits this. Start-Process -Environment would need PowerShell 7.
    $oldStore=$env:LOCALAPPDATA
    $env:LOCALAPPDATA=$dir.FullName
    try { $process=Start-Process -WindowStyle Hidden -PassThru "$EngineRoot/Engine/Binaries/Win64/UnrealEditor.exe" -ArgumentList $argsList } finally { $env:LOCALAPPDATA=$oldStore }
    Wait-ReportBlock $process
    if(!$process.WaitForExit(1000*(240+5*$seconds)) -or $process.ExitCode -or
       !(Select-String -LiteralPath "$dir/run.log" -SimpleMatch "PW_TRIAL frames=$($seconds*$Hz) queued=0" -Quiet)){
        throw "Invalid $mode run, inspect $dir"
    }
    if(Select-String -LiteralPath "$dir/run.log" -Pattern 'Mounting .* plugin (ModelContextProtocol|AllToolsets)$|PawnWire: local session ready' -Quiet){
        throw "Unexpected toolset or endpoint $dir"
    }
    Copy-Item -LiteralPath "$HostRoot/Saved/PawnWireTrial.csv" -Destination "$dir/frames.csv"
}
Push-Location "$PSScriptRoot/.."
try {
    py -3 -m tests.rendered_cost $trial.FullName $Hz $Minutes $Treatment $profile.profile
    if($LASTEXITCODE){throw "Invalid paired measurement $trial"}
} finally {Pop-Location}
