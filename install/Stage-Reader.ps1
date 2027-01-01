# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
param([Parameter(Mandatory)][string]$Destination)
$ErrorActionPreference='Stop'
if (Test-Path -LiteralPath $Destination) {throw 'Choose a new reader directory.'}
New-Item -ItemType Directory "$Destination/cli" | Out-Null
Copy-Item -LiteralPath "$PSScriptRoot/../pw.cmd" -Destination $Destination
Copy-Item -LiteralPath "$PSScriptRoot/../cli/clips.py" -Destination "$Destination/cli/pw.py"
Copy-Item -LiteralPath "$PSScriptRoot/../cli/drafts.py" -Destination "$Destination/cli/drafts.py"
Copy-Item -LiteralPath "$PSScriptRoot/../cli/input_rules.py" -Destination "$Destination/cli/input_rules.py"
