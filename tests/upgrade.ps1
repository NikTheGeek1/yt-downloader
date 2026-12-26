# Exercise the published feed with the original launcher on a clean Windows runner.
param([Parameter(Mandatory=$true)][string]$Tag)
$ErrorActionPreference = 'Stop'
if ($Tag -notmatch '^v\d+\.\d+\.\d+$') { throw 'Invalid version' }
$version = $Tag.Substring(1)
$install = $env:INSTALL
$shortcut = Join-Path ([Environment]::GetFolderPath('Desktop')) 'YT Downloader.lnk'
$original = Join-Path $env:RUNNER_TEMP 'YT-Downloader-1.0.0.exe'
Invoke-WebRequest -Uri 'https://github.com/NikTheGeek1/yt-downloader/releases/download/v1.0.0/YT-Downloader-Setup.exe' -OutFile $original
if ((Get-FileHash $original).Hash -ne 'ec5e6c28dca1cefe2a3b5d3752d5795e679d92e7ba541595118f0603e48e4005') {
    throw 'Original installer checksum mismatch'
}
$p = Start-Process $original -ArgumentList '/S' -Wait -PassThru
if ($p.ExitCode -or (Test-Path "$install\updates\$version")) { throw 'Expected a fresh base installation' }

function Open-Downloader {
    Start-Process $shortcut
    for ($i=0; $i -lt 50; $i++) {
        Start-Sleep 1
        $app = Get-Process -Name pythonw -ErrorAction SilentlyContinue | Where-Object { $_.MainWindowTitle -eq 'YT Downloader' }
        if ($app -and (Test-Path "$install\started")) { return $app }
    }
    throw 'No application window'
}

function Close-Downloader($app) {
    if (!$app.CloseMainWindow() -or !$app.WaitForExit(15000) -or $app.ExitCode) { throw 'Close failed' }
    Start-Sleep 2
}

$first = Open-Downloader
for ($i=0; $i -lt 120; $i++) {
    if (Test-Path "$install\updates\$version\latest.json") { break }
    Start-Sleep 1
}
if (!(Test-Path "$install\updates\$version\latest.json")) { throw 'The original launcher did not stage the public release' }
Close-Downloader $first
$second = Open-Downloader
$child = Get-CimInstance Win32_Process -Filter "ProcessId=$($second.Id)"
if (!$child.CommandLine.Contains("updates\$version\app\run.py")) { throw 'New release was not activated' }
Close-Downloader $second
Write-Host "Original v1.0.0 installation automatically upgraded to $Tag using the same desktop shortcut"
