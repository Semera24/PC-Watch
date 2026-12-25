# Carries out ONE action that the user confirmed in the PC Watch window.
# -Data is base64 JSON built by server.py. Exit codes: 0 done, 1 failed,
# 5 needs administrator rights, 6 administrator prompt was declined.
param([Parameter(Mandatory)][string]$Data, [switch]$Elevate)
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding $false

if ($Elevate) {
    if ($Data -notmatch '^[A-Za-z0-9+/=]+$') { exit 1 }
    try {
        $p = Start-Process powershell.exe -Verb RunAs -WindowStyle Hidden -Wait -PassThru -ArgumentList (
            '-NoProfile -NonInteractive -ExecutionPolicy Bypass -File "{0}" -Data {1}' -f $PSCommandPath, $Data)
        exit $p.ExitCode
    } catch { exit 6 }
}

try {
    $a = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($Data)) | ConvertFrom-Json
    switch ($a.op) {
        'end' {
            foreach ($t in $a.targets) {
                # Check the start time too: Windows reuses process ids.
                $c = Get-CimInstance Win32_Process -Filter "ProcessId=$([int]$t.pid)"
                if ($c -and $c.CreationDate.ToString('yyyy-MM-dd HH:mm:ss') -eq $t.started) {
                    try { Stop-Process -Id ([int]$t.pid) -Force }
                    catch { if (Get-Process -Id ([int]$t.pid) -ErrorAction SilentlyContinue) { throw } }
                }
            }
        }
        'startup' {
            # The same on/off switch that Task Manager uses. The entry itself is kept.
            $k = $a.key
            if (-not (Test-Path $k)) { New-Item -Path $k -Force | Out-Null }
            $bytes = New-Object byte[] 12
            $bytes[0] = $(if ($a.enable) { 2 } else { 3 })
            if (-not $a.enable) { [BitConverter]::GetBytes([DateTime]::UtcNow.ToFileTimeUtc()).CopyTo($bytes, 4) }
            New-ItemProperty -Path $k -Name $a.name -Value $bytes -PropertyType Binary -Force | Out-Null
        }
        'task' {
            if ($a.enable) { Enable-ScheduledTask -TaskPath $a.where -TaskName $a.name | Out-Null }
            else { Disable-ScheduledTask -TaskPath $a.where -TaskName $a.name | Out-Null }
        }
        'service' {
            if ($a.enable) { Set-Service -Name $a.name -StartupType $a.mode }
            else { Set-Service -Name $a.name -StartupType Disabled }
        }
        'block' {
            $n = 'PC Watch block: ' + $a.path
            Get-NetFirewallRule -DisplayName $n -ErrorAction SilentlyContinue | Remove-NetFirewallRule
            foreach ($dir in 'Outbound', 'Inbound') {
                New-NetFirewallRule -DisplayName $n -Group 'PC Watch' -Program $a.path -Direction $dir -Action Block | Out-Null
            }
        }
        'unblock' {
            Get-NetFirewallRule -DisplayName ('PC Watch block: ' + $a.path) | Where-Object { $_.Group -eq 'PC Watch' } | Remove-NetFirewallRule
        }
        'cleanup' {
            # Fixed Windows folders only. Links are never followed, and anything in use is skipped.
            foreach ($f in @{ p = "$env:SystemRoot\SoftwareDistribution\Download"; d = 10 }, @{ p = "$env:SystemRoot\Temp"; d = 2 }) {
                $limit = (Get-Date).AddDays(-$f.d)
                foreach ($i in Get-ChildItem -LiteralPath $f.p -Force -ErrorAction SilentlyContinue) {
                    if ($i.Attributes -band [IO.FileAttributes]::ReparsePoint) { continue }
                    $all = @($i) + @(if ($i.PSIsContainer) { Get-ChildItem -LiteralPath $i.FullName -Recurse -Force -ErrorAction SilentlyContinue })
                    if ($all | Where-Object { $_.LastWriteTime -gt $limit -or $_.CreationTime -gt $limit }) { continue }
                    try { if ($i.PSIsContainer) { [IO.Directory]::Delete($i.FullName, $true) } else { [IO.File]::Delete($i.FullName) } } catch { }
                }
            }
        }
        default { throw 'Unknown action.' }
    }
    exit 0
} catch {
    $e = $_
    [Console]::Out.WriteLine($e.Exception.Message)
    $codes = @($e.Exception.HResult, $e.Exception.NativeErrorCode, $e.Exception.InnerException.NativeErrorCode, $e.Exception.InnerException.HResult)
    if ($e.CategoryInfo.Category -eq 'PermissionDenied' -or $codes -contains 5 -or $codes -contains -2147024891 -or $e.Exception -is [UnauthorizedAccessException] -or $e.Exception -is [Security.SecurityException]) { exit 5 }
    exit 1
}
