# First sessions to a NeoDesk Desktop that is not installed (portable),
# started by its person without elevation (neodeskapp/neodesk#1169, #1170).
# The program runs from a task of this account with its limited rights, as
# a person double-clicks a download. A viewer of a second local account
# connects by direct IP without a password; the person clicks Allow in the
# connection window. Each session: pictures, the connection window's and
# the viewer's elements, the viewer's More menu and its Their computer
# submenu, and the capture helper's state.
# Env: EXE (the portable exe), LABEL, OUT, SESSIONS.
$ErrorActionPreference = 'Continue'
New-Item -ItemType Directory -Force -Path $env:OUT | Out-Null
$results = Join-Path $env:OUT 'results.txt'
Set-Content -Path $results -Value '' -Encoding utf8
function Record($kind, $name, $detail = '') { $line = "$kind`t$name`t$detail"; Add-Content -Path $results -Value $line -Encoding utf8; Write-Host $line }
function Check($name, [scriptblock]$test, $detail = '') { $ok = $false; try { $ok = [bool](& $test) } catch { $detail = "$detail $($_.Exception.Message)" }; if ($ok) { Record PASS $name $detail } else { Record FAIL $name $detail } }
function Info($name, $detail) { Record INFO $name "$detail" }
Add-Type -AssemblyName System.Windows.Forms, System.Drawing
Add-Type -TypeDefinition @"
using System;
using System.Collections.Generic;
using System.Runtime.InteropServices;
using System.Text;
public static class NdWin {
  delegate bool EnumProc(IntPtr h, IntPtr l);
  [DllImport("user32.dll")] static extern bool EnumWindows(EnumProc cb, IntPtr l);
  [DllImport("user32.dll")] static extern bool IsWindowVisible(IntPtr h);
  [DllImport("user32.dll", CharSet = CharSet.Unicode)] static extern int GetWindowText(IntPtr h, StringBuilder s, int n);
  [DllImport("user32.dll")] static extern uint GetWindowThreadProcessId(IntPtr h, out uint pid);
  public static List<string> List() {
    var found = new List<string>();
    EnumWindows((h, l) => {
      if (!IsWindowVisible(h)) return true;
      var sb = new StringBuilder(512);
      GetWindowText(h, sb, 512);
      uint pid; GetWindowThreadProcessId(h, out pid);
      if (sb.Length > 0) found.Add(pid + "`t" + sb.ToString());
      return true;
    }, IntPtr.Zero);
    return found;
  }
}
"@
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
  Get-CimInstance Win32_Process -Filter "Name like 'neodesk%'" -ErrorAction SilentlyContinue |
    ForEach-Object { $o = Invoke-CimMethod -InputObject $_ -MethodName GetOwner -ErrorAction SilentlyContinue; "$($_.ProcessId)/s$($_.SessionId)/$($o.User) $($_.CommandLine)" }
}
$neodeskPids = { @(Get-Process -Name 'neodesk*' -ErrorAction SilentlyContinue | ForEach-Object { "$($_.Id)" }) }
function AppWindows { $ids = & $neodeskPids; @([NdWin]::List() | Where-Object { $ids -contains ($_ -split "`t")[0] }) }
function Ui($action, $title, $name = '', [int]$window = 0) {
  $a = @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', (Join-Path $PSScriptRoot 'ui.ps1'), '-Action', $action, '-Title', $title, '-Window', $window)
  if ($name) { $a += @('-Name', $name) }
  (& powershell.exe @a 2>&1 | Out-String)
}
# Each app window as title and its index among the windows of that title
function AppWindowSlots {
  $seen = @{}
  foreach ($w in AppWindows) {
    $title = ($w -split "`t", 2)[1]
    $i = [int]$seen[$title]; $seen[$title] = $i + 1
    [pscustomobject]@{ Title = $title; Index = $i }
  }
}
function DumpAll($label) {
  foreach ($slot in AppWindowSlots) {
    $out = Ui dump $slot.Title '' $slot.Index
    $safe = ($slot.Title -replace '[^A-Za-z0-9._-]', '_') + "-$($slot.Index)"
    Set-Content -Path (Join-Path $env:OUT "$label-$safe.txt") -Value $out -Encoding utf8
    $names = @($out -split "`r?`n" | Select-Object -Skip 1 | ForEach-Object { ($_ -split "`t")[1] } | Where-Object { $_ }) | Select-Object -First 40
    Info "$label window '$($slot.Title)' #$($slot.Index)" ($names -join ' | ')
  }
}
$logRoots = @($env:APPDATA, 'C:\Windows\System32\config\systemprofile\AppData\Roaming', 'C:\Users\ndviewer\AppData\Roaming')
function Log-Lines($pattern) {
  foreach ($root in $logRoots) {
    Get-ChildItem $root -Directory -Filter 'NeoDesk*' -ErrorAction SilentlyContinue | ForEach-Object {
      Get-ChildItem (Join-Path $_.FullName 'log') -Recurse -Filter '*.log' -ErrorAction SilentlyContinue |
        Select-String -Pattern $pattern -ErrorAction SilentlyContinue |
        ForEach-Object { "$($_.Path | Split-Path -Parent | Split-Path -Leaf)/$($_.Path | Split-Path -Leaf): $($_.Line.Substring(0, [Math]::Min(220, $_.Line.Length)))" }
    }
  }
}

