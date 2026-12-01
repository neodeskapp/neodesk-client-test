# The first start of NeoDesk Desktop on Windows (platform job), on x64 and
# ARM64: the portable exe before any install, then the MSI with its service
# and tray, the window after the install, and the uninstall.
# Env: NEW_DESKTOP (folder with the build's MSI and exe), ARCH, OUT.
$ErrorActionPreference = 'Continue'
New-Item -ItemType Directory -Force -Path $env:OUT | Out-Null
$results = Join-Path $env:OUT 'results.txt'
Set-Content -Path $results -Value '' -Encoding utf8
function Record($kind, $name, $detail = '') { $line = "$kind`t$name`t$detail"; Add-Content -Path $results -Value $line -Encoding utf8; Write-Host $line }
function Check($name, [scriptblock]$test, $detail = '') { $ok = $false; try { $ok = [bool](& $test) } catch { $detail = "$detail $($_.Exception.Message)" }; if ($ok) { Record PASS $name $detail } else { Record FAIL $name $detail } }
function Info($name, $detail) { Record INFO $name "$detail" }
Add-Type -AssemblyName System.Windows.Forms, System.Drawing
function Shot($name) {
  try {
    $b = [System.Windows.Forms.SystemInformation]::VirtualScreen
    $bmp = New-Object System.Drawing.Bitmap $b.Width, $b.Height
    $g = [System.Drawing.Graphics]::FromImage($bmp)
    $g.CopyFromScreen($b.Left, $b.Top, 0, 0, $bmp.Size)
    $bmp.Save((Join-Path $env:OUT "$name.png"), [System.Drawing.Imaging.ImageFormat]::Png)
    $g.Dispose(); $bmp.Dispose()
  } catch { Info "screenshot $name" $_.Exception.Message }
}
function Processes {
  Get-CimInstance Win32_Process -Filter "Name='neodesk.exe'" -ErrorAction SilentlyContinue |
    ForEach-Object { $o = Invoke-CimMethod -InputObject $_ -MethodName GetOwner -ErrorAction SilentlyContinue; "$($_.ProcessId)/s$($_.SessionId)/$($o.User) $($_.CommandLine)" }
}
function Windows-Titles { Get-Process neodesk -ErrorAction SilentlyContinue | Where-Object { $_.MainWindowTitle } | ForEach-Object { "$($_.Id):$($_.MainWindowTitle)" } }
function Log-Errors($dir) {
  Get-ChildItem $dir -Recurse -Filter '*.log' -ErrorAction SilentlyContinue |
    Select-String -Pattern 'panicked|\[ERROR\]' -ErrorAction SilentlyContinue | Select-Object -First 15 |
    ForEach-Object { "$($_.Filename): $($_.Line.Substring(0, [Math]::Min(250, $_.Line.Length)))" }
}
function Scheme-Command($root) { (Get-ItemProperty -Path "$root\Software\Classes\neodesk\shell\open\command" -ErrorAction SilentlyContinue).'(default)' }
$userLogs = Join-Path $env:APPDATA 'NeoDesk Desktop\log'
$serviceLogs = 'C:\Windows\ServiceProfiles\LocalService\AppData\Roaming\NeoDesk Desktop\log'
$dir = Join-Path $env:ProgramFiles 'NeoDesk Desktop'
Info 'system' "$((Get-CimInstance Win32_OperatingSystem).Caption) $((Get-CimInstance Win32_OperatingSystem).OSArchitecture) session $((Get-Process -Id $PID).SessionId) user $env:USERNAME"

# 1. The exe before any install, as downloaded
$exe = Get-ChildItem $env:NEW_DESKTOP -Recurse -Filter "neodesk-*-$($env:ARCH).exe" | Select-Object -First 1
Info 'exe' $exe.Name
$copy = Join-Path $env:RUNNER_TEMP $exe.Name
Copy-Item $exe.FullName $copy
Start-Process $copy | Out-Null
Start-Sleep 30
Info 'exe: processes' ((Processes) -join ' | ')
Info 'exe: windows' ((Windows-Titles) -join '; ')
Check 'exe: a NeoDesk Desktop window opens' { ((Windows-Titles) -join ' ') -match 'NeoDesk Desktop' }
Shot 'exe-first-start'
Info 'exe: errors in the log' ((Log-Errors $userLogs) -join ' | ')
Get-Process neodesk -ErrorAction SilentlyContinue | Stop-Process -Force
Start-Sleep 3

