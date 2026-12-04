# Windows update test (test repo only). Installs the old released Desktop
# and Companion MSIs, joins them to a NeoDesk server on this runner, updates
# them with the new MSIs and checks names, service, folder, registry,
# shortcuts, firewall, ID, server and settings; runs the Companion's exe as
# a quick support file and a silent install, and both apps on one computer
# (each with an ID of its own). The old apps' names, folders
# and services come from the old MSIs: NeoDesk Client and NeoDesk Support
# Agent (1.5.0, 0.0.12) are renamed by the update, a release candidate of
# NeoDesk Desktop or a NeoDesk Companion keeps its name, folder and service.
# Env: OLD (old release files), NEW_DESKTOP (new MSI and exe), NEW_COMPANION
# (new Companion release files), SERVER_EXE, OUT.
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
function Windows-Of($exeDir) {
  Get-Process -ErrorAction SilentlyContinue | Where-Object { $_.Path -and $_.Path.StartsWith($exeDir, 'OrdinalIgnoreCase') } |
    ForEach-Object { "$($_.Id):$($_.ProcessName):$($_.MainWindowTitle)" }
}
function Msi-Property($path, $name) {
  $wi = New-Object -ComObject WindowsInstaller.Installer
  $db = $wi.GetType().InvokeMember('OpenDatabase', 'InvokeMethod', $null, $wi, @($path, 0))
  $view = $db.GetType().InvokeMember('OpenView', 'InvokeMethod', $null, $db, @("SELECT Value FROM Property WHERE Property='$name'"))
  $view.GetType().InvokeMember('Execute', 'InvokeMethod', $null, $view, $null) | Out-Null
  $rec = $view.GetType().InvokeMember('Fetch', 'InvokeMethod', $null, $view, $null)
  if ($rec) { $rec.GetType().InvokeMember('StringData', 'GetProperty', $null, $rec, 1) } else { '' }
}
function Uninstall-Entries {
  foreach ($root in 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall', 'HKLM:\SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall') {
    Get-ChildItem $root -ErrorAction SilentlyContinue | ForEach-Object { Get-ItemProperty $_.PSPath } |
      Where-Object { $_.DisplayName -like 'NeoDesk*' } | ForEach-Object { "$($_.PSChildName)=$($_.DisplayName) $($_.DisplayVersion)" }
  }
}
function Product-Code($name) {
  foreach ($root in 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall', 'HKLM:\SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall') {
    $hit = Get-ChildItem $root -ErrorAction SilentlyContinue | Where-Object { $_.PSChildName -like '{*}' } | ForEach-Object { Get-ItemProperty $_.PSPath } | Where-Object { $_.DisplayName -eq $name } | Select-Object -First 1
    if ($hit) { return $hit.PSChildName }
  }
  return $null
}
function Msi($what, $file, $log, [string[]]$props = @()) {
  $msiArgs = @('/i', "`"$file`"", '/qn', '/norestart', '/l*v', "`"$(Join-Path $env:OUT $log)`"") + $props
  $p = Start-Process msiexec.exe -ArgumentList $msiArgs -Wait -PassThru
  Info "$what msiexec exit" $p.ExitCode
  return $p.ExitCode
}
function Online { try { (Invoke-RestMethod http://127.0.0.1:21114/api/health/detail).peers_online } catch { 0 } }
# Joined: the server knows the ID and saw it online in the last two minutes.
function Joined($id) {
  for ($i = 0; $i -lt 30; $i++) {
    try {
      $token = (Invoke-RestMethod -Method Post -ContentType 'application/json' -Uri http://127.0.0.1:21114/api/auth/login -Body (@{ username = 'admin'; password = $adminPass } | ConvertTo-Json)).token
      $peer = Invoke-RestMethod -Headers @{ Authorization = "Bearer $token" } -Uri "http://127.0.0.1:21114/api/peers/$id"
      if (([datetime]::UtcNow - ([datetime]$peer.last_online).ToUniversalTime()).TotalSeconds -lt 120) { return $true }
    } catch { }
    Start-Sleep 3
  }
  return $false
}
function Wait-Online($min) { for ($i = 0; $i -lt 45; $i++) { if ((Online) -ge $min) { return $true }; Start-Sleep 2 }; return $false }
function App($dir) { Join-Path $dir 'neodesk.exe' }
function Run-Exe($file, $arguments, $seconds = 240) {
  $p = Start-Process $file -ArgumentList $arguments -PassThru
  if (-not $p.WaitForExit($seconds * 1000)) { Info "still running after $seconds s" "$file $arguments" }
}
function Server-Logs { Copy-Item (Join-Path $srv '*.log') $env:OUT -Force -ErrorAction SilentlyContinue }
function Processes {
  Get-CimInstance Win32_Process -Filter "Name='neodesk.exe'" -ErrorAction SilentlyContinue |
    ForEach-Object { "$($_.ProcessId)/s$($_.SessionId) $($_.CommandLine)" }
}
function Opt($dir, $key) { (& (App $dir) --option $key 2>$null | Select-Object -Last 1) }
function Set-Opt($dir, $key, $value) { & (App $dir) --option $key $value 2>$null | Out-Null }
function Get-Id($dir) { (& (App $dir) --get-id 2>$null | Select-Object -Last 1) }
# Removes the configs an app of this name left: the service's, the older
# services' and this account's (the Companion's exe run here before keeps
# its ID in it, and the MSI's install takes it over).
function Clear-Config($name) {
  foreach ($dir in "$env:ProgramData\$name", "$env:APPDATA\$name", "$env:WINDIR\ServiceProfiles\LocalService\AppData\Roaming\$name", "$env:WINDIR\System32\config\systemprofile\AppData\Roaming\$name") {
    Remove-Item -Recurse -Force $dir -ErrorAction SilentlyContinue
  }
}
$pf = $env:ProgramFiles
$startMenu = "$env:ProgramData\Microsoft\Windows\Start Menu\Programs"
$publicDesktop = "$env:PUBLIC\Desktop"

# The server of the release the consoles run today.
$env:METRICS_PUBLIC = 'Y'
# Servers since 4.0 start a fresh install in managed enrollment, where a
# new device waits for approval; these tests join without one.
$env:ENROLLMENT_MODE = 'open'
$srv = Join-Path $env:RUNNER_TEMP 'server'; New-Item -ItemType Directory -Force -Path $srv | Out-Null
$adminPass = "Rename-Test-$(Get-Random)"
function Start-Server($db) { # a database of its own, the same key
  Start-Process -WindowStyle Hidden -FilePath $env:SERVER_EXE -WorkingDirectory $srv -ArgumentList @('-init-admin-pass', $adminPass, '-db', "$db.sqlite3", '-key-file', 'id_ed25519') -RedirectStandardOutput (Join-Path $srv "$db-out.log") -RedirectStandardError (Join-Path $srv "$db-err.log")
  for ($i = 0; $i -lt 30; $i++) { try { Invoke-RestMethod http://127.0.0.1:21114/api/health | Out-Null; break } catch { Start-Sleep 1 } }
}
Start-Server 'desktop'
Check 'server answers /api/health' { Invoke-RestMethod http://127.0.0.1:21114/api/health }
$key = (Get-Content (Join-Path $srv 'id_ed25519.pub') -Raw).Trim()
Info 'server key' $key

# --- Desktop: old Desktop MSI (NeoDesk Client 1.5.0 or a NeoDesk Desktop) -> new NeoDesk Desktop MSI ---
$oldMsi = Get-ChildItem $env:OLD -Filter 'neodesk-*-windows-x86_64.msi' | Select-Object -First 1
$newMsi = Get-ChildItem $env:NEW_DESKTOP -Filter 'neodesk-*-x86_64.msi' | Select-Object -First 1
Info 'old Desktop MSI' $oldMsi.Name; Info 'new Desktop MSI' $newMsi.Name
# The old app's name is its folder, service and Start menu folder.
$oldName = Msi-Property $oldMsi.FullName 'ProductName'
$renamed = $oldName -ne 'NeoDesk Desktop'
Info 'old Desktop name' "$oldName (renamed by the update: $renamed)"
$oldCode = Msi-Property $oldMsi.FullName 'UpgradeCode'; $newCode = Msi-Property $newMsi.FullName 'UpgradeCode'
Info 'UpgradeCode old/new' "$oldCode / $newCode"
Check "Desktop MSI keeps the upgrade code of $oldName" { $oldCode -and $oldCode -eq $newCode }
Check 'new Desktop MSI product name is NeoDesk Desktop' { (Msi-Property $newMsi.FullName 'ProductName') -eq 'NeoDesk Desktop' }
# Without a desktop shortcut, to see that the update keeps that choice.
Msi 'old Desktop' $oldMsi.FullName 'old-desktop.log' @('DESKTOPSHORTCUTS=0') | Out-Null
$oldDir = Join-Path $pf $oldName
Check "old Desktop installed in Program Files\$oldName" { Test-Path (App $oldDir) }
Check "old service $oldName runs" { (Get-Service $oldName -ErrorAction Stop).Status -eq 'Running' }
Set-Opt $oldDir 'custom-rendezvous-server' '127.0.0.1'
Set-Opt $oldDir 'key' $key
Set-Opt $oldDir 'api-server' 'http://127.0.0.1:21114'
Set-Opt $oldDir 'rename-test-marker' 'kept'
Start-Sleep 5
$oldId = Get-Id $oldDir
Info 'old Desktop ID' $oldId
Info 'old Desktop server option' (Opt $oldDir 'custom-rendezvous-server')
Info 'old Desktop processes' ((Processes) -join ' | ')
Check 'old Desktop joins the server' { Joined $oldId }
Info 'connections to 21116' ((Get-NetTCPConnection -RemotePort 21116 -ErrorAction SilentlyContinue | ForEach-Object { "$($_.OwningProcess):$($_.State)" }) -join ', ')
Server-Logs
Info 'uninstall entries before' ((Uninstall-Entries) -join '; ')
Shot 'old-desktop'

Msi 'new Desktop' $newMsi.FullName 'new-desktop.log' | Out-Null
Start-Sleep 10
$newDir = Join-Path $pf 'NeoDesk Desktop'
Check 'NeoDesk Desktop installed in Program Files\NeoDesk Desktop' { Test-Path (App $newDir) }
$vi = (Get-Item (App $newDir) -ErrorAction SilentlyContinue).VersionInfo
Info 'Desktop neodesk.exe file properties' "$($vi.ProductName) / $($vi.FileDescription) / $($vi.ProductVersion)"
Check 'the Desktop exe says NeoDesk Desktop in its properties' { $vi.ProductName -eq 'NeoDesk Desktop' }
if ($renamed) {
  Check "the old folder Program Files\$oldName is gone" { -not (Test-Path (App $oldDir)) } ((Get-ChildItem $oldDir -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Name) -join ',')
}
Check 'service NeoDesk Desktop runs' { (Get-Service 'NeoDesk Desktop' -ErrorAction Stop).Status -eq 'Running' }
Info 'services named NeoDesk after the update' ((Get-CimInstance Win32_Service -ErrorAction SilentlyContinue | Where-Object { $_.Name -like 'NeoDesk*' -or $_.DisplayName -like 'NeoDesk*' } | ForEach-Object { "$($_.Name) [$($_.DisplayName)] $($_.State) $($_.PathName)" }) -join ' | ')
if ($renamed) {
  Check "the old service $oldName is gone" { -not (Get-CimInstance Win32_Service -Filter "Name='$oldName'" -ErrorAction SilentlyContinue) }
}
$svc = Get-CimInstance Win32_Service -Filter "Name='NeoDesk Desktop'" -ErrorAction SilentlyContinue
Info 'service NeoDesk Desktop' "$($svc.PathName) $($svc.StartMode)"
$entries = @(Uninstall-Entries)
Info 'uninstall entries after' ($entries -join '; ')
Check 'exactly one NeoDesk entry in Apps, named NeoDesk Desktop' { $entries.Count -eq 1 -and $entries[0] -match '=NeoDesk Desktop ' }
Check 'Start menu folder NeoDesk Desktop' { Test-Path (Join-Path $startMenu 'NeoDesk Desktop') }
if ($renamed) {
  Check "the Start menu folder $oldName is gone" { -not (Test-Path (Join-Path $startMenu $oldName)) }
}
Info 'Start menu entries' ((Get-ChildItem -Recurse (Join-Path $startMenu 'NeoDesk Desktop') -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Name) -join ', ')
Check 'no desktop shortcut, as chosen at the old install' { -not (Get-ChildItem $publicDesktop -Filter 'NeoDesk*' -ErrorAction SilentlyContinue) } ((Get-ChildItem $publicDesktop -Filter 'NeoDesk*' -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Name) -join ',')
$proto = (Get-ItemProperty 'Registry::HKEY_CLASSES_ROOT\neodesk\shell\open\command' -ErrorAction SilentlyContinue).'(default)'
Info 'neodesk:// handler' $proto
Check 'neodesk:// starts the new app' { $proto -like "*\NeoDesk Desktop\neodesk.exe*" }
if ($renamed) {
  Check "the old HKCR\.$($oldName.ToLower()) key is gone" { -not (Test-Path "Registry::HKEY_CLASSES_ROOT\.$($oldName.ToLower())") }
}
Check 'HKCR\.neodesk desktop has the install folder' { (Get-ItemProperty 'Registry::HKEY_CLASSES_ROOT\.neodesk desktop').INSTALLFOLDER -like '*NeoDesk Desktop*' }
$rules = @(Get-NetFirewallRule -ErrorAction SilentlyContinue | Where-Object { $_.DisplayName -like '*neodesk*' })
Info 'firewall rules' (($rules | ForEach-Object { "$($_.DisplayName)/$($_.Direction)" }) -join ', ')
$ruleApps = @($rules | Get-NetFirewallApplicationFilter | ForEach-Object { $_.Program })
Info 'firewall rule programs' (($ruleApps | Sort-Object -Unique) -join ', ')
Check 'firewall rules point at the new folder' { $rules.Count -ge 1 -and ($ruleApps | Where-Object { $_ -like '*\NeoDesk Desktop\*' }) }
if ($renamed) {
  Check "no firewall rule points at the old folder $oldName" { -not ($ruleApps | Where-Object { $_ -like "*\$oldName\*" }) }
}
Info 'scheduled tasks' ((Get-ScheduledTask -ErrorAction SilentlyContinue | Where-Object { $_.TaskName -like '*neodesk*' -or $_.TaskPath -like '*NeoDesk*' } | ForEach-Object { $_.TaskName }) -join ', ')
Info 'Run keys' ((Get-ItemProperty 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Run', 'HKCU:\SOFTWARE\Microsoft\Windows\CurrentVersion\Run' -ErrorAction SilentlyContinue | ForEach-Object { $_.PSObject.Properties | Where-Object { $_.Name -like '*NeoDesk*' } | ForEach-Object { "$($_.Name)=$($_.Value)" } }) -join '; ')
$newId = Get-Id $newDir
Info 'new Desktop ID' $newId
Check 'same ID after the update' { $newId -and $newId -eq $oldId }
Check 'same server after the update' { (Opt $newDir 'custom-rendezvous-server') -eq '127.0.0.1' }
Check 'same server key after the update' { (Opt $newDir 'key') -eq $key }
Check 'a setting of the old app is kept (rename-test-marker)' { (Opt $newDir 'rename-test-marker') -eq 'kept' }
Info 'NeoDesk Desktop processes' ((Processes) -join ' | ')
Check 'NeoDesk Desktop joins the server' { Joined $newId }
if ($renamed) { Check 'no process runs from the old folder' { -not (Windows-Of $oldDir) } }
Start-Process (App $newDir); Start-Sleep 15
$w = Windows-Of $newDir
Info 'NeoDesk Desktop processes' ($w -join '; ')
Check 'the window says NeoDesk Desktop' { ($w -join ' ') -match 'NeoDesk Desktop' }
Shot 'new-desktop'
Get-Process neodesk -ErrorAction SilentlyContinue | Where-Object { $_.MainWindowTitle } | Stop-Process -Force
$product = Product-Code 'NeoDesk Desktop'
Info 'Desktop product code' $product
Start-Process msiexec.exe -ArgumentList @('/x', $product, '/qn', '/norestart') -Wait
Check 'Desktop uninstalls' { -not (Get-Service 'NeoDesk Desktop' -ErrorAction SilentlyContinue) }

# --- Companion from the download: quick support file name ---
$cExe = Get-ChildItem $env:NEW_COMPANION -Filter 'NeoDesk-Companion-*-x64.exe' | Select-Object -First 1
$qs = Join-Path $env:RUNNER_TEMP 'NeoDesk-QuickSupport-127.0.0.1_21114_http-ABCDEFGH.exe'
Copy-Item $cExe.FullName $qs
$p = Start-Process $qs -PassThru; Start-Sleep 25
$qsw = Get-Process -ErrorAction SilentlyContinue | Where-Object { $_.MainWindowTitle -and $_.ProcessName -like 'neodesk*' -or $_.ProcessName -like 'NeoDesk-QuickSupport*' } | ForEach-Object { "$($_.ProcessName):$($_.MainWindowTitle)" }
Info 'quick support windows' ($qsw -join '; ')
Check 'the Companion started as a quick support file says NeoDesk Companion' { ($qsw -join ' ') -match 'NeoDesk Companion' }
Shot 'companion-quick-support'
Get-Process -ErrorAction SilentlyContinue | Where-Object { $_.Path -like "$env:RUNNER_TEMP*" -or $_.ProcessName -like 'NeoDesk-QuickSupport*' } | Stop-Process -Force -ErrorAction SilentlyContinue
# The same with the Companion's name in the file, which the app takes too.
Get-Process -ErrorAction SilentlyContinue | Where-Object { $_.ProcessName -like 'neodesk*' -and $_.Path -and -not $_.Path.StartsWith($env:ProgramFiles) -and $_.Path -notlike '*neodesk-server*' } | Stop-Process -Force -ErrorAction SilentlyContinue
Start-Sleep 3
$qs2 = Join-Path $env:RUNNER_TEMP 'NeoDesk-Companion-127.0.0.1_21114_http-ABCDEFGH.exe'
Copy-Item $cExe.FullName $qs2
$p = Start-Process $qs2 -PassThru; Start-Sleep 25
$qsw2 = Get-Process -ErrorAction SilentlyContinue | Where-Object { $_.MainWindowTitle -and ($_.ProcessName -like 'neodesk*' -or $_.ProcessName -like 'NeoDesk-Companion*') } | ForEach-Object { "$($_.ProcessName):$($_.MainWindowTitle)" }
Info 'quick support windows (NeoDesk-Companion-<host>-<code>.exe)' ($qsw2 -join '; ')
Check 'NeoDesk-Companion-<host>-<code>.exe starts quick support' { ($qsw2 -join ' ') -match 'NeoDesk Companion' }
Shot 'companion-quick-support-companion-name'
Get-Process -ErrorAction SilentlyContinue | Where-Object { $_.ProcessName -like 'NeoDesk-Companion*' } | Stop-Process -Force -ErrorAction SilentlyContinue
$cName = Join-Path $env:RUNNER_TEMP $cExe.Name
Copy-Item $cExe.FullName $cName
$p = Start-Process $cName -PassThru; Start-Sleep 25
$plain = Get-Process -ErrorAction SilentlyContinue | Where-Object { $_.MainWindowTitle -and ($_.ProcessName -like 'neodesk*' -or $_.ProcessName -like 'NeoDesk-Companion*') } | ForEach-Object { "$($_.ProcessName):$($_.MainWindowTitle)" }
Info 'Companion exe under its release name, no link' ($plain -join '; ')
Shot 'companion-uninstalled'
Get-Process -ErrorAction SilentlyContinue | Where-Object { $_.ProcessName -like 'NeoDesk-Companion*' -or $_.Path -like "$env:RUNNER_TEMP*" } | Stop-Process -Force -ErrorAction SilentlyContinue

# Desktop and the Companion derive the same ID from the machine, each with
# a key pair of its own. A 4.0 server keeps the key it took first for an ID
# and rejects the other's (PK mismatch), so the Companion gets a server of
# its own while Desktop is stopped, as on two computers.
Stop-Service 'NeoDesk Desktop' -Force -ErrorAction SilentlyContinue
Get-Process -ErrorAction SilentlyContinue | Where-Object { $_.Path -and $_.Path.StartsWith("$newDir\") } | Stop-Process -Force -ErrorAction SilentlyContinue
Get-Process -Name ([IO.Path]::GetFileNameWithoutExtension($env:SERVER_EXE)) -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
Start-Sleep 3
Start-Server 'companion'
Check 'the Companion server answers /api/health' { Invoke-RestMethod http://127.0.0.1:21114/api/health }

# --- Companion: old Companion MSI (Support Agent 0.0.12 or a NeoDesk Companion), silent install -> new NeoDesk Companion MSI ---
$oldC = Get-ChildItem $env:OLD -Filter 'NeoDesk-*-x64.msi' | Select-Object -First 1
$newC = Get-ChildItem $env:NEW_COMPANION -Filter 'NeoDesk-Companion-*-x64.msi' | Select-Object -First 1
Info 'old/new Companion MSI' "$($oldC.Name) / $($newC.Name)"
$oc = Msi-Property $oldC.FullName 'UpgradeCode'; $nc = Msi-Property $newC.FullName 'UpgradeCode'
Info 'Companion UpgradeCode old/new' "$oc / $nc"
$oldCName = Msi-Property $oldC.FullName 'ProductName'
$renamedC = $oldCName -ne 'NeoDesk Companion'
Info 'old Companion name' "$oldCName (renamed by the update: $renamedC)"
Check "Companion MSI keeps the upgrade code of $oldCName" { $oc -and $oc -eq $nc }
Check 'new Companion MSI product name is NeoDesk Companion' { (Msi-Property $newC.FullName 'ProductName') -eq 'NeoDesk Companion' }
$silent = @('SERVER=127.0.0.1:21116', "KEY=$key", 'API=http://127.0.0.1:21114')
# A Companion installed today without Desktop: the ID it derives from the
# computer, Desktop's, which the update must keep (neodeskapp/neodesk#616)
Clear-Config 'NeoDesk Companion'
Msi 'old Companion (silent install)' $oldC.FullName 'old-companion.log' $silent | Out-Null
Start-Sleep 10
$oldCDir = Join-Path $pf $oldCName
Check "old Companion installed in Program Files\$oldCName" { Test-Path (App $oldCDir) }
Check "old service $oldCName runs" { (Get-Service $oldCName -ErrorAction Stop).Status -eq 'Running' }
Info 'old install-time file' ((Get-Content (Join-Path $oldCDir 'neodesk-install.txt') -ErrorAction SilentlyContinue) -join ' | ')
Set-Opt $oldCDir 'rename-test-marker' 'kept'
Start-Sleep 5
$oldCId = Get-Id $oldCDir
Info 'old Companion ID' $oldCId
Check 'old Companion has the ID derived from the computer, as Desktop' { $oldCId -and $oldCId -eq $oldId }
Check 'old Companion joins the server' { Joined $oldCId }
Shot 'old-companion'

# The update the way the app's updater runs it: no properties.
Msi 'new Companion (update)' $newC.FullName 'new-companion.log' | Out-Null
Start-Sleep 15
$newCDir = Join-Path $pf 'NeoDesk Companion'
Check 'NeoDesk Companion installed in Program Files\NeoDesk Companion' { Test-Path (App $newCDir) }
$vi = (Get-Item (App $newCDir) -ErrorAction SilentlyContinue).VersionInfo
Info 'Companion neodesk.exe file properties' "$($vi.ProductName) / $($vi.FileDescription) / $($vi.ProductVersion)"
Check 'the Companion exe says NeoDesk Companion in its properties' { $vi.ProductName -eq 'NeoDesk Companion' }
if ($renamedC) {
  Check "the old folder Program Files\$oldCName is gone" { -not (Test-Path $oldCDir) } ((Get-ChildItem $oldCDir -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Name) -join ',')
}
$file = Get-Content (Join-Path $newCDir 'neodesk-install.txt') -ErrorAction SilentlyContinue
Info 'install-time file after the update' ($file -join ' | ')
Check 'the install-time file moved to the new folder' { ($file -join "`n") -match 'server=127.0.0.1:21116' }
Check 'service NeoDesk Companion runs' { (Get-Service 'NeoDesk Companion' -ErrorAction Stop).Status -eq 'Running' }
Info 'services named NeoDesk after the Companion update' ((Get-CimInstance Win32_Service -ErrorAction SilentlyContinue | Where-Object { $_.Name -like 'NeoDesk*' -or $_.DisplayName -like 'NeoDesk*' } | ForEach-Object { "$($_.Name) [$($_.DisplayName)] $($_.State) $($_.PathName)" }) -join ' | ')
if ($renamedC) {
  Check "the old service $oldCName is gone" { -not (Get-CimInstance Win32_Service -Filter "Name='$oldCName'" -ErrorAction SilentlyContinue) }
}
$entries = @(Uninstall-Entries)
Info 'uninstall entries after the Companion update' ($entries -join '; ')
Check 'exactly one NeoDesk entry in Apps, named NeoDesk Companion' { $entries.Count -eq 1 -and $entries[0] -match '=NeoDesk Companion ' }
Check 'Start menu folder NeoDesk Companion' { Test-Path (Join-Path $startMenu 'NeoDesk Companion') }
if ($renamedC) {
  Check "the Start menu folder $oldCName is gone" { -not (Test-Path (Join-Path $startMenu $oldCName)) }
}
$newCId = Get-Id $newCDir
Info 'new Companion ID' $newCId
Check 'Companion keeps its ID' { $newCId -and $newCId -eq $oldCId }
Check 'Companion keeps its server' { (Opt $newCDir 'custom-rendezvous-server') -like '127.0.0.1*' }
Check 'Companion keeps a setting (rename-test-marker)' { (Opt $newCDir 'rename-test-marker') -eq 'kept' }
Check 'NeoDesk Companion joins the server' { Joined $newCId }
if ($renamedC) { Check 'no process runs from the old Companion folder' { -not (Windows-Of $oldCDir) } }
Start-Process (App $newCDir); Start-Sleep 15
$w = Windows-Of $newCDir
Info 'NeoDesk Companion processes' ($w -join '; ')
Check 'the window says NeoDesk Companion' { ($w -join ' ') -match 'NeoDesk Companion' }
Shot 'new-companion'
Get-Process neodesk -ErrorAction SilentlyContinue | Where-Object { $_.MainWindowTitle } | Stop-Process -Force

# A fresh silent install of the new MSI, as the console's Silent install
# tab hands it out.
$product = Product-Code 'NeoDesk Companion'
Start-Process msiexec.exe -ArgumentList @('/x', $product, '/qn', '/norestart') -Wait
Check 'Companion uninstalls and removes its install-time file' { -not (Test-Path (Join-Path $newCDir 'neodesk-install.txt')) }
Msi 'new Companion (silent install)' $newC.FullName 'silent-companion.log' ($silent + @('GROUP="Rename test"')) | Out-Null
Start-Sleep 15
$file = Get-Content (Join-Path $newCDir 'neodesk-install.txt') -ErrorAction SilentlyContinue
Info 'install-time file of the silent install' ($file -join ' | ')
Check 'the silent install writes companion=Y and the properties' { ($file -join "`n") -match 'companion=Y' -and ($file -join "`n") -match 'server=127.0.0.1:21116' }
Check 'service NeoDesk Companion runs after the silent install' { (Get-Service 'NeoDesk Companion' -ErrorAction Stop).Status -eq 'Running' }
Check 'the silent install joins the server' { Joined (Get-Id $newCDir) }
$product = Product-Code 'NeoDesk Companion'
if ($product) { Start-Process msiexec.exe -ArgumentList @('/x', $product, '/qn', '/norestart') -Wait }

# --- Desktop and the Companion on one computer (neodeskapp/neodesk#616) ---
# The old apps derive the same ID from the machine, each with a key of its
# own. The old Companion joins first, then the old Desktop, whose key the
# server refuses. After the updates the Companion has an ID of its own and
# its device moved there on the server, Desktop keeps the ID it had, both
# join and the server refuses no key any more.
Get-Process -Name ([IO.Path]::GetFileNameWithoutExtension($env:SERVER_EXE)) -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
Start-Sleep 3
Start-Server 'both'
Check 'both apps: the server answers /api/health' { Invoke-RestMethod http://127.0.0.1:21114/api/health }
$bothLog = Join-Path $srv 'both-err.log'
# The server's refusals of a key it doesn't hold for the ID: at registration
# or on the sealed heartbeat.
function Mismatches($id) { @(Select-String -Path $bothLog -Pattern "PK mismatch for $id|envelope rejected for ${id}: telemetry signature verification failed" -ErrorAction SilentlyContinue).Count }
function Peer($id) {
  $token = (Invoke-RestMethod -Method Post -ContentType 'application/json' -Uri http://127.0.0.1:21114/api/auth/login -Body (@{ username = 'admin'; password = $adminPass } | ConvertTo-Json)).token
  Invoke-RestMethod -Headers @{ Authorization = "Bearer $token" } -Uri "http://127.0.0.1:21114/api/peers/$id"
}
Clear-Config 'NeoDesk Companion'
Msi 'both apps: old Companion' $oldC.FullName 'both-old-companion.log' $silent | Out-Null
Start-Sleep 10
$bothOldC = Get-Id $oldCDir
Info 'both apps: old Companion ID' $bothOldC
Check 'both apps: the old Companion joins the server' { Joined $bothOldC }
$bothCreated = (Peer $bothOldC).created_at
Info 'both apps: the old Companion device created' $bothCreated
Msi 'both apps: old Desktop' $oldMsi.FullName 'both-old-desktop.log' @('DESKTOPSHORTCUTS=0') | Out-Null
Set-Opt $oldDir 'custom-rendezvous-server' '127.0.0.1'
Set-Opt $oldDir 'key' $key
Set-Opt $oldDir 'api-server' 'http://127.0.0.1:21114'
Start-Sleep 30
$bothOldD = Get-Id $oldDir
Info 'both apps: old Desktop ID' $bothOldD
Check 'both apps: the old apps have the same ID (#616)' { $bothOldD -and $bothOldD -eq $bothOldC }
Check 'both apps: the server refuses one of the old keys (#616)' { (Mismatches $bothOldD) -gt 0 } "$(Mismatches $bothOldD) refusals"
Info 'both apps: services before the updates' ((Get-CimInstance Win32_Service -ErrorAction SilentlyContinue | Where-Object { $_.Name -like 'NeoDesk*' } | ForEach-Object { "$($_.Name) $($_.State)" }) -join ' | ')

Msi 'both apps: new Companion (update)' $newC.FullName 'both-new-companion.log' | Out-Null
Start-Sleep 20
Check 'both apps: Desktop keeps running while the Companion updates' { (Get-Service $oldName -ErrorAction Stop).Status -eq 'Running' }
Msi 'both apps: new Desktop (update)' $newMsi.FullName 'both-new-desktop.log' | Out-Null
Start-Sleep 20
Check 'both apps: the Companion keeps running while Desktop updates' { (Get-Service 'NeoDesk Companion' -ErrorAction Stop).Status -eq 'Running' }
$bothC = Get-Id $newCDir
$bothD = Get-Id $newDir
Info 'both apps: IDs after the updates (Desktop / Companion)' "$bothD / $bothC"
Check 'both apps: Desktop keeps its ID' { $bothD -and $bothD -eq $bothOldD }
Check 'both apps: the Companion has an ID of its own' { $bothC -and $bothC -ne $bothD }
$mark = (Get-Content $bothLog -ErrorAction SilentlyContinue).Count
Check 'both apps: the Companion joins the server' { Joined $bothC }
Check 'both apps: Desktop joins the server' { Joined $bothD }
Check "both apps: the Companion's device moved to its new ID" { (Peer $bothC).created_at -eq $bothCreated } "created $((Peer $bothC).created_at), was $bothCreated"
Start-Sleep 30
$after = @(Get-Content $bothLog -ErrorAction SilentlyContinue | Select-Object -Skip $mark | Where-Object { $_ -match 'PK mismatch|signature verification failed' })
Info 'both apps: key refusals after the updates' ($after -join ' | ')
Check 'both apps: the server refuses neither key after the updates' { $after.Count -eq 0 }
Info 'both apps: pipes' ((Get-ChildItem \\.\pipe\ -ErrorAction SilentlyContinue | Where-Object { $_.Name -like '*neodesk*' } | ForEach-Object { $_.Name }) -join ', ')
Info 'both apps: processes' ((Processes) -join ' | ')
Shot 'both-apps'
# neodesk:// next to each other (neodeskapp/neodesk#812): Desktop opens the
# links and hands the Companion's on; removing one leaves them to the other
function Link-Command { (Get-ItemProperty -Path 'Registry::HKEY_LOCAL_MACHINE\SOFTWARE\Classes\neodesk\shell\open\command' -ErrorAction SilentlyContinue).'(default)' }
function With-Link($code) { @(Get-CimInstance Win32_Process -Filter "Name='neodesk.exe'" -ErrorAction SilentlyContinue | Where-Object { $_.CommandLine -like "*$code*" }) }
$deskExe = Join-Path $newDir 'neodesk.exe'
$compExe = Join-Path $newCDir 'neodesk.exe'
Info 'both apps: neodesk:// opens' (Link-Command)
Check 'both apps: neodesk:// starts NeoDesk Desktop (#812)' { (Link-Command) -eq "`"$deskExe`" `"%1`"" } (Link-Command)
Check 'both apps: the Companion recorded its exe (#812)' { (Get-ItemProperty 'HKLM:\SOFTWARE\NeoDesk\Companion' -ErrorAction Stop).Exe -eq $compExe }
Start-Process -FilePath $deskExe -ArgumentList 'neodesk://support/127.0.0.1:21114/ABCDEF23?http=1'
Start-Sleep 8
$handed = With-Link 'ABCDEF23'
Info 'both apps: processes with the support invite' (($handed | ForEach-Object { "$($_.ExecutablePath) $($_.CommandLine)" }) -join ' | ')
Check 'both apps: Desktop hands a support invite to the Companion (#812)' { @($handed | Where-Object { $_.ExecutablePath -eq $compExe }).Count -gt 0 }
$handed | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
Start-Process -FilePath $deskExe -ArgumentList 'neodesk://support/127.0.0.1:21114/ABCDEF24" --uninstall'
Start-Sleep 8
$refused = With-Link 'ABCDEF24'
Info 'both apps: processes with the doctored link' (($refused | ForEach-Object { "$($_.ExecutablePath) $($_.CommandLine)" }) -join ' | ')
Check 'both apps: a link with a quote is not handed to the Companion (#812)' { @($refused | Where-Object { $_.ExecutablePath -eq $compExe }).Count -eq 0 }
Check 'both apps: the Companion is still installed after the doctored link' { (Get-Service 'NeoDesk Companion' -ErrorAction Stop).Status -eq 'Running' }
$refused | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
# Removing one leaves the other running
$product = Product-Code 'NeoDesk Companion'
if ($product) { Start-Process msiexec.exe -ArgumentList @('/x', $product, '/qn', '/norestart') -Wait }
Start-Sleep 5
Check 'both apps: Desktop runs on after the Companion is removed' { (Get-Service 'NeoDesk Desktop' -ErrorAction Stop).Status -eq 'Running' -and (Joined $bothD) }
Check 'both apps: neodesk:// still starts Desktop after the Companion is removed (#812)' { (Link-Command) -eq "`"$deskExe`" `"%1`"" } (Link-Command)
Check "both apps: the Companion's record goes with it (#812)" { -not (Test-Path 'HKLM:\SOFTWARE\NeoDesk\Companion') }
$product = Product-Code 'NeoDesk Desktop'
if ($product) { Start-Process msiexec.exe -ArgumentList @('/x', $product, '/qn', '/norestart') -Wait }
Check 'both apps: neodesk:// goes with the last app (#812)' { -not (Link-Command) } (Link-Command)
Server-Logs

# --- Desktop installed with its exe: the old Desktop -> NeoDesk Desktop ---
$oldExe = Get-ChildItem $env:OLD -Filter 'neodesk-*-windows-x86_64.exe' | Select-Object -First 1
$newExe = Get-ChildItem $env:NEW_DESKTOP -Filter 'neodesk-*-x86_64.exe' | Select-Object -First 1
Info 'old/new Desktop exe' "$($oldExe.Name) / $($newExe.Name)"
Run-Exe $oldExe.FullName '--silent-install'; Start-Sleep 20
Check "exe install: old service $oldName runs" { (Get-Service $oldName -ErrorAction Stop).Status -eq 'Running' }
Set-Opt $oldDir 'custom-rendezvous-server' '127.0.0.1'
Set-Opt $oldDir 'key' $key
Set-Opt $oldDir 'rename-test-marker' 'exe-kept'
$oldExeId = Get-Id $oldDir
Info 'exe install: uninstall entries before' ((Uninstall-Entries) -join '; ')
Run-Exe $newExe.FullName '--silent-install'; Start-Sleep 25
Check 'exe update: service NeoDesk Desktop runs' { (Get-Service 'NeoDesk Desktop' -ErrorAction Stop).Status -eq 'Running' }
if ($renamed) {
  Check "exe update: the old service $oldName is gone" { -not (Get-CimInstance Win32_Service -Filter "Name='$oldName'" -ErrorAction SilentlyContinue) }
  Check 'exe update: the old folder is gone' { -not (Test-Path (App $oldDir)) }
}
$entries = @(Uninstall-Entries)
Info 'exe update: uninstall entries after' ($entries -join '; ')
Check 'exe update: one NeoDesk entry, named NeoDesk Desktop' { $entries.Count -eq 1 -and $entries[0] -match '=NeoDesk Desktop' }
Check 'exe update: Start menu has NeoDesk Desktop' { Test-Path (Join-Path $startMenu 'NeoDesk Desktop') }
if ($renamed) {
  Check "exe update: the Start menu folder $oldName is gone" { -not (Test-Path (Join-Path $startMenu $oldName)) }
}
Check 'exe update: same ID' { (Get-Id $newDir) -eq $oldExeId }
Check 'exe update: same server' { (Opt $newDir 'custom-rendezvous-server') -eq '127.0.0.1' }
Check 'exe update: setting kept' { (Opt $newDir 'rename-test-marker') -eq 'exe-kept' }
if ($renamed) { Check 'exe update: no process from the old folder' { -not (Windows-Of $oldDir) } }
Shot 'exe-update-desktop'

Copy-Item (Join-Path $srv '*.log') $env:OUT -ErrorAction SilentlyContinue

Server-Logs
Write-Host "== results"; Get-Content $results
if (Select-String -Path $results -Pattern '^FAIL' -Quiet) { exit 1 }
exit 0