Info 'system' "$((Get-CimInstance Win32_OperatingSystem).Caption) session $((Get-Process -Id $PID).SessionId) user $env:USERNAME"
Info 'exe' "$env:LABEL $env:EXE"

# The app reaches nothing outside: no ID server, only direct IP. Options
# go into the account's settings file before the first start.
function Write-Options($appdata, [string[]]$options) {
  $dir = Join-Path $appdata 'NeoDesk Desktop\config'
  New-Item -ItemType Directory -Force -Path $dir | Out-Null
  Set-Content -Path (Join-Path $dir 'NeoDesk Desktop2.toml') -Encoding utf8 -Value (@('[options]') + $options)
}
$quiet = @("custom-rendezvous-server = '127.0.0.1'", "relay-server = '127.0.0.1'", "api-server = 'http://127.0.0.1:9'", "enable-check-update = 'N'")
Write-Options $env:APPDATA ($quiet + @("direct-server = 'Y'"))

# The viewer: a second local account with its own settings
$password = 'Nd-' + [guid]::NewGuid().ToString('N').Substring(0, 16) + '!a1'
& net.exe user ndviewer $password /add | Out-Null
$cred = New-Object System.Management.Automation.PSCredential('ndviewer', (ConvertTo-SecureString $password -AsPlainText -Force))
Start-Process -Credential $cred -LoadUserProfile -FilePath cmd.exe -ArgumentList '/c', 'exit' -Wait -WindowStyle Hidden
Write-Options 'C:\Users\ndviewer\AppData\Roaming' $quiet
& icacls.exe 'C:\Users\ndviewer\AppData\Roaming\NeoDesk Desktop' /grant 'ndviewer:(OI)(CI)F' /T | Out-Null

New-Item -ItemType Directory -Force -Path C:\nd-target, C:\nd-viewer | Out-Null
$name = Split-Path $env:EXE -Leaf
Copy-Item $env:EXE C:\nd-target\$name
Copy-Item $env:EXE C:\nd-viewer\$name
& icacls.exe C:\nd-viewer /grant 'ndviewer:(OI)(CI)RX' /T | Out-Null

