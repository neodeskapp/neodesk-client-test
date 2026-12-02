# The lock of the settings in the installed service on Windows
# (neodeskapp/neodesk#439): the service takes a change to a locked setting
# only from an elevated process or from a window that was unlocked, with
# administrator rights or the unlock PIN, which the service checks itself.
# This job runs elevated; the person's processes run with a limited token
# (runas /trustlevel), as without administrator rights.
# Env: NEW_DESKTOP (folder with the build's MSI), OUT.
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
$ui = Join-Path $env:GITHUB_WORKSPACE '.github\test\ui.ps1'
$title = 'NeoDesk Desktop'
function Ui($action, $name = '', $text = '', $index = 0) {
  $a = @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', $ui, '-Action', $action, '-Title', $title, '-Index', $index)
  if ($name) { $a += @('-Name', $name) }
  if ($text) { $a += @('-Text', $text) }
  ((& powershell @a 2>&1) | Out-String).Trim()
}
function Dump($file) {
  $out = Ui 'dump'
  Set-Content -Path (Join-Path $env:OUT $file) -Value $out -Encoding utf8
  $out
}
function Run($exe, [string[]]$arguments, $seconds = 60) {
  $o = Join-Path $env:TEMP "run-$(Get-Random).out"; $e = "$o.err"
  $p = Start-Process -FilePath $exe -ArgumentList $arguments -NoNewWindow -PassThru -RedirectStandardOutput $o -RedirectStandardError $e
  if (-not $p.WaitForExit($seconds * 1000)) { $p.Kill(); return [pscustomobject]@{ Code = 'timeout'; Out = '' } }
  [pscustomobject]@{ Code = $p.ExitCode; Out = ((Get-Content $o -Raw) + (Get-Content $e -Raw)).Trim() }
}
# A command with a limited token, as a person without administrator rights
# runs it; answers its exit code and output.
$work = 'C:\ndlock'
New-Item -ItemType Directory -Force -Path $work | Out-Null
function Run-Limited([string]$command, $seconds = 60) {
  $n = Get-Random
  $script = Join-Path $work "limited-$n.cmd"
  $code = Join-Path $work "limited-$n.code"
  $out = Join-Path $work "limited-$n.out"
  Set-Content -Path $script -Encoding ascii -Value "@echo off`r`n$command > $out 2>&1`r`necho %errorlevel% > $code`r`n"
  runas /trustlevel:0x20000 "cmd.exe /c $script" | Out-Null
  $until = (Get-Date).AddSeconds($seconds)
  while ((Get-Date) -lt $until -and -not (Test-Path $code)) { Start-Sleep 1 }
  [pscustomobject]@{ Code = if (Test-Path $code) { (Get-Content $code -Raw).Trim() } else { 'timeout' }; Out = if (Test-Path $out) { (Get-Content $out -Raw).Trim() } else { '' } }
}
# The service's logs, wherever this version keeps them
$serviceLogDirs = @('C:\Windows\ServiceProfiles\LocalService\AppData\Roaming\NeoDesk Desktop\log', 'C:\Windows\System32\config\systemprofile\AppData\Roaming\NeoDesk Desktop\log', (Join-Path $env:ProgramData 'NeoDesk Desktop'))
function Service-Log { (Get-ChildItem $serviceLogDirs -Recurse -Filter '*.log' -ErrorAction SilentlyContinue | Get-Content -ErrorAction SilentlyContinue) -join "`n" }

