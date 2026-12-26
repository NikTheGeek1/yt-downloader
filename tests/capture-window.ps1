# Capture only the app window on the disposable Windows test desktop.
param([Parameter(Mandatory=$true)][long]$WindowHandle, [Parameter(Mandatory=$true)][string]$Name)
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Drawing
Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
public class WindowBounds {
    [DllImport("user32.dll")]
    public static extern IntPtr GetAncestor(IntPtr hwnd, uint flags);
    [DllImport("dwmapi.dll")]
    public static extern int DwmGetWindowAttribute(IntPtr hwnd, int attribute, [Out] int[] rect, int size);
}
'@
$frame = [WindowBounds]::GetAncestor([IntPtr]$WindowHandle, 2)
$rect = [int[]]::new(4)
if ([WindowBounds]::DwmGetWindowAttribute($frame, 9, $rect, 16)) { throw 'No window bounds' }
$bounds = [System.Drawing.Rectangle]::FromLTRB($rect[0], $rect[1], $rect[2], $rect[3])
$bmp = [System.Drawing.Bitmap]::new($bounds.Width, $bounds.Height)
$graphics = [System.Drawing.Graphics]::FromImage($bmp)
$graphics.CopyFromScreen($bounds.Location, [System.Drawing.Point]::Empty, $bounds.Size)
$bmp.Save("$env:RUNNER_TEMP\$Name.png", [System.Drawing.Imaging.ImageFormat]::Png)
$graphics.Dispose()
$bmp.Dispose()
