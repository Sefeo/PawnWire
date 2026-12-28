# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
<#
.SYNOPSIS
The release rehearsal of the install: tools/rehearsal.py with PowerShell's parameter names.
.DESCRIPTION
Installs the wheel into new projects and judges each step. The first run of a destination needs -Wheel and -EngineRoot,
and -EarlierWheel for the update from an earlier candidate. Without -Step, every step that has not passed runs.
Exit codes: 0 passed, 1 failed, 3 a step is open (not run, so never a pass), 2 a mistake in the call.
.EXAMPLE
.\tools\Test-Distribution.ps1 -Destination E:\Rehearsal -Wheel W.whl -EarlierWheel E.whl -EngineRoot $engine -Step cpp-install,cpp-update
#>
param([Parameter(Mandatory)][string]$Destination,
      [string]$Wheel,[string]$EarlierWheel,[string]$EngineRoot,[string[]]$Step)
$ErrorActionPreference='Stop'
$call=@("$PSScriptRoot/rehearsal.py",'run','--destination',$Destination)
if($Wheel){$call+='--wheel',$Wheel}
if($EarlierWheel){$call+='--earlier',$EarlierWheel}
if($EngineRoot){$call+='--engine',$EngineRoot}
if($Step){$call+=$Step -split ','}      # `powershell -File` hands a list over as one word
& py -3 -B @call
exit $LASTEXITCODE
