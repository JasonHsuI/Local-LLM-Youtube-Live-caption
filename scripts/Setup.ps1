[CmdletBinding()]
param(
    [string]$Python = "",
    [ValidateSet("translategemma:4b", "translategemma:12b", "translategemma:27b")]
    [string[]]$Models = @(),
    [switch]$CheckOnly
)
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$OllamaUrl = "http://127.0.0.1:11434"

function Confirm-Step([string]$Message) {
    $Answer = Read-Host "$Message [y/N]"
    if ($Answer -notin @("y", "Y", "yes", "YES")) {
        throw "Cancelled: $Message. No further installation steps were run."
    }
}

function Refresh-UserPath {
    $env:PATH = [Environment]::GetEnvironmentVariable("PATH", "Machine") + ";" +
        [Environment]::GetEnvironmentVariable("PATH", "User")
}

function Install-Package([string]$Id, [string]$Website) {
    if (-not (Get-Command winget -ErrorAction SilentlyContinue)) {
        throw "winget is unavailable. Install from $Website, then run Setup.ps1 again."
    }
    Confirm-Step "Install $Id using winget? Review the installer and license prompts"
    & winget install --id $Id --exact --source winget
    if ($LASTEXITCODE -ne 0) {
        throw "Installation of $Id failed (exit $LASTEXITCODE). Install from $Website and retry."
    }
    Refresh-UserPath
}

function Find-Chrome {
    $Candidates = @(
        "$env:ProgramFiles\Google\Chrome\Application\chrome.exe",
        "${env:ProgramFiles(x86)}\Google\Chrome\Application\chrome.exe",
        "$env:LOCALAPPDATA\Google\Chrome\Application\chrome.exe"
    )
    foreach ($Key in @(
        "HKCU:\Software\Microsoft\Windows\CurrentVersion\App Paths\chrome.exe",
        "HKLM:\Software\Microsoft\Windows\CurrentVersion\App Paths\chrome.exe",
        "HKLM:\Software\WOW6432Node\Microsoft\Windows\CurrentVersion\App Paths\chrome.exe"
    )) {
        if (Test-Path $Key) { $Candidates += (Get-Item $Key).GetValue("") }
    }
    foreach ($Candidate in $Candidates) {
        if ($Candidate -and (Test-Path -LiteralPath $Candidate -PathType Leaf)) {
            $Version = (Get-Item -LiteralPath $Candidate).VersionInfo.ProductVersion
            if ($Version -match "^(\d+)\." -and [int]$Matches[1] -ge 116) { return $Candidate }
        }
    }
    return $null
}

function Invoke-PythonProbe([string]$Interpreter, [string[]]$Arguments) {
    $ErrorActionPreference = "Continue"
    $Output = & $Interpreter @Arguments 2>&1
    return [pscustomobject]@{ExitCode = $LASTEXITCODE; Output = $Output}
}

function Find-Python312([string]$ExplicitPath = "") {
    $Candidates = @()
    if ($ExplicitPath) {
        $Candidates = @($ExplicitPath)
    } else {
        $Launcher = Get-Command py -ErrorAction SilentlyContinue
        if ($Launcher) {
            $Detected = Invoke-PythonProbe $Launcher.Source @("-3.12", "-c", "import sys; print(sys.executable)")
            if ($Detected.ExitCode -eq 0) { $Candidates += [string]$Detected.Output }
            else { Write-Verbose "py -3.12 did not find a usable interpreter: $($Detected.Output)" }
        }
        $Candidates += @(
            "$env:LOCALAPPDATA\Programs\Python\Python312\python.exe",
            "$env:ProgramFiles\Python312\python.exe"
        )
        $Command = Get-Command python -ErrorAction SilentlyContinue
        if ($Command -and $Command.Source -notlike "*\WindowsApps\*") { $Candidates += $Command.Source }
    }
    foreach ($Candidate in $Candidates) {
        if (Test-Path -LiteralPath $Candidate -PathType Leaf) {
            $Version = Invoke-PythonProbe $Candidate @("-c", "import sys, struct; print(f'{sys.version_info.major}.{sys.version_info.minor}/{struct.calcsize(chr(80)) * 8}')")
            if ($Version.ExitCode -eq 0 -and "$($Version.Output)" -eq "3.12/64") { return $Candidate }
            Write-Verbose "Rejected Python interpreter $Candidate : $($Version.Output)"
        }
    }
    return $null
}

