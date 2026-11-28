$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root
Add-Type -AssemblyName System.Speech
$Speech = New-Object System.Speech.Synthesis.SpeechSynthesizer
$Audio = Join-Path ([IO.Path]::GetTempPath()) ("local-subtitle-" + [guid]::NewGuid() + ".wav")
try {
    $Voice = $Speech.GetInstalledVoices() | Where-Object { $_.Enabled -and $_.VoiceInfo.Culture.Name -eq "ja-JP" } | Select-Object -First 1
    if (-not $Voice) { throw "Install a Japanese Windows speech voice to run this optional offline test." }
    $Speech.SelectVoice($Voice.VoiceInfo.Name)
    $Speech.SetOutputToWaveFile($Audio)
    # Escapes keep this script readable by Windows PowerShell 5.1 without a UTF-8 BOM.
    $Text = ConvertFrom-Json '"\u3053\u3093\u306b\u3061\u306f\u3002\u4eca\u65e5\u306f\u65b0\u3057\u3044\u30b2\u30fc\u30e0\u3092\u904a\u3073\u307e\u3059\u3002\u3088\u308d\u3057\u304f\u304a\u9858\u3044\u3057\u307e\u3059\u3002"'
    $Speech.Speak($Text)
    $Speech.SetOutputToNull()
    & "$Root\.venv\Scripts\python.exe" -m companion.smoke $Audio
    if ($LASTEXITCODE -ne 0) { throw "Local GPU ASR/Ollama smoke test failed." }
    & "$Root\.venv\Scripts\python.exe" -m companion.native_smoke $Audio
    if ($LASTEXITCODE -ne 0) { throw "Native messaging end-to-end smoke test failed." }
    & "$Root\.venv\Scripts\python.exe" -m companion.latency_smoke $Audio
    if ($LASTEXITCODE -ne 0) { throw "Streaming VAD/game-background latency test failed." }
    & "$Root\.venv\Scripts\python.exe" -m companion.native_smoke $Audio --preview
    if ($LASTEXITCODE -ne 0) { throw "Real-time bilingual preview smoke test failed." }
} finally {
    $Speech.Dispose()
    if (Test-Path $Audio) { Remove-Item -LiteralPath $Audio }
}
