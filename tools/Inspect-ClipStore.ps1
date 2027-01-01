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
            $_.PSIsContainer -or (Test-ClipLink $_) -or $_.Name -cnotmatch '^((manifest|shared|withdrawn|[0-9]{5})\.json|blocks\.bin)(\.part)?$'
        }
        $manifest=$items | Where-Object Name -CEQ 'manifest.json'
        if($unexpected){$status='unrecognized'}
        elseif(!$manifest){$status='unpublished'}
        elseif($manifest.Length -gt 8MB){$status='invalid manifest'}
        else{
            try{
                $meta=Get-Content -Raw -Encoding UTF8 -LiteralPath $manifest.FullName | ConvertFrom-Json
                $status='invalid manifest'
                if($meta.id -ceq $entry.Name -and ($meta.schema -is [long] -or $meta.schema -is [int]) -and $meta.schema -in 1,2,3,4 -and $meta.blocks -is [array] -and $meta.blocks.Count -le 12000){
                    $names=[Collections.Generic.HashSet[string]]::new()
                    foreach($item in $items){[void]$names.Add($item.Name)}
                    $status='indexed'
                    if($meta.schema -eq 4){
                        # One data file, as long as the manifest states. Records follow one another, each after 52 bytes of header.
                        $end=0
                        foreach($block in $meta.blocks){
                            if($block.offset -ne $end){$end=-1; break}
                            $end+=52+$block.stored
                        }
                        $data=$items | Where-Object Name -CEQ 'blocks.bin'
                        if($end -lt 0 -or $meta.data_bytes -ne $end -or ($data -and $data.Length -ne $end) -or ($end -and !$data)){
                            $status='invalid or missing block'
                        }
                        [void]$names.Remove('blocks.bin')
                    }else{
                        foreach($block in $meta.blocks){
                            if($block.file -cnotmatch '^[0-9]{5}\.json$' -or !$names.Remove($block.file)){
                                $status='invalid or missing block'
                                break
                            }
                        }
                    }
                    if($status -eq 'indexed' -and ($names | Where-Object {$_ -notin 'manifest.json','shared.json','withdrawn.json'})){
                        $status='extra files'
                    }
                }
            }catch{$status='unreadable manifest'}
        }
    }
    [pscustomobject]@{Id=$entry.Name;Status=$status}
}
