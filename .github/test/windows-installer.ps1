# The Windows installers of NeoDesk Desktop (test repo only): the MSI's
# silent install with the server's values, its repair, an install over the
# running app, and what removal leaves behind, for the MSI and for the exe.
# Env: NEW_DESKTOP (the build's MSI and exe), SERVER_EXE, OUT.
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
$dir = Join-Path $env:ProgramFiles 'NeoDesk Desktop'
$app = Join-Path $dir 'neodesk.exe'
$service = 'NeoDesk Desktop'
$startMenu = "$env:ProgramData\Microsoft\Windows\Start Menu\Programs\NeoDesk Desktop"
function Opt($key) { (& $app --option $key 2>$null | Select-Object -Last 1) }
function Set-Opt($key, $value) { & $app --option $key $value 2>$null | Out-Null }
function Get-Id { (& $app --get-id 2>$null | Select-Object -Last 1) }
# The one value every install keeps its version in (neodeskapp/neodesk#1018)
$versionKey = "HKLM:\SOFTWARE\NeoDesk\$service"
function Installed-Version { (Get-ItemProperty -Path $versionKey -Name Version -ErrorAction SilentlyContinue).Version }
function App-Version { (& $app --version 2>$null | Select-Object -Last 1) }
# The service logs a line only when it writes the value itself: when the
# installer's script wrote it before the service started, there is none
function Service-Version-Lines {
  @(Get-ChildItem (Join-Path $env:ProgramData 'NeoDesk Desktop') -Recurse -Filter '*.log' -ErrorAction SilentlyContinue |
    Where-Object { $_.FullName -like '*\service\*' } |
    Select-String -SimpleMatch 'The installed version' -ErrorAction SilentlyContinue | ForEach-Object { $_.Line })
}
function Uninstall-Entries {
  foreach ($root in 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall', 'HKLM:\SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall') {
    Get-ChildItem $root -ErrorAction SilentlyContinue | ForEach-Object { Get-ItemProperty $_.PSPath } |
      Where-Object { $_.DisplayName -like 'NeoDesk*' } | ForEach-Object { "$($_.PSChildName)=$($_.DisplayName) $($_.DisplayVersion)" }
  }
}
function Product-Code {
  foreach ($root in 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall', 'HKLM:\SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall') {
    $hit = Get-ChildItem $root -ErrorAction SilentlyContinue | Where-Object { $_.PSChildName -like '{*}' } | ForEach-Object { Get-ItemProperty $_.PSPath } | Where-Object { $_.DisplayName -eq 'NeoDesk Desktop' } | Select-Object -First 1
    if ($hit) { return $hit.PSChildName }
  }
  return $null
}
function Msi($what, [string[]]$msiArgs, $log) {
  $all = $msiArgs + @('/qn', '/norestart', '/l*v', "`"$(Join-Path $env:OUT $log)`"")
  $p = Start-Process msiexec.exe -ArgumentList $all -Wait -PassThru
  Info "$what msiexec exit" $p.ExitCode
  return $p.ExitCode
}
function Processes {
  Get-CimInstance Win32_Process -Filter "Name='neodesk.exe'" -ErrorAction SilentlyContinue |
    ForEach-Object { "$($_.ProcessId)/s$($_.SessionId) $($_.CommandLine)" }
}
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
# What removal leaves behind: files, service, registry, shortcuts, firewall
# rules, the URL scheme and running processes.
function Leftovers($kind) {
  $left = @()
  if (Test-Path $dir) { $left += "folder: $((Get-ChildItem -Recurse $dir -ErrorAction SilentlyContinue | Select-Object -ExpandProperty FullName) -join ',')" }
  if (Get-CimInstance Win32_Service -Filter "Name='$service'" -ErrorAction SilentlyContinue) { $left += 'service' }
  if (Test-Path $startMenu) { $left += 'Start menu folder' }
  if (Get-ChildItem "$env:PUBLIC\Desktop" -Filter 'NeoDesk*' -ErrorAction SilentlyContinue) { $left += 'desktop shortcut' }
  if (@(Uninstall-Entries).Count -gt 0) { $left += "Apps entry: $((Uninstall-Entries) -join ';')" }
  if (Test-Path $versionKey) { $left += "$versionKey ($(Installed-Version))" }
  if (Test-Path 'HKLM:\SOFTWARE\Classes\neodesk') { $left += 'HKLM\SOFTWARE\Classes\neodesk' }
  # The window registers neodesk:// for the person as well; it overrides the
  # machine's entry of any later install.
  $userLink = (Get-ItemProperty 'HKCU:\Software\Classes\neodesk\shell\open\command' -ErrorAction SilentlyContinue).'(default)'
  if ($userLink) { $left += "HKCU\Software\Classes\neodesk ($userLink)" }
  if (Test-Path 'Registry::HKEY_CLASSES_ROOT\.neodesk desktop') { $left += 'HKCR\.neodesk desktop' }
  $rules = @(Get-NetFirewallRule -ErrorAction SilentlyContinue | Where-Object { $_.DisplayName -like '*NeoDesk*' })
  if ($rules.Count) { $left += "firewall: $(($rules | ForEach-Object { $_.DisplayName }) -join ',')" }
  $runs = Get-ItemProperty 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Run', 'HKCU:\SOFTWARE\Microsoft\Windows\CurrentVersion\Run' -ErrorAction SilentlyContinue | ForEach-Object { $_.PSObject.Properties | Where-Object { $_.Name -like '*NeoDesk*' } | ForEach-Object { $_.Name } }
  if ($runs) { $left += "Run keys: $($runs -join ',')" }
  $tasks = Get-ScheduledTask -ErrorAction SilentlyContinue | Where-Object { $_.TaskName -like '*neodesk*' }
  if ($tasks) { $left += "tasks: $(($tasks | ForEach-Object { $_.TaskName }) -join ',')" }
  $procs = @(Processes)
  if ($procs.Count) { $left += "processes: $($procs -join ' | ')" }
  Info "$kind leftovers" ($left -join ' || ')
  $config = @("$env:WINDIR\ServiceProfiles\LocalService\AppData\Roaming\NeoDesk Desktop", "$env:WINDIR\System32\config\systemprofile\AppData\Roaming\NeoDesk Desktop", "$env:APPDATA\NeoDesk Desktop") | Where-Object { Test-Path $_ }
  Info "$kind config folders kept (ID and settings for a reinstall)" ($config -join ', ')
  return $left
}

# The server, as the console runs it.
# Servers since 4.0 start a fresh install in managed enrollment, where a
# new device waits for approval; these tests join without one.
$env:ENROLLMENT_MODE = 'open'
$srv = Join-Path $env:RUNNER_TEMP 'server'; New-Item -ItemType Directory -Force -Path $srv | Out-Null
$adminPass = "Installer-Test-$(Get-Random)"
Start-Process -WindowStyle Hidden -FilePath $env:SERVER_EXE -WorkingDirectory $srv -ArgumentList @('-init-admin-pass', $adminPass, '-db', 'db.sqlite3', '-key-file', 'id_ed25519') -RedirectStandardOutput (Join-Path $srv 'out.log') -RedirectStandardError (Join-Path $srv 'err.log')
for ($i = 0; $i -lt 30; $i++) { try { Invoke-RestMethod http://127.0.0.1:21114/api/health | Out-Null; break } catch { Start-Sleep 1 } }
Check 'server answers /api/health' { Invoke-RestMethod http://127.0.0.1:21114/api/health }
$key = (Get-Content (Join-Path $srv 'id_ed25519.pub') -Raw).Trim()

$msi = Get-ChildItem $env:NEW_DESKTOP -Filter 'neodesk-*-x86_64.msi' | Select-Object -First 1
$exe = Get-ChildItem $env:NEW_DESKTOP -Filter 'neodesk-*-x86_64.exe' | Select-Object -First 1
Info 'MSI / exe' "$($msi.Name) / $($exe.Name)"

# --- MSI: silent install with the server's values ---
$code = Msi 'MSI silent install' @('/i', "`"$($msi.FullName)`"", 'SERVER=127.0.0.1:21116', "KEY=$key", 'API=http://127.0.0.1:21114', 'GROUP="Installer test"') 'msi-silent.log'
Check 'MSI silent install succeeds' { $code -eq 0 }
# The build under test is a dev build, older than the latest release: the
# service would update itself to that release shortly after it starts
Set-Opt 'allow-auto-update' 'N'
Start-Sleep 20
Info 'MSI: auto update' (Opt 'allow-auto-update')
Check 'MSI: the service runs' { (Get-Service $service -ErrorAction Stop).Status -eq 'Running' }
Info 'MSI: install-time file' ((Get-Content (Join-Path $dir 'neodesk-install.txt') -ErrorAction SilentlyContinue) -join ' | ')
Info 'MSI: server options' "$(Opt 'custom-rendezvous-server') / $(Opt 'key') / $(Opt 'api-server')"
$id = Get-Id
Info 'MSI: ID' $id
Check 'MSI silent install with SERVER, KEY and API joins the server' { Joined $id }
$version = App-Version
Check 'MSI: the version is in HKLM\SOFTWARE\NeoDesk\NeoDesk Desktop' { $version -and (Installed-Version) -eq $version } "$(Installed-Version) / $version"
Info 'MSI: what the service wrote (the MSI has only the service to write the value)' ((Service-Version-Lines) -join ' | ')
# Desktop's MSI with SERVER= installs Desktop with the server as a preset,
# not a Companion with a fixed server (neodeskapp/neodesk#423)
Check 'MSI: SERVER= makes no Companion' { -not ((Get-Content (Join-Path $dir 'neodesk-install.txt') -ErrorAction Stop) -match '^\s*(companion|receiver)\s*=\s*Y') }
Check 'MSI: SERVER= presets the server' { (Opt 'custom-rendezvous-server') -eq '127.0.0.1:21116' }
Set-Opt 'custom-rendezvous-server' '127.0.0.1'
Start-Sleep 2
Check 'MSI: the preset server can be changed' { (Opt 'custom-rendezvous-server') -eq '127.0.0.1' }
Set-Opt 'custom-rendezvous-server' '127.0.0.1:21116'
Info 'MSI: processes' ((Processes) -join ' | ')
Set-Opt 'installer-test-marker' 'kept'
Check 'MSI: a start menu entry' { Test-Path $startMenu }
Check 'MSI: a desktop shortcut' { Get-ChildItem "$env:PUBLIC\Desktop" -Filter 'NeoDesk*' -ErrorAction SilentlyContinue }

# Repair, as Apps > Modify > Repair runs it.
$product = Product-Code
Info 'MSI product code' $product
Stop-Service $service -Force -ErrorAction SilentlyContinue
Get-Process neodesk -ErrorAction SilentlyContinue | Stop-Process -Force
Start-Sleep 3
Remove-Item (Join-Path $dir 'neodesk.exe') -Force -ErrorAction SilentlyContinue
Info 'MSI: neodesk.exe deleted before the repair' (-not (Test-Path $app))
$code = Msi 'MSI repair' @('/fa', $product) 'msi-repair.log'
Check 'MSI repair succeeds' { $code -eq 0 }
Start-Sleep 15
Check 'MSI repair puts neodesk.exe back' { Test-Path $app }
Check 'MSI: the service runs after the repair' { (Get-Service $service -ErrorAction Stop).Status -eq 'Running' }
Check 'MSI: same ID after the repair' { (Get-Id) -eq $id }
Check 'MSI: settings kept by the repair' { (Opt 'installer-test-marker') -eq 'kept' }
Check 'MSI: still joined after the repair' { Joined $id }

# The same MSI again while the window is open (an update over the running app).
Start-Process $app; Start-Sleep 15
Info 'MSI: processes with the window open' ((Processes) -join ' | ')
$code = Msi 'MSI install over the running app' @('/i', "`"$($msi.FullName)`"", 'REINSTALL=ALL', 'REINSTALLMODE=vamus') 'msi-over-running.log'
Check 'MSI install over the running app succeeds' { $code -eq 0 }
Start-Sleep 20
Check 'MSI: the service runs after an install over the running app' { (Get-Service $service -ErrorAction Stop).Status -eq 'Running' }
Info 'MSI: processes after the install over the running app' ((Processes) -join ' | ')
Check 'MSI: still joined after the install over the running app' { Joined $id }
Shot 'msi-over-running'

# Removal
Get-Process neodesk -ErrorAction SilentlyContinue | Where-Object { $_.MainWindowTitle } | Stop-Process -Force
$code = Msi 'MSI uninstall' @('/x', $product) 'msi-uninstall.log'
Check 'MSI uninstall succeeds' { $code -eq 0 }
Start-Sleep 10
$left = Leftovers 'MSI'
Check 'MSI uninstall leaves nothing behind' { $left.Count -eq 0 } ($left -join ' || ')

# --- exe ---
$serviceLinesBefore = (Service-Version-Lines).Count
# With --elevate, as roll-out scripts pass it: on a computer without the
# app it used to relaunch the portable app elevated, end with 0 at once
# and install nothing (#1018)
$p = Start-Process $exe.FullName -ArgumentList '--elevate', '--silent-install' -PassThru
$null = $p.Handle
if (-not $p.WaitForExit(240000)) { Info 'exe install still running' '' }
Check 'exe: the silent install (--elevate --silent-install) ends with exit status 0' { $p.HasExited -and $p.ExitCode -eq 0 } "exit $($p.ExitCode)"
Set-Opt 'allow-auto-update' 'N'
Start-Sleep 20
Info 'exe: auto update' (Opt 'allow-auto-update')
Check 'exe: the service runs' { (Get-Service $service -ErrorAction Stop).Status -eq 'Running' }
Set-Opt 'custom-rendezvous-server' '127.0.0.1'
Set-Opt 'key' $key
Set-Opt 'installer-test-marker' 'kept'
Start-Sleep 5
$id = Get-Id
Check 'exe: joins the server' { Joined $id }
$version = App-Version
Check 'exe: the version is in HKLM\SOFTWARE\NeoDesk\NeoDesk Desktop' { $version -and (Installed-Version) -eq $version } "$(Installed-Version) / $version"
$newServiceLines = @(Service-Version-Lines | Select-Object -Skip $serviceLinesBefore)
Check "exe: the installer's script wrote the version before the service started (the service found it and wrote nothing)" { $newServiceLines.Count -eq 0 } ($newServiceLines -join ' | ')
Start-Process $app; Start-Sleep 15
Info 'exe: processes with the window open' ((Processes) -join ' | ')
# The setup file under the app's own name: the install ends the app's
# processes by that name and spares the launcher that waits for it, so the
# roll-out tool still gets the exit status (#1018)
$named = Join-Path $env:RUNNER_TEMP 'launcher\neodesk.exe'
New-Item -ItemType Directory (Split-Path $named) -Force | Out-Null
Copy-Item $exe.FullName $named -Force
$p = Start-Process $named -ArgumentList '--silent-install' -PassThru
$null = $p.Handle
if (-not $p.WaitForExit(240000)) { Info 'exe install over the running app still running' '' }
Check 'exe: a setup file named neodesk.exe ends an install over the running app with exit status 0' { $p.HasExited -and $p.ExitCode -eq 0 } "exit $($p.ExitCode)"
Start-Sleep 20
Check 'exe: the service runs after an install over the running app' { (Get-Service $service -ErrorAction Stop).Status -eq 'Running' }
Check 'exe: same ID after an install over the running app' { (Get-Id) -eq $id }
Check 'exe: the version is still in HKLM\SOFTWARE\NeoDesk\NeoDesk Desktop after an install over the running app' { $version -and (Installed-Version) -eq $version } "$(Installed-Version) / $version"
Check 'exe: settings kept by an install over the running app' { (Opt 'installer-test-marker') -eq 'kept' }
Info 'exe: processes after the install over the running app' ((Processes) -join ' | ')
Shot 'exe-over-running'
Get-Process neodesk -ErrorAction SilentlyContinue | Where-Object { $_.MainWindowTitle } | Stop-Process -Force
# A reinstall from a setup file whose name carries an invite of another
# server: the installer hands the invite's server on, as the MSI's SERVER=
# does, so the join after it asks for no Unlock (neodeskapp/neodesk#437)
$setup = Join-Path $env:RUNNER_TEMP 'NeoDesk-Setup-localhost_21114_http-ABCDEF23.exe'
Copy-Item $exe.FullName $setup -Force
$p = Start-Process $setup -ArgumentList '--silent-install' -PassThru
if (-not $p.WaitForExit(240000)) { Info 'setup file install still running' '' }
Start-Sleep 20
Info 'exe: install-time file of the setup file' ((Get-Content (Join-Path $dir 'neodesk-install.txt') -ErrorAction SilentlyContinue) -join ' | ')
Check 'exe: a setup file of another server moves the computer to it' { (Opt 'custom-rendezvous-server') -eq 'localhost' }
Check 'exe: the setup file makes no Companion' { -not ((Get-Content (Join-Path $dir 'neodesk-install.txt') -ErrorAction SilentlyContinue) -match '^\s*(companion|receiver)\s*=\s*Y') }
Check 'exe: same ID after the setup file install' { (Get-Id) -eq $id }
Get-Process neodesk -ErrorAction SilentlyContinue | Where-Object { $_.MainWindowTitle } | Stop-Process -Force
$p = Start-Process $app -ArgumentList '--uninstall' -PassThru
if (-not $p.WaitForExit(240000)) { Info 'exe uninstall still running' '' }
Start-Sleep 15
$left = Leftovers 'exe'
Check 'exe uninstall leaves nothing behind' { $left.Count -eq 0 } ($left -join ' || ')

Copy-Item (Join-Path $srv '*.log') $env:OUT -ErrorAction SilentlyContinue
Write-Host "== results"; Get-Content $results
if (Select-String -Path $results -Pattern '^FAIL' -Quiet) { exit 1 }
exit 0