function Get-NvidiaInfo {
    $Command = Get-Command nvidia-smi -ErrorAction SilentlyContinue
    $Path = if ($Command) { $Command.Source } else { "$env:WINDIR\System32\nvidia-smi.exe" }
    if (-not (Test-Path -LiteralPath $Path -PathType Leaf)) {
        throw "NVIDIA GPU/driver not found. Install a current driver from https://www.nvidia.com/Download/index.aspx and retry. CPU/AMD/Intel ASR is not supported."
    }
    $Info = & $Path --query-gpu=name,memory.total,driver_version --format=csv,noheader 2>&1
    if ($LASTEXITCODE -ne 0 -or -not $Info) { throw "NVIDIA driver check failed: $Info" }
    return $Info
}

function Get-OllamaTags {
    try {
        $Tags = Invoke-RestMethod -Uri "$OllamaUrl/api/tags" -TimeoutSec 5
    } catch {
        Write-Warning "Local Ollama endpoint could not be reached: $($_.Exception.Message)"
        return $null
    }
    if (-not $Tags -or -not ($Tags.PSObject.Properties.Name -contains "models")) {
        throw "Local Ollama returned an invalid model list."
    }
    return $Tags
}

function Assert-LocalModel([string]$Model) {
    $Metadata = Invoke-RestMethod -Method Post -Uri "$OllamaUrl/api/show" `
        -ContentType "application/json" -Body (@{model = $Model} | ConvertTo-Json) -TimeoutSec 15
    if ($Metadata.remote_model -or $Metadata.remote_host -or
        $Metadata.details.format -ne "gguf" -or -not $Metadata.model_info) {
        throw "Model $Model is not verifiably local. Cloud/remote models are not supported."
    }
}

function Select-Models([string]$Selection) {
    $Available = @{"1" = "translategemma:4b"; "2" = "translategemma:12b"; "3" = "translategemma:27b"}
    $Result = @()
    foreach ($Choice in ($Selection -split ",")) {
        $Choice = $Choice.Trim()
        if (-not $Available.ContainsKey($Choice)) { throw "Select 1, 2 or 3, separated by commas." }
        $Result += $Available[$Choice]
    }
    return @($Result | Select-Object -Unique)
}

function Test-Whisper([string]$Interpreter) {
    if (-not (Test-Path -LiteralPath $Interpreter -PathType Leaf)) { return $false }
    Push-Location $Root
    try {
        $Probe = Invoke-PythonProbe $Interpreter @("-B", "-c", "from companion.asr import MODEL_DIR; from faster_whisper import WhisperModel; from companion.audio import StreamingVAD; StreamingVAD(); WhisperModel(str(MODEL_DIR), device='cpu', compute_type='int8', local_files_only=True); print('Whisper weights and VAD validated')")
        if ($Probe.ExitCode -ne 0) {
            Write-Warning "Whisper validation failed: $($Probe.Output)"
            return $false
        }
        Write-Host "$($Probe.Output)"
        return $true
    } finally { Pop-Location }
}

function Invoke-Setup {
    if ($env:OS -ne "Windows_NT") { throw "This installer supports Windows only." }
    Write-Host "Local YouTube bilingual subtitles - guided setup"
    Write-Host "Keep this folder at its final location: $Root"
    Write-Host "Downloads require internet. Capture/inference uses local services only."
    Write-Host "GPU and driver: $(Get-NvidiaInfo)"
    $Interpreter = Find-Python312 $Python
    $Chrome = Find-Chrome
    $Tags = Get-OllamaTags
    $VenvPython = "$Root\.venv\Scripts\python.exe"

    if ($CheckOnly) {
        Write-Host "Chrome 116+: $(if ($Chrome) { $Chrome } else { 'MISSING / TOO OLD' })"
        Write-Host "Python 3.12 x64: $(if ($Interpreter) { $Interpreter } else { 'MISSING' })"
        Write-Host "Ollama API: $(if ($Tags) { 'READY' } else { 'NOT RUNNING / NOT INSTALLED' })"
        $WhisperReady = Test-Whisper $VenvPython
        $Key = "HKCU:\Software\Google\Chrome\NativeMessagingHosts\com.local.live_subtitles"
        $NativeReady = (Test-Path $Key) -and
            ((Get-Item $Key).GetValue("") -eq "$Root\companion\native-host.json") -and
            (Test-Path "$Root\companion\native-host.json") -and (Test-Path "$Root\companion\native-host.cmd")
        Write-Host "Whisper/VAD: $WhisperReady ; native host registration: $NativeReady"
        $MissingModels = @()
        $Choices = if ($Models.Count) { $Models } else {
            @("translategemma:4b", "translategemma:12b", "translategemma:27b")
        }
        foreach ($Model in $Choices) {
            if ($Tags -and @($Tags.models.name) -contains $Model) {
                Assert-LocalModel $Model
                Write-Host "Local model installed: $Model"
            } else {
                Write-Host "Model not installed: $Model"
                $MissingModels += $Model
            }
        }
        if (-not $Interpreter -or -not $Chrome -or -not $Tags -or -not $WhisperReady -or
            -not $NativeReady -or ($Models.Count -and $MissingModels.Count) -or
            (-not $Models.Count -and $MissingModels.Count -eq 3)) {
            throw "Some required components are missing. Run Setup.ps1 without -CheckOnly to get installation guidance."
        }
        Write-Host "Read-only checks passed. Model checks do not guarantee sufficient GPU memory or speed."
        return
    }

    if (-not $Chrome) {
        Install-Package "Google.Chrome" "https://www.google.com/chrome/"
        $Chrome = Find-Chrome
        if (-not $Chrome) { throw "Chrome 116+ not detected after installation. Reopen PowerShell and retry." }
    }
    if (-not $Interpreter) {
        if ($Python) { throw "The -Python path must point to 64-bit Python 3.12." }
        Install-Package "Python.Python.3.12" "https://www.python.org/downloads/windows/"
        $Interpreter = Find-Python312
        if (-not $Interpreter) { throw "64-bit Python 3.12 not detected. Reopen PowerShell and retry, or pass -Python." }
    }
    if (-not $Tags) {
        $OllamaInstalled = (Get-Command ollama -ErrorAction SilentlyContinue) -or
            (Test-Path "$env:LOCALAPPDATA\Programs\Ollama\ollama.exe")
        if (-not $OllamaInstalled) { Install-Package "Ollama.Ollama" "https://ollama.com/download/windows" }
        Write-Host "Open Ollama from the Start menu. This script will not start/stop shared services."
        Confirm-Step "After starting Ollama, retry the local connection?"
        $Tags = Get-OllamaTags
        if (-not $Tags) { throw "Ollama must respond at $OllamaUrl. Start Ollama and retry." }
    }
    $Chosen = $Models
    if (-not $Chosen.Count) {
        Write-Host "Choose translation models (downloads are several GB each):"
        Write-Host "1 = TranslateGemma 4B (translategemma:4b, about 3.3 GB; smaller model)"
        Write-Host "2 = TranslateGemma 12B (translategemma:12b, about 8 GB; recommended first)"
        Write-Host "3 = TranslateGemma 27B (translategemma:27b, about 17 GB; high VRAM / slower)"
        Write-Host "Whisper also needs GPU memory. These download sizes are not minimum VRAM requirements."
        $Chosen = Select-Models (Read-Host "Enter numbers separated by commas, e.g. 1,2")
    }
    Confirm-Step "Install/repair project Python dependencies and register the per-user Chrome native host?"
    & "$PSScriptRoot\Install.ps1" -Python $Interpreter
    if (-not (Test-Whisper $VenvPython)) {
        Confirm-Step "Download/repair Whisper large-v3-turbo weights (about 1.6 GB)?"
        & "$PSScriptRoot\Download-Model.ps1"
        if (-not (Test-Whisper $VenvPython)) { throw "Whisper validation still failed after download." }
    }
    foreach ($Model in @($Chosen | Select-Object -Unique)) {
        $Tags = Get-OllamaTags
        if (-not $Tags) { throw "Ollama stopped responding. Start it and rerun setup." }
        if (@($Tags.models.name) -notcontains $Model) {
            Confirm-Step "Download local translation model $Model?"
            $Pull = Invoke-RestMethod -Method Post -Uri "$OllamaUrl/api/pull" `
                -ContentType "application/json" -Body (@{model = $Model; stream = $false} | ConvertTo-Json) `
                -TimeoutSec 7200
            if ($Pull.error -or $Pull.status -ne "success") { throw "Ollama model download failed: $($Pull | ConvertTo-Json -Compress)" }
        }
        $Tags = Get-OllamaTags
        if (-not $Tags -or @($Tags.models.name) -notcontains $Model) {
            throw "Ollama did not report $Model as installed after download."
        }
        Assert-LocalModel $Model
        Write-Host "Verified local model: $Model"
    }
    Write-Host "Checking real CUDA Whisper startup..."
    Push-Location $Root
    try {
        & $VenvPython -c "from companion.asr import Recognizer; Recognizer(); print('CUDA Whisper ready')"
        if ($LASTEXITCODE -ne 0) { throw "CUDA Whisper startup failed. Check your NVIDIA driver and GPU memory." }
    } finally { Pop-Location }
    Write-Host "Setup completed. Chrome extension loading is manual:"
    Write-Host "1. Open chrome://extensions and enable Developer mode."
    Write-Host "2. Load unpacked -> $Root\extension"
    Write-Host "3. Refresh YouTube, open extension controls, select an installed model, save and restart capture."
    Write-Host "Installed models: $($Chosen -join ', '). Existing extension model settings were not changed."
}

if ($MyInvocation.InvocationName -ne ".") { Invoke-Setup }
