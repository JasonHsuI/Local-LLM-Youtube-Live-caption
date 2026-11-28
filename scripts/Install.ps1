param(
    [string]$Python = "",
    [switch]$Dev
)
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root
$Launcher = "$Root\companion\native-host.cmd"
$ManifestPath = "$Root\companion\native-host.json"
$Key = "HKCU:\Software\Google\Chrome\NativeMessagingHosts\com.local.live_subtitles"
if ((Test-Path $Key) -and (Get-Item $Key).GetValue("") -ne $ManifestPath) {
    throw "A different installation already owns this native host registration."
}
if (-not $Python) {
    $Python = (& py -3.12 -c "import sys; print(sys.executable)")
    if ($LASTEXITCODE -ne 0) { throw "Install 64-bit Python 3.12 or pass -Python with its full path." }
}
$Version = & $Python -c "import sys, struct; print(f'{sys.version_info.major}.{sys.version_info.minor}/{struct.calcsize(chr(80)) * 8}')"
if ($LASTEXITCODE -ne 0 -or $Version -ne "3.12/64") { throw "64-bit Python 3.12 is required." }
if (-not (Test-Path "$Root\.venv\Scripts\python.exe")) {
    & $Python -m venv "$Root\.venv"
    if ($LASTEXITCODE -ne 0) { throw "Failed to create virtual environment." }
}
$VenvPython = "$Root\.venv\Scripts\python.exe"
$VenvVersion = & $VenvPython -c "import sys, struct; print(f'{sys.version_info.major}.{sys.version_info.minor}/{struct.calcsize(chr(80)) * 8}')"
if ($LASTEXITCODE -ne 0 -or $VenvVersion -ne "3.12/64") {
    throw "The existing .venv is not usable 64-bit Python 3.12. Move it aside and run installation again."
}
$Requirements = "$Root\companion\requirements.txt"
if ($Dev) { $Requirements = "$Root\companion\requirements-dev.txt" }
& $VenvPython -m pip install -r $Requirements
if ($LASTEXITCODE -ne 0) { throw "Dependency installation failed. Native host was not registered." }

$LauncherText = "@echo off`r`ncd /d `"$Root`"`r`n`"$VenvPython`" -u -m companion.host %*`r`n"
[IO.File]::WriteAllText($Launcher, $LauncherText, [Text.Encoding]::ASCII)
$Manifest = @{
    name = "com.local.live_subtitles"
    description = "Local Japanese/English live subtitles companion"
    path = $Launcher
    type = "stdio"
    allowed_origins = @("chrome-extension://lkpcfdojeppglfkcffphgpiapmgkmilo/")
}
[IO.File]::WriteAllText($ManifestPath, ($Manifest | ConvertTo-Json), (New-Object Text.UTF8Encoding $false))
New-Item -Path $Key -Force | Out-Null
Set-Item -Path $Key -Value $ManifestPath
Write-Output "Installed per-user native host. No administrator rights are required."
Write-Output "Next: run scripts\Download-Model.ps1, then load the extension folder in Chrome."
