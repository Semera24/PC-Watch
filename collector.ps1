# Read-only data collector. server.py sends one command per line on stdin
# and gets one line of JSON back. Nothing here changes any Windows setting.
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding $false
$script:errs = @()

function Invoke-Check($name, [scriptblock]$body) {
    try { & $body } catch { $script:errs += "${name}: $($_.Exception.Message)" }
}

function Get-FastData {
    $ram = @{}
    Invoke-Check 'Memory per program' {
        # Private memory only, the same number Task Manager shows.
        Get-CimInstance -Query 'SELECT IDProcess, WorkingSetPrivate FROM Win32_PerfRawData_PerfProc_Process' | ForEach-Object { $ram[[string]$_.IDProcess] = $_.WorkingSetPrivate }
    }
    $procs = @(Invoke-Check 'Running programs' {
        Get-CimInstance Win32_Process | Where-Object { $_.ProcessId -ne 0 } | ForEach-Object {
            [ordered]@{ pid = $_.ProcessId; ppid = $_.ParentProcessId; name = $_.Name; path = ($_.ExecutablePath -replace '^\\\\\?\\')
                cmd = $_.CommandLine; commit = $_.PrivatePageCount; cpu = $_.KernelModeTime + $_.UserModeTime
                ram = $(if ($ram.ContainsKey([string]$_.ProcessId)) { $ram[[string]$_.ProcessId] } else { $_.WorkingSetSize })
                started = $(if ($_.CreationDate) { $_.CreationDate.ToString('yyyy-MM-dd HH:mm:ss') } else { '' }) }
        }
    })
    $conns = @(Invoke-Check 'Network connections' {
        Get-NetTCPConnection | Where-Object { $_.State -in 'Established', 'Listen', 'SynSent' } | ForEach-Object {
            [ordered]@{ pid = $_.OwningProcess; state = [string]$_.State; laddr = $_.LocalAddress; lport = $_.LocalPort
                raddr = $_.RemoteAddress; rport = $_.RemotePort }
        }
    })
    $dns = @(Invoke-Check 'DNS names' {
        Get-DnsClientCache | Where-Object { $_.Data -and $_.Type -in 1, 28 } | ForEach-Object {
            [ordered]@{ name = $_.Entry; ip = $_.Data }
        }
    })
    # Some PCs have no such sensors, so a failure here is not a problem to report.
    $heat = @(try { Get-CimInstance Win32_PerfFormattedData_Counters_ThermalZoneInformation | ForEach-Object { @{ name = $_.Name; k10 = $_.HighPrecisionTemperature } } } catch { })
    @{ procs = $procs; conns = $conns; dns = $dns; heat = $heat }
}

function Test-StartupOn($hive, $sub, $name) {
    # Task Manager stores its on/off switch here. An odd first byte means off.
    $k = "${hive}\Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\$sub"
    if (-not (Test-Path $k)) { return $true }
    $v = (Get-Item $k).GetValue($name)
    -not ($v -is [byte[]] -and $v.Length -gt 0 -and ($v[0] -band 1))
}

function Get-Battery {
    if ($null -ne $script:battery) { return $script:battery }
    $b = @{}
    if (Get-CimInstance Win32_Battery -ErrorAction SilentlyContinue) {
        $f = Join-Path ([IO.Path]::GetTempPath()) ('pcwatch-battery-' + [Guid]::NewGuid().ToString('N') + '.xml')
        try {
            # Windows' own battery report is the only place that shows the size when new without administrator rights.
            & "$env:SystemRoot\System32\powercfg.exe" /batteryreport /xml /output $f | Out-Null
            $x = [xml](Get-Content -LiteralPath $f -Raw)
            $one = @($x.BatteryReport.Batteries.Battery)[0]
            $b = @{ design = [int64]$one.DesignCapacity; full = [int64]$one.FullChargeCapacity; cycles = [int]$one.CycleCount }
        } catch { } finally { Remove-Item -LiteralPath $f -Force -ErrorAction SilentlyContinue }
    }
    $script:battery = $b
    $b
}

