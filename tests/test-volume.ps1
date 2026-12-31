# Create a disposable FAT32 test volume on the hosted Windows runner only.
$ErrorActionPreference = 'Stop'
if ($env:TEST_ENVIRONMENT -ne 'github-hosted') { throw 'Requires a hosted test runner' }
# Keep release checks out of the user's diagnostics.
New-Item -ItemType Directory -Force -Path "$env:INSTALL\diagnostics" | Out-Null
New-Item -ItemType File -Force -Path "$env:INSTALL\diagnostics\disabled" | Out-Null
$image = Join-Path $env:RUNNER_TEMP ("music-" + [guid]::NewGuid() + ".vhd")
$script = "$image.txt"
"create vdisk file=`"$image`" maximum=128 type=expandable" | Set-Content -Encoding ascii $script
diskpart.exe /s $script
if ($LASTEXITCODE -or !(Test-Path $image)) { throw 'Test image creation failed' }

$mounted = Mount-DiskImage -ImagePath $image -PassThru
try {
    $disk = $mounted | Get-Disk
    if (!$disk -or $disk.Count -ne 1 -or $disk.IsBoot -or $disk.IsSystem -or
        $disk.PartitionStyle -ne 'RAW' -or $disk.Size -gt 129MB -or $disk.Size -lt 126MB) {
        throw 'Expected the new empty 128 MB image'
    }
    $partition = $disk | Initialize-Disk -PartitionStyle MBR -PassThru |
        New-Partition -UseMaximumSize -AssignDriveLetter
    $volume = $partition | Format-Volume -FileSystem FAT32 -NewFileSystemLabel UDISK -Confirm:$false
    if (!$volume.DriveLetter -or $volume.FileSystem -ne 'FAT32') { throw 'Missing test volume' }
    $env:TEST_USB = "$($volume.DriveLetter):\"
    $env:TEST_IMAGE = $image
    $env:TEST_DISK = $disk.Number
    $extra = @()
    if ($env:LIVE -eq 'true') { $extra += '--live' }
    & "$env:INSTALL\base\python\python.exe" -I -B -X utf8 tests/windows_smoke.py @extra
    if ($LASTEXITCODE) { throw 'Windows tests failed' }
} finally {
    if ((Get-DiskImage -ImagePath $image).Attached) { Dismount-DiskImage -ImagePath $image }
    Remove-Item -LiteralPath $image, $script
}
