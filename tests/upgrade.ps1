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
New-Item -ItemType Directory -Force -Path "$install\diagnostics" | Out-Null
New-Item -ItemType File -Force -Path "$install\diagnostics\disabled" | Out-Null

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
$filename = "test-$([guid]::NewGuid()).mp3"
$music = Join-Path ([Environment]::GetFolderPath("MyMusic", "Create")) 'τραγούδια\Νησιώτικα'
$desktop = Join-Path ([Environment]::GetFolderPath("Desktop")) 'youtube-downloader\τραγούδια\Νησιώτικα'
$old = Join-Path $music $filename
$new = Join-Path $desktop $filename
New-Item -ItemType Directory -Force -Path $music | Out-Null
Set-Content -LiteralPath $old -Value "test track" -Encoding ascii
$expected = (Get-FileHash $old).Hash
$second = Open-Downloader
$child = Get-CimInstance Win32_Process -Filter "ProcessId=$($second.Id)"
if (!$child.CommandLine.Contains("updates\$version\app\run.py")) { throw 'New release was not activated' }
for ($i=0; $i -lt 15 -and (Test-Path $old); $i++) { Start-Sleep 1 }
if ((Test-Path $old) -or !(Test-Path $new) -or (Get-FileHash $new).Hash -ne $expected) {
    throw 'The downloaded song was not recovered in the original Desktop library'
}
Write-Host "Previous Music download recovered in original Desktop category"
Close-Downloader $second
Write-Host "Original v1.0.0 installation automatically upgraded to $Tag using the same desktop shortcut"