function Get-SlowData {
    $startup = @()
    $startup += @(Invoke-Check 'Startup registry keys' {
        $keys = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Run',
                'HKCU:\Software\Microsoft\Windows\CurrentVersion\RunOnce',
                'HKLM:\Software\Microsoft\Windows\CurrentVersion\Run',
                'HKLM:\Software\Microsoft\Windows\CurrentVersion\RunOnce',
                'HKLM:\Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Run'
        foreach ($k in $keys) {
            if (Test-Path $k) {
                $item = Get-Item $k
                foreach ($n in $item.GetValueNames()) {
                    $sub = $(if ($k -like '*WOW6432Node*') { 'Run32' } else { 'Run' })
                    [ordered]@{ kind = 'Startup'; name = $n; key = $n; cmd = [string]$item.GetValue($n); where = $k; info = ''; mode = ''
                        enabled = $(if ($k -like '*RunOnce') { $true } else { Test-StartupOn $k.Substring(0, 5) $sub $n }) }
                }
            }
        }
    })
    $startup += @(Invoke-Check 'Startup folders' {
        $sh = New-Object -ComObject WScript.Shell
        foreach ($d in [Environment]::GetFolderPath('Startup'), [Environment]::GetFolderPath('CommonStartup')) {
            if ($d -and (Test-Path $d)) {
                Get-ChildItem $d -File -Force | Where-Object { $_.Name -ne 'desktop.ini' } | ForEach-Object {
                    $c = '"' + $_.FullName + '"'
                    if ($_.Extension -eq '.lnk') { $l = $sh.CreateShortcut($_.FullName); $c = '"' + $l.TargetPath + '" ' + $l.Arguments }
                    $hive = $(if ($d -eq [Environment]::GetFolderPath('Startup')) { 'HKCU:' } else { 'HKLM:' })
                    [ordered]@{ kind = 'Startup'; name = $_.Name; key = $_.Name; cmd = $c; where = $d; info = ''; mode = ''
                        enabled = (Test-StartupOn $hive 'StartupFolder' $_.Name) }
                }
            }
        }
    })
    $startup += @(Invoke-Check 'Scheduled tasks' {
        Get-ScheduledTask | ForEach-Object {
            $t = $_
            foreach ($a in $t.Actions) {
                if ($a.Execute) {
                    [ordered]@{ kind = 'Scheduled task'; name = $t.TaskName; cmd = '"' + $a.Execute.Trim('"') + '" ' + $a.Arguments; where = $t.TaskPath
                        key = $t.TaskName; info = [string]$t.Description; mode = ''; enabled = ([string]$t.State -ne 'Disabled') }
                }
            }
        }
    })
    $startup += @(Invoke-Check 'Services' {
        Get-CimInstance Win32_Service | Where-Object { $_.PathName } | ForEach-Object {
            [ordered]@{ kind = 'Service'; name = $_.DisplayName; cmd = $_.PathName; where = "$($_.StartMode), $($_.State)"
                key = $_.Name; info = [string]$_.Description; mode = [string]$_.StartMode; enabled = ($_.StartMode -ne 'Disabled') }
        }
    })

    $sec = @{}
    Invoke-Check 'Antivirus products' {
        $sec.av = @(Get-CimInstance -Namespace root/SecurityCenter2 -ClassName AntiVirusProduct | ForEach-Object { $_.displayName })
    }
    Invoke-Check 'Defender status' {
        $m = Get-MpComputerStatus
        $sec.defender = @{ mode = [string]$m.AMRunningMode; realtime = [bool]$m.RealTimeProtectionEnabled; tamper = [bool]$m.IsTamperProtected
            sigAge = [int]$m.AntivirusSignatureAge
            quick = $(if ($m.QuickScanEndTime) { $m.QuickScanEndTime.ToString('yyyy-MM-dd HH:mm') } else { '' })
            full = $(if ($m.FullScanEndTime) { $m.FullScanEndTime.ToString('yyyy-MM-dd HH:mm') } else { '' }) }
    }
    Invoke-Check 'Defender threat history' {
        $names = @{}; Get-MpThreat | ForEach-Object { $names["$($_.ThreatID)"] = $_.ThreatName }
        $sec.threats = @(Get-MpThreatDetection | Sort-Object InitialDetectionTime -Descending | Select-Object -First 20 | ForEach-Object {
            @{ name = $names["$($_.ThreatID)"]; time = $_.InitialDetectionTime.ToString('yyyy-MM-dd HH:mm'); ok = [bool]$_.ActionSuccess; what = [string]($_.Resources -join '; ') }
        })
    }
    Invoke-Check 'Firewall' {
        $sec.firewall = @(Get-NetFirewallProfile -PolicyStore ActiveStore | ForEach-Object { @{ name = $_.Name; on = ([string]$_.Enabled -eq 'True') } })
    }
    Invoke-Check 'Remote Desktop' {
        $sec.rdp = ((Get-ItemProperty 'HKLM:\System\CurrentControlSet\Control\Terminal Server').fDenyTSConnections -eq 0)
    }
    Invoke-Check 'Administrator accounts' {
        $sec.admins = @(Get-LocalGroupMember -SID 'S-1-5-32-544' | ForEach-Object { $_.Name })
    }
    Invoke-Check 'Hosts file' {
        $sec.hosts = @(Get-Content "$env:SystemRoot\System32\drivers\etc\hosts" | ForEach-Object { ([string]$_ -replace '#.*').Trim() } | Where-Object { $_ })
    }
    Invoke-Check 'Proxy' {
        $p = Get-ItemProperty 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Internet Settings'
        $sec.proxy = $(if ($p.ProxyEnable -eq 1) { [string]$p.ProxyServer } else { '' })
        $sec.pac = [string]$p.AutoConfigURL
    }
    $blocked = @(Invoke-Check 'Blocked programs' {
        Get-NetFirewallRule -Group 'PC Watch' -ErrorAction SilentlyContinue | ForEach-Object { $_.DisplayName -replace '^PC Watch block: ' } | Select-Object -Unique
    })
    $apps = @(Invoke-Check 'App shortcuts' {
        $sh = New-Object -ComObject WScript.Shell
        foreach ($d in 'Desktop', 'CommonDesktopDirectory', 'Programs', 'CommonPrograms') {
            $p = [Environment]::GetFolderPath($d)
            if ($p -and (Test-Path $p)) {
                Get-ChildItem $p -Filter *.lnk -Recurse -File -ErrorAction SilentlyContinue | ForEach-Object {
                    $l = $sh.CreateShortcut($_.FullName)
                    if ($l.TargetPath -like '*.exe') { [ordered]@{ title = $_.BaseName; path = $l.TargetPath; args = $l.Arguments; link = $_.FullName } }
                }
            }
        }
    })
    $drives = @(Invoke-Check 'Disk health' {
        Get-PhysicalDisk | ForEach-Object { @{ name = $_.FriendlyName; type = [string]$_.MediaType; health = [string]$_.HealthStatus; size = $_.Size } }
    })
    $boot = (Get-CimInstance Win32_OperatingSystem).LastBootUpTime.ToString('yyyy-MM-dd HH:mm')
    @{ startup = $startup; security = $sec; blocked = $blocked; apps = $apps; drives = $drives; battery = (Get-Battery); boot = $boot }
}

