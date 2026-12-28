# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
<#
.SYNOPSIS
Is what goes out what was rehearsed?
.DESCRIPTION
Compares with the record of a rehearsal (its cpp-update and prebuilt steps): the engine build, the ready-built plugin,
the wheel, the checkout's product files (CLI and skills among them) and the install record. -Project adds a project that
was installed from the release files: its install record and its files have to be the rehearsed ones.
Exit codes: 0 the same, 1 something differs, 2 the comparison could not run.
#>
param([Parameter(Mandatory)][string]$Rehearsal,[Parameter(Mandatory)][string]$EngineRoot,
      [Parameter(Mandatory)][string]$Wheel,
      [string]$Prebuilt,      # default: the rehearsal's own
      [string]$Source,        # default: this checkout
      [string]$Project)
$ErrorActionPreference='Stop'
$call=@("$PSScriptRoot/rehearsal.py",'inputs','--rehearsal',$Rehearsal,'--engine',$EngineRoot,'--wheel',$Wheel)
if($Prebuilt){$call+='--prebuilt',$Prebuilt}
if($Source){$call+='--source',$Source}
if($Project){$call+='--project',$Project}
& py -3 -B @call
exit $LASTEXITCODE
