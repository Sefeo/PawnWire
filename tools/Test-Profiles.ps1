# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
param([Parameter(Mandatory)][string]$EngineRoot,[Parameter(Mandatory)][string]$HostRoot,[switch]$Permissions,
      [switch]$Probe,[string]$OnlyMode,[int]$OnlyFlags=-1)
$ErrorActionPreference='Stop'
. "$PSScriptRoot/ReportBlock.ps1"
$project=(Resolve-Path "$HostRoot/WireTest.uproject").Path
$plugin="$HostRoot/Plugins/PawnWire"
$store=New-Item -ItemType Directory -Path "$HostRoot/Permissions-$([guid]::NewGuid())"
if($Probe){
    $Permissions=$true
    if(!(Get-Content "$plugin/profile.json" -Raw|ConvertFrom-Json).testHost){throw 'Probe requires test fixtures'}
}
$profile=(Get-Content "$plugin/profile.json" -Raw|ConvertFrom-Json).profile
foreach($mode in 'Recorder','Bridge','Both') {
    if($OnlyMode -and $mode -ne $OnlyMode){continue}
    $cases=@(0,4)
    if ($Permissions -and $mode -ne 'Recorder' -and ($mode -eq $profile -or $profile -eq 'Both')) {
        $cases=0..8
    }
    foreach($case in $cases) {
        $live=$case -ne 0
        $flags=if($live){$case-1}else{7}
        $valid=$mode -eq $profile -or $profile -eq 'Both'
        $probeLive=$Probe -and $live -and $valid -and $mode -ne 'Recorder'
        if($OnlyFlags -ge 0 -and (!$probeLive -or $flags -ne $OnlyFlags)){continue}
        $expected=@('UnrealEditor-PawnWire.dll')
        if($valid -and $mode -ne 'Bridge') {$expected+='UnrealEditor-PawnWireRecorder.dll'}
        if($valid -and $mode -ne 'Recorder') {$expected+='UnrealEditor-PawnWireBridge.dll'}
        $log="$HostRoot/$mode-$live-$([guid]::NewGuid()).log"
        $argsList=@(
            ('"'+$project+'"')
            if($Permissions){'-DisablePlugins=AIAssistant,ModelContextProtocol,AllToolsets'}
            '-game -unattended -nosound -nosplash -NoLiveCoding -NoP4 -PawnWireHistory=Lite'
            if($probeLive){'-RenderOffscreen -ResX=480 -ResY=270 -PawnWireTestHost -seconds=200 -ExecCmds="t.MaxFPS 30"'}
            else{'-nullrhi -seconds=3'}
            if($flags -band 1){'-PawnWireDrive'}
            if($flags -band 2){'-PawnWireSetup'}
            if($flags -band 4){'-PawnWireScreenshots'}
            "-PawnWireMode=$mode"
            if($live) {'-PawnWire'}
            ('-abslog="'+$log+'"')
            $ReportBlock
        )
        # The child inherits this. Start-Process -Environment would need PowerShell 7.
        $oldStore=$env:LOCALAPPDATA
        $env:LOCALAPPDATA=$store.FullName
        try { $process=Start-Process -WindowStyle Hidden -PassThru "$EngineRoot/Engine/Binaries/Win64/UnrealEditor.exe" -ArgumentList $argsList } finally { $env:LOCALAPPDATA=$oldStore }
        Wait-ReportBlock $process
        $ticket="$store/PawnWire/Sessions/$($process.Id).json"
        $seen=$false
        $checked=$false
        $modules=@()
        while(!$process.WaitForExit(250)) {
            if ((Get-Date)-$process.StartTime -gt [timespan]::FromSeconds(180)) {throw "Timeout $log"}
            $process.Refresh()
            $loaded=@($process.Modules | Where-Object ModuleName -like 'UnrealEditor-PawnWire*.dll' | ForEach-Object ModuleName)
            $modules=@(($modules + $loaded) | Sort-Object -Unique)
            if(Test-Path $ticket) {
                $seen=$true
                if($probeLive -and !$checked -and $modules.Count -ge $expected.Count){
                    Push-Location "$PSScriptRoot/.."
                    try {
                        py -3 -m tests.permissions_live $process.Id $flags $mode $store.FullName "$HostRoot/Saved/PawnWire/Shots"
                        if($LASTEXITCODE){throw "Host permission failure $log"}
                        $checked=$true
                    } finally { Pop-Location }
                }
            }
        }
        if(($probeLive -and !$checked) -or $process.ExitCode -or (Compare-Object $expected $modules)) {throw "Unexpected exit or modules $modules, inspect $log"}
        if($seen -ne ($live -and $valid -and $mode -ne 'Recorder') -or (Test-Path $ticket)) {throw "Unexpected ticket lifetime $log"}
        if($Permissions -and (Select-String -LiteralPath $log -Pattern 'Mounting .* plugin (ModelContextProtocol|AllToolsets)$' -Quiet)){
            throw "Unexpected optional dependency $log"
        }
        $message=if($valid) {"installed=$profile mode=$mode"} else {'incompatible mode'}
        if(!(Select-String -LiteralPath $log -SimpleMatch $message -Quiet)) {throw "No startup report $log"}
        if($seen){
            $drive=[int][bool]($flags -band 1)
            $setup=[int](($flags -band 3) -eq 3)
            $pixels=[int][bool]($flags -band 4)
            $ready="local session ready (drive=$drive setup=$setup pixels=$pixels)"
            if(!(Select-String -LiteralPath $log -SimpleMatch $ready -Quiet)){throw "Expected $ready in $log"}
        }
        Write-Output "PASS flags=$flags installed=$profile mode=$mode live=$live ticket=$seen loaded=$modules"
    }
}
