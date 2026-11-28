$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$Key = "HKCU:\Software\Google\Chrome\NativeMessagingHosts\com.local.live_subtitles"
if (Test-Path $Key) {
    $Registered = (Get-Item $Key).GetValue("")
    if ($Registered -ne "$Root\companion\native-host.json") {
        throw "The registered host belongs to another installation; nothing was removed."
    }
    Remove-Item $Key
}
foreach ($Name in @("native-host.json", "native-host.cmd")) {
    $Path = Join-Path "$Root\companion" $Name
    if (Test-Path $Path) { Remove-Item -LiteralPath $Path }
}
Write-Output "Native host registration removed. Virtual environment and models were kept."
