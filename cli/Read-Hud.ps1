# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
# Windows PowerShell 5.1, local Windows OCR, no network or game process access.
param([Parameter(Mandatory)][string]$ImagePath,
      [ValidateSet('left','right','top','bottom','full')][string]$Region = 'full')
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null = [Windows.Storage.StorageFile, Windows.Storage, ContentType=WindowsRuntime]
$null = [Windows.Storage.Streams.IRandomAccessStream, Windows.Storage.Streams, ContentType=WindowsRuntime]
$null = [Windows.Graphics.Imaging.BitmapDecoder, Windows.Graphics.Imaging, ContentType=WindowsRuntime]
$null = [Windows.Graphics.Imaging.SoftwareBitmap, Windows.Graphics.Imaging, ContentType=WindowsRuntime]
$null = [Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType=WindowsRuntime]
$null = [Windows.Media.Ocr.OcrResult, Windows.Foundation, ContentType=WindowsRuntime]
$asTask = [System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.IsGenericMethod -and $_.GetParameters().Count -eq 1 -and
    $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
} | Select-Object -First 1
function Wait-HudOperation($Operation, $ResultType) {
    $task = $asTask.MakeGenericMethod($ResultType).Invoke($null,@($Operation))
    $task.GetAwaiter().GetResult()
}
$engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()
if (!$engine) { throw 'Install a Windows OCR language pack.' }
$file = Wait-HudOperation ([Windows.Storage.StorageFile]::GetFileFromPathAsync($ImagePath)) ([Windows.Storage.StorageFile])
$stream = Wait-HudOperation ($file.OpenAsync(0)) ([Windows.Storage.Streams.IRandomAccessStream])
try {
    $decoder = Wait-HudOperation ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
    $bitmap = Wait-HudOperation ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
    try {
        $result = Wait-HudOperation ($engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])
        ConvertTo-Json -Compress -InputObject @($result.Lines | ForEach-Object {
            if ($Region -eq 'full') { $_.Text }
            else {
                $words = $_.Words | Where-Object {
                    $box = $_.BoundingRect
                    $left = ($box.X + $box.Width / 2) -lt ($bitmap.PixelWidth / 2)
                    $top = ($box.Y + $box.Height / 2) -lt ($bitmap.PixelHeight / 2)
                    switch ($Region) {
                        left { $left }
                        right { !$left }
                        top { $top }
                        bottom { !$top }
                    }
                }
                if ($words) { ($words | ForEach-Object Text) -join ' ' }
            }
        })
    } finally { $bitmap.Dispose() }
} finally { $stream.Dispose() }
