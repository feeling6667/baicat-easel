param([Parameter(Mandatory=$true)][string]$ListPath)
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$asyncMethod = [System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.IsGenericMethod -and $_.GetParameters().Count -eq 1 -and $_.GetGenericArguments().Count -eq 1
} | Select-Object -First 1
function Get-AsyncResult($operation, [Type]$returnType) {
    $task = $asyncMethod.MakeGenericMethod($returnType).Invoke($null, @($operation))
    $task.GetAwaiter().GetResult()
}
$engineType = [Windows.Media.Ocr.OcrEngine,Windows.Foundation,ContentType=WindowsRuntime]
$language = $engineType::AvailableRecognizerLanguages | Where-Object { $_.LanguageTag -like 'zh*' } | Select-Object -First 1
if (-not $language) { throw 'Chinese OCR is unavailable' }
$engine = $engineType::TryCreateFromLanguage($language)
$fileType = [Windows.Storage.StorageFile,Windows.Storage,ContentType=WindowsRuntime]
$streamType = [Windows.Storage.Streams.IRandomAccessStreamWithContentType,Windows.Storage.Streams,ContentType=WindowsRuntime]
$decoderType = [Windows.Graphics.Imaging.BitmapDecoder,Windows.Graphics.Imaging,ContentType=WindowsRuntime]
$bitmapType = [Windows.Graphics.Imaging.SoftwareBitmap,Windows.Graphics.Imaging,ContentType=WindowsRuntime]
$resultType = [Windows.Media.Ocr.OcrResult,Windows.Foundation,ContentType=WindowsRuntime]
$pages = [System.Collections.Generic.List[string]]::new()
foreach ($imageFile in (Get-Content -LiteralPath $ListPath -Raw -Encoding UTF8 | ConvertFrom-Json)) {
    $stream = $null
    $bitmap = $null
    try {
        $file = Get-AsyncResult ($fileType::GetFileFromPathAsync($imageFile)) $fileType
        $stream = Get-AsyncResult ($file.OpenReadAsync()) $streamType
        $decoder = Get-AsyncResult ($decoderType::CreateAsync($stream)) $decoderType
        $bitmap = Get-AsyncResult ($decoder.GetSoftwareBitmapAsync()) $bitmapType
        $result = Get-AsyncResult ($engine.RecognizeAsync($bitmap)) $resultType
        $pages.Add(($result.Lines.Text -join ' '))
    } catch {
        $pages.Add('')
    } finally {
        if ($bitmap) { $bitmap.Dispose() }
        if ($stream) { $stream.Dispose() }
    }
}
ConvertTo-Json -InputObject $pages.ToArray() -Compress