# 2. The MSI, as an administrator installs it
$msi = Get-ChildItem $env:NEW_DESKTOP -Recurse -Filter "neodesk-*-$($env:ARCH).msi" | Select-Object -First 1
Info 'msi' $msi.Name
$p = Start-Process msiexec.exe -ArgumentList @('/i', "`"$($msi.FullName)`"", '/qn', '/norestart', '/l*v', "`"$(Join-Path $env:OUT 'msi.log')`"") -Wait -PassThru
Info 'msi exit' $p.ExitCode
Check 'msi: the service runs' { for ($i = 0; $i -lt 40; $i++) { if ((Get-Service 'NeoDesk Desktop' -ErrorAction SilentlyContinue).Status -eq 'Running') { return $true }; Start-Sleep 3 }; $false }
Start-Sleep 30
$procs = Processes
Info 'msi: processes' ($procs -join ' | ')
$session = (Get-Process -Id $PID).SessionId
Check "msi: a tray runs in this session ($session)" { ($procs | Where-Object { $_ -match "/s$session/" -and $_ -match '--tray' }) }
Check 'msi: the tray runs as the person, not SYSTEM' { ($procs | Where-Object { $_ -match '--tray' -and $_ -notmatch '/SYSTEM ' }) -and -not ($procs | Where-Object { $_ -match '--tray' -and $_ -match '/SYSTEM ' }) }
Check 'msi: no tray in session 0' { -not ($procs | Where-Object { $_ -match '/s0/' -and $_ -match '--tray' }) }
Start-Process (Join-Path $dir 'neodesk.exe') | Out-Null
Start-Sleep 25
Info 'msi: windows' ((Windows-Titles) -join '; ')
Check 'msi: the window opens' { ((Windows-Titles) -join ' ') -match 'NeoDesk Desktop' }
Shot 'msi-first-start'
powershell -NoProfile -File "$env:GITHUB_WORKSPACE\.github\test\ui.ps1" -Action dump -Title 'NeoDesk Desktop' > (Join-Path $env:OUT 'msi-window.txt') 2>&1
Info 'msi: errors in the log' ((Log-Errors $userLogs) -join ' | ')
Info 'msi: neodesk:// of this user (HKCU)' (Scheme-Command 'HKCU:')
Info 'msi: neodesk:// of the computer (HKLM)' (Scheme-Command 'HKLM:')
Info 'msi: errors in the service log' ((Log-Errors $serviceLogs) -join ' | ')
Copy-Item $serviceLogs (Join-Path $env:OUT 'service-log') -Recurse -Force -ErrorAction SilentlyContinue
Copy-Item $userLogs (Join-Path $env:OUT 'user-log') -Recurse -Force -ErrorAction SilentlyContinue

# 3. The uninstall
Get-Process neodesk -ErrorAction SilentlyContinue | Where-Object { $_.MainWindowTitle } | Stop-Process -Force
$product = foreach ($root in 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall', 'HKLM:\SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall') {
  Get-ChildItem $root -ErrorAction SilentlyContinue | Where-Object { $_.PSChildName -like '{*}' } | ForEach-Object { Get-ItemProperty $_.PSPath } | Where-Object { $_.DisplayName -eq 'NeoDesk Desktop' } | ForEach-Object { $_.PSChildName }
}
$product = $product | Select-Object -First 1
$p = Start-Process msiexec.exe -ArgumentList @('/x', $product, '/qn', '/norestart', '/l*v', "`"$(Join-Path $env:OUT 'msi-uninstall.log')`"") -Wait -PassThru
Info 'uninstall exit' $p.ExitCode
Start-Sleep 10
Check 'uninstall: the service is gone' { -not (Get-Service 'NeoDesk Desktop' -ErrorAction SilentlyContinue) }
Check 'uninstall: no NeoDesk process runs' { -not (Processes) } ((Processes) -join ' | ')
Check 'uninstall: the folder is gone' { -not (Test-Path (Join-Path $dir 'neodesk.exe')) } ((Get-ChildItem $dir -Recurse -ErrorAction SilentlyContinue | ForEach-Object { $_.FullName }) -join '; ')
Info 'uninstall: neodesk:// of this user (HKCU)' (Scheme-Command 'HKCU:')
Info 'uninstall: neodesk:// of the computer (HKLM)' (Scheme-Command 'HKLM:')
$left = @((Scheme-Command 'HKCU:'), (Scheme-Command 'HKLM:')) | Where-Object { $_ -and $_ -like '*Program Files\NeoDesk Desktop*' }
Check 'uninstall: no neodesk:// link starts the removed app' { -not $left } ($left -join '; ')
Check 'uninstall: no startup shortcut is left' { -not (Get-ChildItem "$env:ProgramData\Microsoft\Windows\Start Menu\Programs\Startup", "$env:APPDATA\Microsoft\Windows\Start Menu\Programs\Startup" -ErrorAction SilentlyContinue | Where-Object { $_.Name -like '*NeoDesk*' }) }
Check 'uninstall: no firewall rule is left' { -not (Get-NetFirewallRule -ErrorAction SilentlyContinue | Where-Object { $_.DisplayName -like '*NeoDesk*' }) } ((Get-NetFirewallRule -ErrorAction SilentlyContinue | Where-Object { $_.DisplayName -like '*NeoDesk*' } | ForEach-Object { $_.DisplayName }) -join '; ')
Shot 'after-uninstall'

Write-Host '== results'; Get-Content $results
if (Select-String -Path $results -Pattern '^FAIL' -Quiet) { exit 1 }
exit 0