function Get-Signatures($paths) {
    $out = @(foreach ($p in $paths) {
        try {
            $s = Get-AuthenticodeSignature -LiteralPath $p
            $pub = ''
            if ($s.SignerCertificate) { $pub = $s.SignerCertificate.GetNameInfo('SimpleName', $false) }
            $v = [Diagnostics.FileVersionInfo]::GetVersionInfo($p)
            @{ path = $p; status = [string]$s.Status; publisher = $pub; desc = ([string]$v.FileDescription).Trim(); product = ([string]$v.ProductName).Trim() }
        } catch { @{ path = $p; status = 'Unknown'; publisher = ''; desc = ''; product = '' } }
    })
    @{ sigs = $out }
}

function Show-Alert($text) {
    Add-Type -AssemblyName System.Windows.Forms, System.Drawing
    if ($script:icon) { $script:icon.Dispose() }
    $script:icon = New-Object System.Windows.Forms.NotifyIcon
    $script:icon.Icon = [System.Drawing.SystemIcons]::Warning
    $script:icon.Text = 'PC Watch'
    $script:icon.Visible = $true
    $script:icon.ShowBalloonTip(10000, 'PC Watch', $text, 'Warning')
    @{ shown = $true }
}

while ($null -ne ($line = [Console]::In.ReadLine())) {
    $script:errs = @()
    $res = @{}
    try {
        $req = $line | ConvertFrom-Json
        switch ($req.op) {
            'fast'   { $res = Get-FastData }
            'slow'   { $res = Get-SlowData }
            'sig'    { $res = Get-Signatures $req.paths }
            'notify' { $res = Show-Alert $req.text }
        }
    } catch { $script:errs += $_.Exception.Message }
    $res.errors = @($script:errs)
    [Console]::Out.WriteLine(($res | ConvertTo-Json -Depth 6 -Compress))
    [Console]::Out.Flush()
}
if ($script:icon) { $script:icon.Dispose() }