# The person starts the program as downloaded: a task of this account with
# its limited rights, in this session
& schtasks.exe /Create /F /TN nd-portable-target /TR "`"C:\nd-target\$name`"" /SC ONCE /ST 23:59 /RL LIMITED /IT /RU $env:USERNAME | Out-Null
& schtasks.exe /Run /TN nd-portable-target | Out-Null
$deadline = (Get-Date).AddSeconds(120)
while ((Get-Date) -lt $deadline -and -not (AppWindows)) { Start-Sleep 3 }
Start-Sleep 20
Info 'processes after the start' ((Processes) -join ' | ')
Info 'windows after the start' ((AppWindows) -join ' | ')
Shot "$env:LABEL-0-started"
DumpAll "$env:LABEL-0-started"

$sessions = [int]($env:SESSIONS)
if ($sessions -lt 1) { $sessions = 2 }
for ($n = 1; $n -le $sessions; $n++) {
  $tag = "$env:LABEL-$n"
  $before = @(Processes)
  $viewer = Start-Process -Credential $cred -FilePath "C:\nd-viewer\$name" -ArgumentList '--connect', '127.0.0.1' -WorkingDirectory C:\nd-viewer -PassThru
  Info "$tag viewer started" $viewer.Id
  $deadline = (Get-Date).AddSeconds(90)
  while ((Get-Date) -lt $deadline -and -not (Processes | Where-Object { $_ -match '--cm' })) { Start-Sleep 3 }
  Start-Sleep 10
  Info "$tag processes" ((Processes) -join ' | ')
  Info "$tag windows" ((AppWindows) -join ' | ')
  Shot "$tag-a-asked"
  DumpAll "$tag-a"
  # The person lets the caller in
  $clicked = $false
  foreach ($slot in AppWindowSlots) {
    foreach ($button in @('I understand, allow', 'Allow', 'Accept')) {
      $out = Ui click $slot.Title $button $slot.Index
      if ($out -match '^CLICKED') { Info "$tag the person clicks $button" "$($slot.Title) #$($slot.Index) $($out.Trim())"; $clicked = $true; break }
    }
    if ($clicked) { break }
  }
  Check "$tag the connection window shows Allow and the person clicks it" { $clicked }
  Start-Sleep 20
  Shot "$tag-b-in"
  DumpAll "$tag-b"
  # The viewer's More menu and Their computer
  $remote = AppWindows | ForEach-Object { ($_ -split "`t", 2)[1] } | Where-Object { $_ -match '127\.0\.0\.1' } | Select-Object -First 1
  Info "$tag the viewer's session window" $remote
  if ($remote) {
    Info "$tag click More" (Ui click $remote 'More').Trim()
    Start-Sleep 3
    Shot "$tag-c-more"
    $out = Ui dump $remote
    Set-Content -Path (Join-Path $env:OUT "$tag-c-more.txt") -Value $out -Encoding utf8
    Info "$tag click Their computer" (Ui click $remote 'Their computer').Trim()
    Start-Sleep 3
    Shot "$tag-d-their-computer"
    $out = Ui dump $remote
    Set-Content -Path (Join-Path $env:OUT "$tag-d-their-computer.txt") -Value $out -Encoding utf8
    $items = @('Restart their computer', 'Ask for administrator rights', 'Lock it when the session ends', 'Privacy mode') | Where-Object { $out -match [regex]::Escape($_) }
    Check "$tag Their computer opens its submenu" { $items.Count -gt 0 } ($items -join ', ')
  }
  $cmShown = Get-ChildItem $env:OUT -Filter "$tag-b-*.txt" | Where-Object { (Get-Content $_.FullName -Raw) -match 'Stop session|Disconnect|Connected for' }
  Check "$tag the connection window shows the session" { $cmShown } (($cmShown | ForEach-Object Name) -join ' ')
  # End the session from the viewer's side
  Get-CimInstance Win32_Process -Filter "Name like 'neodesk%'" | Where-Object { $_.CommandLine -match '--connect|--cm' -or ((Invoke-CimMethod -InputObject $_ -MethodName GetOwner).User -eq 'ndviewer') } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
  Start-Sleep 15
}

Info 'connection window and session lines of the logs' ((Log-Lines 'cm|connection manager|Connection opened|authorized|start cm|--cm|ipc' | Select-Object -Last 40) -join ' | ')
Get-ChildItem $logRoots -Directory -Filter 'NeoDesk*' -ErrorAction SilentlyContinue | ForEach-Object {
  $dest = Join-Path $env:OUT ("logs-" + ($_.FullName -replace '[^A-Za-z0-9]', '_'))
  Copy-Item (Join-Path $_.FullName 'log') $dest -Recurse -ErrorAction SilentlyContinue
}
& net.exe user ndviewer /delete | Out-Null
