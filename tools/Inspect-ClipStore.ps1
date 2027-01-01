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
function Test-RecoveryEnvelope($Meta) {
    if ($Meta.schema -ne 5) { return $null -eq $Meta.PSObject.Properties['recovery'] }
    $r=$Meta.recovery
    if (!$r -or $Meta.ended_early -cne 'interrupted' -or !$Meta.blocks.Count -or !$Meta.recovered_utc -or
        $Meta.duration -lt 0 -or $r.verified_through_s -ne $Meta.duration -or
        $r.missing_end -isnot [bool] -or !$r.missing_end -or $r.termination -cne 'unknown' -or
        !$r.PSObject.Properties['missing_duration_s'] -or $null -ne $r.missing_duration_s -or
        $r.source -cnotin 'manual','history','f9' -or $null -eq $r.retained_from_s -or $r.retained_from_s -lt 0 -or
        ($r.source -ne 'history' -and $r.retained_from_s -ne 0) -or
        $r.rejected -isnot [array] -or $r.rejected.Count -gt 4 -or
        !$r.PSObject.Properties['evidence'] -or $r.evidence.recent -isnot [array] -or $r.evidence.recent.Count -gt 64 -or
        $r.evidence.changes -isnot [array] -or $r.evidence.changes.Count -gt 16) { return $false }
    foreach ($region in $r.rejected) {
        if ($region.state -ceq 'damaged') {
            if ($region.reason -cnotin 'checksum','length','compression','schema','semantic','header') { return $false }
        } elseif ($region.state -cne 'uncommitted' -or $region.reason -cnotin 'no_checkpoint','torn_checkpoint','after_damage') {
            return $false
        }
    }
    if ($r.source -eq 'f9') {
        if ($r.press -ceq 'verified') { return $Meta.marker_seq -gt 0 -and $null -ne $Meta.save -and $Meta.save -ge 0 -and $Meta.save -le $Meta.duration }
        if ($r.press -cnotin 'before_press','unverified','post_play') { return $false }
    } else {
        if ($r.checkpoint_ends_us -isnot [array] -or !$r.checkpoint_ends_us.Count -or $r.checkpoint_ends_us.Count -gt 5) { return $false }
        $previous=0
        foreach ($value in $r.checkpoint_ends_us) {
            if (($value -isnot [int] -and $value -isnot [long]) -or $value -lt $previous) { return $false }
            $previous=$value
        }
        if ($previous / 1000000 -ne $Meta.duration) { return $false }
    }
    return $Meta.PSObject.Properties['save'] -and $null -eq $Meta.save -and !$Meta.PSObject.Properties['marker_seq']
}
foreach($entry in Get-ChildItem -LiteralPath $store.FullName -Force){
    $status='unrecognized'
    if($entry.PSIsContainer -and $entry.Name -cmatch '^[0-9a-f]{16}$' -and !(Test-ClipLink $entry)){
        $items=@(Get-ChildItem -LiteralPath $entry.FullName -Force)
        # A journal marks a recording which is still being written or was interrupted. Recovery adds its own stages.
        $journal=$items | Where-Object Name -CEQ 'journal.bin'
        $work='^(journal\.bin|recover-[0-9a-f]{32}(\.bin|-[0-9]{1,19}\.json))$'
        if ($journal -and $items.Count -le 38 -and $items.Name -cmatch '^history-[0-9A-F]{32}-(0[0-9]|[12][0-9]|3[0-2])\.seg$') {
            $work='^(journal\.bin|history-[0-9A-F]{32}-(0[0-9]|[12][0-9]|3[0-2])\.seg|recover-[0-9a-f]{32}(\.bin|-[0-9]{1,19}\.json))$'
        }
        $unexpected=$items | Where-Object {
            $_.PSIsContainer -or (Test-ClipLink $_) -or
            ($_.Name -cnotmatch '^((manifest|shared|withdrawn|[0-9]{5})\.json|blocks\.bin)(\.part)?$' -and
             !($journal -and $_.Name -cmatch $work))
        }
        $manifest=$items | Where-Object Name -CEQ 'manifest.json'
        if($unexpected){$status='unrecognized'}
        elseif($journal){$status='interrupted or in use'}
        elseif(!$manifest){$status='unpublished'}
        elseif($manifest.Length -gt 8MB){$status='invalid manifest'}
        else{
            try{
                $meta=Get-Content -Raw -Encoding UTF8 -LiteralPath $manifest.FullName | ConvertFrom-Json
                $status='invalid manifest'
                if($meta.id -ceq $entry.Name -and ($meta.schema -is [long] -or $meta.schema -is [int]) -and $meta.schema -in 1,2,3,4,5 -and (Test-RecoveryEnvelope $meta) -and $meta.blocks -is [array] -and $meta.blocks.Count -le 12000){
                    $names=[Collections.Generic.HashSet[string]]::new()
                    foreach($item in $items){[void]$names.Add($item.Name)}
                    $status='indexed'
                    if($meta.schema -ge 4){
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
                    } elseif ($status -eq 'indexed' -and $meta.schema -eq 5) { $status='indexed (recovered)' }
                }
            }catch{$status='unreadable manifest'}
        }
    }
    [pscustomobject]@{Id=$entry.Name;Status=$status}
}
