$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root
$Python = "$Root\.venv\Scripts\python.exe"
if (-not (Test-Path $Python)) { throw "Run scripts\Install.ps1 first." }
& $Python -m companion.download_model
if ($LASTEXITCODE -ne 0) { throw "Model download failed." }
