# Creates the PC Watch icon and a desktop shortcut. Run again if you move this folder.
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Drawing
$here = $PSScriptRoot
$bmp = New-Object System.Drawing.Bitmap 256, 256
$g = [System.Drawing.Graphics]::FromImage($bmp)
$g.SmoothingMode = 'AntiAlias'
$shield = New-Object System.Drawing.Drawing2D.GraphicsPath
$shield.AddLine(128, 12, 228, 48)
$shield.AddBezier(228, 48, 232, 150, 200, 210, 128, 246)
$shield.AddBezier(128, 246, 56, 210, 24, 150, 28, 48)
$shield.CloseFigure()
$g.FillPath((New-Object System.Drawing.SolidBrush ([System.Drawing.Color]::FromArgb(11, 110, 117))), $shield)
$pen = New-Object System.Drawing.Pen ([System.Drawing.Color]::White), 24
$pen.StartCap = 'Round'; $pen.EndCap = 'Round'; $pen.LineJoin = 'Round'
$g.DrawLines($pen, [System.Drawing.Point[]]@('78,128', '114,166', '180,92'))
$g.Dispose()
$ms = New-Object IO.MemoryStream
$bmp.Save($ms, [System.Drawing.Imaging.ImageFormat]::Png)
$png = $ms.ToArray()
# An .ico file is a 22-byte header followed by the PNG image.
$w = New-Object IO.BinaryWriter ([IO.File]::Create("$here\icon.ico"))
$w.Write([byte[]](0, 0, 1, 0, 1, 0, 0, 0, 0, 0, 1, 0, 32, 0)); $w.Write([int]$png.Length); $w.Write([int]22); $w.Write($png); $w.Close()

$exe = "$here\release\PC Watch.exe"
$link = Join-Path ([Environment]::GetFolderPath('Desktop')) 'PC Watch.lnk'
$s = (New-Object -ComObject WScript.Shell).CreateShortcut($link)
# Use the .exe when it has been built, otherwise run the script with Python.
if (Test-Path $exe) { $s.TargetPath = $exe; $s.Arguments = '' }
else { $s.TargetPath = (Get-Command pythonw.exe).Source; $s.Arguments = "`"$here\server.py`"" }
$s.WorkingDirectory = $here
$s.IconLocation = "$here\icon.ico"
$s.Description = 'See what is running on this PC'
$s.Save()
"Created $link"
