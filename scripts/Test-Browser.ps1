$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root
$Python = "$Root\.venv\Scripts\python.exe"
& $Python -m playwright install chromium
if ($LASTEXITCODE -ne 0) { throw "Browser installation failed." }
& $Python -m pytest tests_browser -q
if ($LASTEXITCODE -ne 0) { throw "Extension browser tests failed." }
