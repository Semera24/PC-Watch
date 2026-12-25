# Makes "release\PC Watch.exe". Needs PyInstaller: pip install pyinstaller
# Or name one you already have: .\build.ps1 -PyInstaller C:\path\pyinstaller.exe
param([string]$PyInstaller = 'pyinstaller')
$here = $PSScriptRoot
$work = Join-Path ([IO.Path]::GetTempPath()) 'pcwatch-build'
$parts = 'collector.ps1', 'action.ps1', 'dashboard.html', 'tools.js', 'style.css', 'icon.ico' | ForEach-Object { '--add-data'; "$here\$_;." }
& $PyInstaller --noconfirm --clean --onefile --noconsole --log-level WARN --name 'PC Watch' --icon "$here\icon.ico" --version-file "$here\version.txt" `
    --distpath "$here\release" --workpath $work --specpath $work $parts "$here\server.py"
if ($LASTEXITCODE) { exit $LASTEXITCODE }
$exe = Get-Item "$here\release\PC Watch.exe"
'{0}  {1:N1} MB  SHA256 {2}' -f $exe.FullName, ($exe.Length / 1MB), (Get-FileHash $exe).Hash
