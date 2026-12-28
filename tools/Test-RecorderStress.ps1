# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
param([Parameter(Mandatory)][string]$EngineRoot,[Parameter(Mandatory)][string]$HostRoot,
      [ValidateSet('Both','Restart','Churn')][string]$Workload='Both',
      [ValidateRange(1,100)][int]$Cycles=20,[ValidateRange(1,60)][int]$Minutes=30,
      [string]$TrialRoot="$HostRoot/Stress-$([guid]::NewGuid())",[string]$CacheRoot)
$ErrorActionPreference='Stop'
if($Workload -ne 'Churn'){
    & "$PSScriptRoot/Measure-PeerTrial.ps1" $EngineRoot $HostRoot -Cycles $Cycles -TrialRoot "$TrialRoot/Restart" -CacheRoot $CacheRoot
}
if($Workload -ne 'Restart'){
    & "$PSScriptRoot/Measure-PeerTrial.ps1" $EngineRoot $HostRoot -Cycles 1 -ChurnSeconds ($Minutes*60) -TrialRoot "$TrialRoot/Churn" -CacheRoot $CacheRoot
}
