import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SETUP = ROOT / "scripts" / "Setup.ps1"
pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows PowerShell installer")


def run_setup_code(code):
    source = str(SETUP).replace("'", "''")
    result = subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command",
         f"$ErrorActionPreference = 'Stop'; . '{source}'; {code}"],
        cwd=ROOT, capture_output=True, text=True, timeout=30,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    return result.stdout.strip()


def test_setup_and_install_parse_in_windows_powershell():
    for name in ("Setup.ps1", "Install.ps1"):
        path = str(ROOT / "scripts" / name).replace("'", "''")
        run_setup_code(
            f"$tokens = $null; $errors = $null; "
            f"[void][System.Management.Automation.Language.Parser]::ParseFile('{path}', "
            "[ref]$tokens, [ref]$errors); if ($errors.Count) { throw ($errors | Out-String) }"
        )


def test_model_menu_accepts_multiple_choices_and_rejects_invalid_input():
    result = run_setup_code(
        "$models = @(Select-Models '1, 2, 3, 2'); "
        "$rejected = $false; try { Select-Models '1,4' } catch { $rejected = $true }; "
        "if (-not $rejected) { throw 'Invalid choice accepted' }; "
        "$models | ConvertTo-Json -Compress"
    )
    assert json.loads(result) == ["translategemma:4b", "translategemma:12b", "translategemma:27b"]


def test_declined_installation_never_invokes_package_manager():
    run_setup_code(
        "function Read-Host { return 'n' }; "
        "function winget { throw 'Installer should never be called' }; "
        "$rejected = $false; try { Install-Package 'Python.Python.3.12' 'https://www.python.org/' } "
        "catch { if ($_.Exception.Message -notlike 'Cancelled:*') { throw }; $rejected = $true }; "
        "if (-not $rejected) { throw 'Declined installation continued' }"
    )


def test_ollama_probe_distinguishes_unavailable_and_malformed_responses():
    run_setup_code(
        "function Invoke-RestMethod { throw 'Connection refused' }; "
        "if ($null -ne (Get-OllamaTags)) { throw 'Unavailable endpoint reported ready' }; "
        "function Invoke-RestMethod { return [pscustomobject]@{unexpected = @()} }; "
        "$rejected = $false; try { Get-OllamaTags } "
        "catch { $rejected = $_.Exception.Message -like '*invalid model list*' }; "
        "if (-not $rejected) { throw 'Malformed response accepted' }; "
        "function Invoke-RestMethod { return [pscustomobject]@{models = @()} }; "
        "if ($null -eq (Get-OllamaTags)) { throw 'Empty installed-model list is a valid endpoint' }"
    )


def test_remote_models_are_rejected_before_subtitle_use():
    run_setup_code(
        "function Invoke-RestMethod { return [pscustomobject]@{remote_host = 'https://example.invalid'} }; "
        "$rejected = $false; try { Assert-LocalModel 'qwen2.5:14b' } catch { $rejected = $true }; "
        "if (-not $rejected) { throw 'Cloud model accepted' }; "
        "function Invoke-RestMethod { return [pscustomobject]@{"
        "details = [pscustomobject]@{format = 'gguf'}; model_info = @{local = $true}} }; "
        "Assert-LocalModel 'translategemma:12b'"
    )


def test_explicit_python_path_is_validated_not_replaced_by_another_installation():
    interpreter = sys.executable.replace("'", "''")
    run_setup_code(
        f"if ((Find-Python312 '{interpreter}') -ne '{interpreter}') {{ throw 'Valid Python rejected' }}; "
        "if ($null -ne (Find-Python312 'Z:\\missing\\python.exe')) { throw 'Missing explicit path accepted' }"
    )


def test_chrome_detection_rejects_old_versions():
    run_setup_code(
        "function Test-Path { param($Path, $LiteralPath, $PathType); return [bool]$LiteralPath }; "
        "function Get-Item { return [pscustomobject]@{VersionInfo = [pscustomobject]@{"
        "ProductVersion = '115.0.0.0'}} }; "
        "if ($null -ne (Find-Chrome)) { throw 'Old Chrome accepted' }; "
        "function Get-Item { return [pscustomobject]@{VersionInfo = [pscustomobject]@{"
        "ProductVersion = '116.0.0.0'}} }; "
        "if (-not (Find-Chrome)) { throw 'Supported Chrome rejected' }"
    )


def test_failed_python_probe_returns_exit_code_and_diagnostics_instead_of_aborting_repairs():
    interpreter = sys.executable.replace("'", "''")
    run_setup_code(
        f"$probe = Invoke-PythonProbe '{interpreter}' @('-c', "
        "'import sys; print(chr(98)+chr(97)+chr(100), file=sys.stderr); sys.exit(2)'); "
        "if ($probe.ExitCode -ne 2 -or ($probe.Output | Out-String) -notlike '*bad*') "
        "{ throw 'Failed probe did not preserve failure diagnostics' }"
    )


@pytest.mark.parametrize("requested,passes", [
    ("@()", True),
    ("@('translategemma:4b')", True),
    ("@('translategemma:4b','translategemma:12b')", False),
])
def test_check_only_never_installs_and_requires_all_explicitly_selected_models(requested, passes):
    run_setup_code(
        f"$CheckOnly = $true; $Models = {requested}; "
        "function Get-NvidiaInfo { return 'Test GPU' }; "
        "function Find-Chrome { return 'chrome.exe' }; "
        "function Find-Python312 { return 'python.exe' }; "
        "function Get-OllamaTags { return [pscustomobject]@{models = @("
        "[pscustomobject]@{name = 'translategemma:4b'})} }; "
        "function Test-Whisper { return $true }; "
        "function Assert-LocalModel { }; "
        "function Install-Package { throw 'INSTALLATION MUST NOT RUN' }; "
        "function Confirm-Step { throw 'PROMPTS MUST NOT RUN' }; "
        "function Test-Path { return $true }; "
        "function Get-Item { $item = [pscustomobject]@{}; "
        "$item | Add-Member ScriptMethod GetValue { return \"$Root\\companion\\native-host.json\" }; "
        "return $item }; "
        "$passed = $true; try { Invoke-Setup } catch { "
        "if ($_.Exception.Message -notlike 'Some required components are missing*') { throw }; "
        "$passed = $false }; "
        f"if ($passed -ne ${str(passes).lower()}) {{ throw 'Incorrect check-only outcome' }}"
    )
