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
      [ValidatePattern('^14\.(?!51\.)[0-9]+\.[0-9]+$')][string]$CompilerVersion,
      [ValidateSet('combat','car','strategy')][string]$Example='combat',
      [switch]$UnscopedControl)
$ErrorActionPreference='Stop'
. "$PSScriptRoot/ReportBlock.ps1"
if(Test-Path $Destination){throw 'Choose a fresh cook directory'}
$src=(Resolve-Path -LiteralPath $Project).Path
$judge="$PSScriptRoot/rehearsal.py"
$found=@(& py -3 -B $judge project --project $src)
if($LASTEXITCODE){throw "The project is not as the installer left it: $($found -join '; ')"}
$adapters=@($found -match '^adapter ' -replace '^adapter ','')
$uproject=Get-Item "$src/*.uproject"
$planted=$false
if (!(Test-Path -LiteralPath "$src/Source")) {
    $descriptor=Get-Content -LiteralPath $uproject.FullName -Raw | ConvertFrom-Json
    if ($null -ne $descriptor.Modules) { throw 'Content-only project must omit Modules' }
    $expected=$adapters
    if (!$expected) {
        $expected=@(Get-ChildItem "$PSScriptRoot/../examples/$Example/*/*.uplugin" -File | ForEach-Object BaseName)
        if ($expected.Count -ne 1) { throw "Expected one native adapter for $Example" }
    }
    foreach ($adapter in $expected) {
        $refs=@($descriptor.Plugins | Where-Object Name -eq $adapter)
        if ($refs.Count -ne 1 -or $refs[0].Enabled -ne $true -or
            $null -eq $refs[0].TargetAllowList -or @($refs[0].TargetAllowList).Count -ne 1 -or
            $refs[0].TargetAllowList[0] -ne 'Editor') {
            if (!$UnscopedControl) { throw "Missing explicit editor-only project reference for $adapter" }
            if ($refs.Count -gt 1 -or ($refs.Count -eq 1 -and
                ($refs[0].Enabled -ne $true -or $null -ne $refs[0].TargetAllowList))) {
                throw 'Negative control requires a missing reference or an enabled adapter with no target restriction'
            }
            $planted=$true
            Write-Warning "Unscoped negative control for $adapter. All Shipping checks still apply."
        }
    }
}
if ($UnscopedControl -and !$planted) { throw 'Negative control requires an unscoped Blueprint adapter' }
$root=New-Item -ItemType Directory $Destination
if($root.PSDrive.Free -lt 6GB){throw 'Insufficient space for a clean cook'}
$name=$uproject.BaseName
$copy="$root/$name.uproject"
Copy-Item -LiteralPath $uproject.FullName -Destination $copy
foreach($part in 'Config','Content','Source','Plugins','Binaries','.pawnwire'){
    if(Test-Path -LiteralPath "$src/$part"){Copy-Item -Recurse -LiteralPath "$src/$part" $root.FullName}
}
# An earlier Shipping build's files would answer for this one.
if(Test-Path "$root/Binaries"){Get-ChildItem "$root/Binaries" -Recurse -File -Filter '*-Shipping*' | Remove-Item -Confirm:$false}
# A content-only project may acquire a temporary game and editor target in UAT.
# Its installed UnrealEditor.target cannot stand in for that generated editor receipt.
$editor=@()
if(Test-Path -LiteralPath "$root/Source"){ $editor=@('-skipbuildeditor') }
if(!$adapters){
    $descriptors=@(Get-ChildItem "$PSScriptRoot/../examples/$Example/*/*.uplugin" -File)
    if($descriptors.Count -ne 1){throw "Expected one native adapter for $Example"}
    $plugin=$descriptors[0].Directory
    $adapters=@($descriptors[0].BaseName)
    $adapterRoot=New-Item -ItemType Directory "$root/Plugins/$($plugin.Name)"
    Copy-Item -LiteralPath $descriptors[0].FullName -Destination $adapterRoot.FullName
    Copy-Item -Recurse -LiteralPath "$plugin/Source" -Destination $adapterRoot.FullName
    # Installed engines can skip the entire UAT build for a content-only game.
    # Compile the added editor plugin explicitly before attempting to cook.
    $pin=@()
    if($CompilerVersion){$pin=@("-CompilerVersion=$CompilerVersion")}
    & "$EngineRoot/Engine/Build/BatchFiles/Build.bat" -TargetType=Editor Win64 Development "-Project=$copy" -WaitMutex -NoHotReloadFromIDE @pin *> "$root/editor-build.log"
    if($LASTEXITCODE){throw "Adapter build failed, inspect $root/editor-build.log"}
    $selected=@(Select-String -LiteralPath "$root/editor-build.log" -Pattern '\bUsing .+? (14\.\d+\.\d+)(?:\.\d+)? toolchain\b' |
        ForEach-Object { $_.Matches[0].Groups[1].Value } | Sort-Object -Unique)
    if($selected.Count -ne 1 -or $selected[0] -like '14.51.*' -or ($CompilerVersion -and $selected[0] -ne $CompilerVersion)){
        throw "Unverified adapter compiler, inspect $root/editor-build.log"
    }
    Write-Output "Editor adapter MSVC $($selected[0])"
}
foreach($adapter in $adapters){
    if(!(Test-Path -LiteralPath "$root/Plugins/$adapter/Binaries/Win64/UnrealEditor-$adapter.dll" -PathType Leaf)){
        throw "Missing built editor adapter $adapter"
    }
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
$compilerArgs = @()
if ($CompilerVersion) { $compilerArgs = @("-ubtargs=-CompilerVersion=$CompilerVersion") }
# The cook runs in an editor which UAT starts. Unreal takes the flags from this variable.
$watch=Start-Job -ArgumentList "$PSScriptRoot/ReportBlock.ps1",$copy { param($block,$project) . $block; Watch-ReportBlock $project }
$oldFlags=${env:UE-CmdLineArgs}
${env:UE-CmdLineArgs}=$ReportBlock -join ' '
# Windows PowerShell 5.1 would stop on the first redirected stderr line. The exit code still decides.
$ErrorActionPreference='Continue'
try { & "$batch/RunUAT.bat" BuildCookRun "-project=$copy" -nop4 -unattended -platform=Win64 -clientconfig=Shipping -build @editor @compilerArgs -cook -map=/Engine/Maps/Entry -stage -NoDebugInfo -utf8output -nocompileuat '-AdditionalCookerOptions=-nullrhi -NoP4 -ddc=Rehearsal' *> "$root/cook.log" } finally {
    $ErrorActionPreference='Stop'
    ${env:UE-CmdLineArgs}=$oldFlags
    $blocked=$watch.State -eq 'Completed'
    $watch | Stop-Job -PassThru | Remove-Job -Force
}
if(!$blocked -and (Select-String -LiteralPath "$root/cook.log" -Pattern 'LogCook|UnrealEditor-Cmd' -Quiet)){
    throw "Reports to Epic were not proven off during the cook, inspect $root/cook.log"
}
if($LASTEXITCODE){throw "Cook failed, inspect $root/cook.log"}
$versions = @(Select-String -LiteralPath "$root/cook.log" -Pattern '\bUsing .+? (14\.\d+\.\d+)(?:\.\d+)? toolchain\b' |
    ForEach-Object { $_.Matches[0].Groups[1].Value } | Sort-Object -Unique)
foreach ($version in $versions) {
    if ($version -like '14.51.*' -or ($CompilerVersion -and $version -ne $CompilerVersion)) {
        throw "Unexpected Shipping toolchain $version. Inspect $root/cook.log"
    }
    Write-Output "Shipping MSVC $version"
}
$engineGame="$root/Saved/StagedBuilds/Windows/Engine/Binaries/Win64/UnrealGame-Win64-Shipping.exe"
if (!$versions.Count -and (!(Test-Path -LiteralPath $engineGame -PathType Leaf) -or
        (Get-ChildItem "$root/Binaries/Win64/*-Win64-Shipping.target" -ErrorAction SilentlyContinue) -or
        (Select-String -LiteralPath "$root/cook.log" -Pattern 'BUILD COMMAND STARTED|\bCompile\s+\[|UnrealBuildTool\.dll(?!.*-Mode=ValidatePlatforms)' -Quiet))) {
    throw "No Shipping toolchain reported for the fresh cook. Inspect $root/cook.log"
}
# Compare the small descriptors byte for byte even when the child shell cannot load Get-FileHash.
if(![System.Collections.StructuralComparisons]::StructuralEqualityComparer.Equals(
    [IO.File]::ReadAllBytes($copy), [IO.File]::ReadAllBytes($uproject.FullName))){
    throw 'The cook changed the .uproject'
}
$stage="$root/Saved/StagedBuilds/Windows"
$receipt=Get-ChildItem "$root/Binaries/Win64/*-Win64-Shipping.target" -ErrorAction SilentlyContinue | Select-Object -First 1
$gameArgs='-nullrhi -nosound -unattended -PawnWire -PawnWireDrive -PawnWireMode=Both'
if(!$receipt){
    $stagedProject="$stage/$name/$name.uproject"
    if(!(Test-Path -LiteralPath $stagedProject -PathType Leaf)){throw 'Missing staged Blueprint project'}
    $stock="$EngineRoot/Engine/Binaries/Win64/UnrealGame-Win64-Shipping.exe"
    function Get-ExecutableDigest([string]$Path) {
        $hash=[Security.Cryptography.SHA256]::Create()
        $stream=[IO.File]::OpenRead($Path)
        try { [BitConverter]::ToString($hash.ComputeHash($stream)) }
        finally { $stream.Dispose(); $hash.Dispose() }
    }
    if((Get-ExecutableDigest $engineGame) -ne (Get-ExecutableDigest $stock)){
        throw 'The staged game differs from the engine executable'
    }
    $gameArgs='"'+$stagedProject+'" '+$gameArgs
    $exe=Get-Item -LiteralPath $engineGame
    # A project without C++ may be packaged with the engine's own game, whose receipt says nothing about the project.
    $receipt=Get-Item "$EngineRoot/Engine/Binaries/Win64/UnrealGame-Win64-Shipping.target"
    Write-Output "NOTE the engine's own game was used: only the staged files and manifests speak for this project"
}
$judged=@(& py -3 -B $judge shipping --project $root.FullName --receipt $receipt.FullName --stage $stage)
$judged | Write-Output
if($LASTEXITCODE){throw 'PawnWire or an adapter is in the packaged game'}
if($receipt.Name -ne 'UnrealGame-Win64-Shipping.target'){
    $exe=Get-Item -LiteralPath "$stage/$name/Binaries/Win64/$name-Win64-Shipping.exe"
}
$local=New-Item -ItemType Directory "$root/Local"
# The child inherits this. Start-Process -Environment would need PowerShell 7.
$oldStore=$env:LOCALAPPDATA
$env:LOCALAPPDATA=$local.FullName
try { $child=Start-Process -FilePath $exe.FullName -WorkingDirectory $exe.DirectoryName -WindowStyle Hidden -PassThru -ArgumentList $gameArgs } finally { $env:LOCALAPPDATA=$oldStore }
$pattern=(@('PawnWire')+$adapters) -join '|'
try {
    for($i=0;$i -lt 40;++$i){
        if($child.WaitForExit(500)){throw "Early Shipping exit $($child.ExitCode)"}
        $child.Refresh()
        if($child.Modules.ModuleName -match $pattern -or (Test-Path "$local/PawnWire")){throw 'Unexpected module or local state'}
    }
} finally {
    Stop-TestEditor $child
}
if ($UnscopedControl) { throw "Negative control reached the end without detecting a Shipping leak" }
Write-Output "PASS Shipping cook, staged manifests, receipt and 20s launch $root"
