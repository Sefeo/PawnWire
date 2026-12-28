# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
<#
.SYNOPSIS
Cooks a Shipping game from a project that the wheel installed into, and looks for PawnWire in it.
.DESCRIPTION
The copy that is cooked has the .uproject exactly as the installer left it, and one example adapter. When the project
has none, -Example is copied into the copy and the editor is built once more. No PawnWire or adapter descriptor, module or
file may be in the receipt, the staged files or the manifests, and the packaged game must load none with live flags.
#>
param([Parameter(Mandatory)][string]$EngineRoot,[Parameter(Mandatory)][string]$Project,
      [Parameter(Mandatory)][string]$Destination,
      [ValidateSet('combat','car','strategy')][string]$Example='combat')
$ErrorActionPreference='Stop'
if(Test-Path $Destination){throw 'Choose a fresh cook directory'}
$src=(Resolve-Path -LiteralPath $Project).Path
$judge="$PSScriptRoot/rehearsal.py"
$found=@(& py -3 -B $judge project --project $src)
if($LASTEXITCODE){throw "The project is not as the installer left it: $($found -join '; ')"}
$adapters=@($found -match '^adapter ' -replace '^adapter ','')
$root=New-Item -ItemType Directory $Destination
if($root.PSDrive.Free -lt 6GB){throw 'Insufficient space for a clean cook'}
$uproject=Get-Item "$src/*.uproject"
$name=$uproject.BaseName
$copy="$root/$name.uproject"
Copy-Item -LiteralPath $uproject.FullName -Destination $copy
foreach($part in 'Config','Content','Source','Plugins','Binaries','.pawnwire'){
    if(Test-Path -LiteralPath "$src/$part"){Copy-Item -Recurse -LiteralPath "$src/$part" $root.FullName}
}
# An earlier Shipping build's files would answer for this one.
if(Test-Path "$root/Binaries"){Get-ChildItem "$root/Binaries" -Recurse -File -Filter '*-Shipping*' | Remove-Item -Confirm:$false}
$editor=@('-skipbuildeditor')
if(!$adapters){
    $plugin=Get-ChildItem -LiteralPath "$PSScriptRoot/../examples/$Example" -Directory | Select-Object -First 1
    New-Item -ItemType Directory -Force "$root/Plugins" | Out-Null
    Copy-Item -Recurse -LiteralPath $plugin.FullName "$root/Plugins"
    $adapters=@($plugin.Name)
    $editor=@()
}
$ini="$root/Config/DefaultEngine.ini"
(Get-Content $ini) -replace '^GameDefaultMap=.*','GameDefaultMap=/Engine/Maps/Entry' | Set-Content $ini
# Keep the cook store and derived data on the rehearsal volume. Loose files
# allow direct inspection without touching the developer's shared Zen cache.
Add-Content "$root/Config/DefaultGame.ini" @"

[/Script/UnrealEd.ProjectPackagingSettings]
bUseZenStore=False
bUseIoStore=False
UsePakFile=False
"@
Add-Content $ini @"

[DerivedDataCacheGraphs]
Rehearsal=(EnginePak=InstalledEnginePak, RehearsalLocal)

[DerivedDataCacheStores]
RehearsalLocal=(Type=FileSystem, Path=%GAMEDIR%RehearsalDDC)
"@
$batch="$EngineRoot/Engine/Build/BatchFiles"
# Windows PowerShell 5.1 would stop on the first redirected stderr line. The exit code still decides.
$ErrorActionPreference='Continue'
try { & "$batch/RunUAT.bat" BuildCookRun "-project=$copy" -nop4 -unattended -platform=Win64 -clientconfig=Shipping -build @editor -cook -map=/Engine/Maps/Entry -stage -NoDebugInfo -utf8output -nocompileuat '-AdditionalCookerOptions=-nullrhi -NoP4 -ddc=Rehearsal' *> "$root/cook.log" } finally { $ErrorActionPreference='Stop' }
if($LASTEXITCODE){throw "Cook failed, inspect $root/cook.log"}
# Compare the small descriptors byte for byte even when the child shell cannot load Get-FileHash.
if(![System.Collections.StructuralComparisons]::StructuralEqualityComparer.Equals(
    [IO.File]::ReadAllBytes($copy), [IO.File]::ReadAllBytes($uproject.FullName))){
    throw 'The cook changed the .uproject'
}
$stage="$root/Saved/StagedBuilds/Windows"
$receipt=Get-ChildItem "$root/Binaries/Win64/*-Win64-Shipping.target" -ErrorAction SilentlyContinue | Select-Object -First 1
if(!$receipt){
    # A project without C++ may be packaged with the engine's own game, whose receipt says nothing about the project.
    $receipt=Get-Item "$EngineRoot/Engine/Binaries/Win64/UnrealGame-Win64-Shipping.target"
    Write-Output "NOTE the engine's own game was used: only the staged files and manifests speak for this project"
}
$judged=@(& py -3 -B $judge shipping --project $root.FullName --receipt $receipt.FullName --stage $stage)
$judged | Write-Output
if($LASTEXITCODE){throw 'PawnWire or an adapter is in the packaged game'}
$exe=Get-ChildItem -LiteralPath $stage -Recurse -File -Filter '*-Win64-Shipping.exe' | Select-Object -First 1
if(!$exe){$exe=Get-Item "$stage/$name.exe"}
$local=New-Item -ItemType Directory "$root/Local"
# The child inherits this. Start-Process -Environment would need PowerShell 7.
$oldStore=$env:LOCALAPPDATA
$env:LOCALAPPDATA=$local.FullName
try { $child=Start-Process -FilePath $exe.FullName -WorkingDirectory $exe.DirectoryName -WindowStyle Hidden -PassThru -ArgumentList '-nullrhi -nosound -unattended -PawnWire -PawnWireDrive -PawnWireMode=Both' } finally { $env:LOCALAPPDATA=$oldStore }
$pattern=(@('PawnWire')+$adapters) -join '|'
try {
    for($i=0;$i -lt 40;++$i){
        if($child.WaitForExit(500)){throw "Early Shipping exit $($child.ExitCode)"}
        $child.Refresh()
        if($child.Modules.ModuleName -match $pattern -or (Test-Path "$local/PawnWire")){throw 'Unexpected module or local state'}
    }
} finally {
    if(!$child.HasExited){$child.Kill();$child.WaitForExit()}
}
Write-Output "PASS Shipping cook, staged manifests, receipt and 20s launch $root"
