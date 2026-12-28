# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
# Local maintenance only. Never read payloads, create grants or remove files.
param([string]$Root="$env:LOCALAPPDATA/PawnWire/Clips")
$ErrorActionPreference='Stop'
function Test-ClipLink($Entry) {
    return [bool]($Entry.Attributes -band [IO.FileAttributes]::ReparsePoint)
}
$store=Get-Item -LiteralPath $Root -Force
if(!$store.PSIsContainer -or (Test-ClipLink $store) -or (Test-ClipLink $store.Parent)){
    throw 'Choose a local clip store without directory links'
}
foreach($entry in Get-ChildItem -LiteralPath $store.FullName -Force){
    $status='unrecognized'
    if($entry.PSIsContainer -and $entry.Name -cmatch '^[0-9a-f]{16}$' -and !(Test-ClipLink $entry)){
        $items=@(Get-ChildItem -LiteralPath $entry.FullName -Force)
        $unexpected=$items | Where-Object {
            $_.PSIsContainer -or (Test-ClipLink $_) -or $_.Name -cnotmatch '^(manifest|shared|[0-9]{5})\.json(\.part)?$'
        }
        $manifest=$items | Where-Object Name -CEQ 'manifest.json'
        if($unexpected){$status='unrecognized'}
        elseif(!$manifest){$status='unpublished'}
        elseif($manifest.Length -gt 8MB){$status='invalid manifest'}
        else{
            try{
                $meta=Get-Content -Raw -Encoding UTF8 -LiteralPath $manifest.FullName | ConvertFrom-Json
                $status='invalid manifest'
                if($meta.id -ceq $entry.Name -and $meta.schema -eq 1 -and $meta.blocks -is [array] -and $meta.blocks.Count -le 12000){
                    $names=[Collections.Generic.HashSet[string]]::new()
                    foreach($item in $items){[void]$names.Add($item.Name)}
                    $status='indexed'
                    foreach($block in $meta.blocks){
                        if($block.file -cnotmatch '^[0-9]{5}\.json$' -or !$names.Remove($block.file)){
                            $status='invalid or missing block'
                            break
                        }
                    }
                    if($status -eq 'indexed' -and ($names | Where-Object {$_ -notin 'manifest.json','shared.json'})){
                        $status='extra files'
                    }
                }
            }catch{$status='unreadable manifest'}
        }
    }
    [pscustomobject]@{Id=$entry.Name;Status=$status}
}