# 1. The MSI, as an administrator installs it
$msi = Get-ChildItem $env:NEW_DESKTOP -Recurse -Filter 'neodesk-*-x86_64.msi' | Select-Object -First 1
Info 'msi' $msi.Name
$p = Start-Process msiexec.exe -ArgumentList @('/i', "`"$($msi.FullName)`"", '/qn', '/norestart', '/l*v', "`"$(Join-Path $env:OUT 'msi.log')`"") -Wait -PassThru
Info 'msi exit' $p.ExitCode
Check 'the service runs' { for ($i = 0; $i -lt 40; $i++) { if ((Get-Service 'NeoDesk Desktop' -ErrorAction SilentlyContinue).Status -eq 'Running') { return $true }; Start-Sleep 3 }; $false }
Start-Sleep 25
$app = Join-Path $env:ProgramFiles 'NeoDesk Desktop\neodesk.exe'

# 2. Who is who: this job elevated, runas /trustlevel limited
Info 'this job' ((whoami /groups | Select-String 'Mandatory Label') -join ' ')
$limited = Run-Limited 'whoami /groups'
Info 'a limited process' (($limited.Out -split "`n" | Select-String 'Mandatory Label|Administrators') -join ' ')
$limitedPs = Run-Limited 'powershell -NoProfile -Command "([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)"'
Check 'a limited process has no administrator rights' { $limitedPs.Out -match 'False' } $limitedPs.Out

# 3. The command line, elevated, still changes a locked setting
$r = Run $app @('--option', 'allow-auto-disconnect', 'Y')
Info '--option allow-auto-disconnect Y (elevated)' "exit $($r.Code) $($r.Out)"
Check 'an elevated --option changes a locked setting' { (Run $app @('--option', 'allow-auto-disconnect')).Out -eq 'Y' }

# 4. The window, limited, with an unlock PIN set by an administrator
$r = Run $app @('--set-unlock-pin', '2468')
Check 'an elevated --set-unlock-pin sets the PIN' { $r.Code -eq 0 } "exit $($r.Code) $($r.Out)"
runas /trustlevel:0x20000 "`"$app`"" | Out-Null
Start-Sleep 30
$window = Get-CimInstance Win32_Process -Filter "Name='neodesk.exe'" | Where-Object { $_.CommandLine -match 'neodesk\.exe"?\s*$' } | Select-Object -First 1
Info 'the window' "$($window.ProcessId) $($window.CommandLine)"
Shot 'window'
$user2 = Get-ChildItem (Join-Path $env:APPDATA 'NeoDesk Desktop\config') -Filter '*2.toml' -ErrorAction SilentlyContinue | Select-Object -First 1
$pinLine = if ($user2) { (Get-Content $user2.FullName | Select-String '^unlock_pin') -join ' ' } else { 'no file' }
Check "the person's profile keeps no copy of the unlock PIN" { $user2 -and ($pinLine -eq '' -or $pinLine -match "^unlock_pin = ''$") } "$($user2.FullName): $pinLine"

# 5. A limited process can't unlock a window: the service sees it is not elevated
$r = Run-Limited "`"$app`" --unlock-settings $($window.ProcessId)"
Check 'a limited --unlock-settings is refused by the service' { $r.Code -eq '1' } "exit $($r.Code) $($r.Out)"
Check 'the service says why' { (Service-Log) -match 'Refused unlocking another process' }

# 6. Settings, Security: locked; Unlock with the PIN, a wrong one first
Ui 'click' 'Settings' | Out-Null
Start-Sleep 4
Ui 'click' 'Security' | Out-Null
Start-Sleep 4
Shot 'security-locked'
$page = Dump 'ui-security-locked.txt'
Check 'Security is locked' { $page -match 'These settings are locked' }
$before = (Run $app @('--option', 'enable-keyboard')).Out
Info 'enable-keyboard before' "'$before'"
Ui 'click' 'Unlock' | Out-Null
Start-Sleep 3
Shot 'pin-dialog'
Dump 'ui-pin-dialog.txt' | Out-Null
Ui 'text' '' '1357' | Out-Null
Ui 'keys' '' '{ENTER}' | Out-Null
Start-Sleep 3
Shot 'pin-wrong'
$wrong = Dump 'ui-pin-wrong.txt'
Info 'after a wrong PIN (the screenshot pin-wrong shows the message)' (($wrong -split "`n" | Select-String 'PIN') -join ' | ')
Ui 'keys' '' '{ESC}' | Out-Null
Start-Sleep 2
Check 'after a wrong PIN Security stays locked' { (Dump 'ui-security-still-locked.txt') -match 'These settings are locked' }
Ui 'click' 'Unlock' | Out-Null
Start-Sleep 3
Ui 'text' '' '2468' | Out-Null
Ui 'keys' '' '{ENTER}' | Out-Null
Start-Sleep 4
Shot 'security-unlocked'
$page = Dump 'ui-security-unlocked.txt'
Check 'the right PIN unlocks Security' { $page -notmatch 'These settings are locked' -and $page -notmatch "`tPIN`t" }
Check 'the service unlocked the window' { (Service-Log) -match "Unlocked the settings for the process $($window.ProcessId)" }

# 7. A change on the unlocked page reaches the service: the switch of
# Use mouse and keyboard (the second element of that name)
Info 'click on the switch of Use mouse and keyboard' (Ui 'click' 'Use mouse and keyboard' '' 1)
Start-Sleep 5
Shot 'security-changed'
$after = (Run $app @('--option', 'enable-keyboard')).Out
Check 'the unlocked window changes a locked setting' { $after -ne $before } "before '$before' after '$after'"
foreach ($d in $serviceLogDirs) { if (Test-Path $d) { Copy-Item $d (Join-Path $env:OUT ('service-log-' + (Split-Path $d -Leaf))) -Recurse -Force -ErrorAction SilentlyContinue } }
Info 'service log files' ((Get-ChildItem $serviceLogDirs -Recurse -Filter '*.log' -ErrorAction SilentlyContinue | ForEach-Object { $_.FullName }) -join '; ')
Copy-Item (Join-Path $env:APPDATA 'NeoDesk Desktop\log') (Join-Path $env:OUT 'user-log') -Recurse -Force -ErrorAction SilentlyContinue

Write-Host '== results'; Get-Content $results
if (Select-String -Path $results -Pattern '^FAIL' -Quiet) { exit 1 }
exit 0
