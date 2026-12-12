# The capture helper of a NeoDesk Desktop that is not installed (portable),
# neodesk-client #312. Started elevated and with no arguments, as an
# administrator starts a downloaded exe, the app starts its helper: the
# helper elevates and runs as SYSTEM, checks that its launcher is the same
# program, connects to the launcher's pipe, proves itself with the one-time
# token, and only then opens the shared memory and captures. Then a UAC
# prompt on the secure desktop while the helper runs.
# MODE plain: the exe as downloaded; quick: with NEODESK_QUICK_SUPPORT=1,
# which a packed quick support file sets for the app it unpacks.
# Env: NEW_DESKTOP (folder with the build's exe), MODE, OUT.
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
  Get-CimInstance Win32_Process -Filter "Name like 'neodesk%'" -ErrorAction SilentlyContinue |
    ForEach-Object { $o = Invoke-CimMethod -InputObject $_ -MethodName GetOwner -ErrorAction SilentlyContinue; "$($_.ProcessId)/s$($_.SessionId)/$($o.User) $($_.CommandLine)" }
}
function Helper { Processes | Where-Object { $_ -match '/SYSTEM ' -and $_ -match '--portable-service' } }
# Every log of the app: the launcher's (this account) and the helper's (SYSTEM)
$logRoots = @($env:APPDATA, 'C:\Windows\System32\config\systemprofile\AppData\Roaming')
function Log-Files { foreach ($root in $logRoots) { Get-ChildItem $root -Directory -Filter 'NeoDesk*' -ErrorAction SilentlyContinue | ForEach-Object { Get-ChildItem (Join-Path $_.FullName 'log') -Recurse -Filter '*.log' -ErrorAction SilentlyContinue } } }
function Log-Lines($pattern) { Log-Files | Select-String -Pattern $pattern -ErrorAction SilentlyContinue | ForEach-Object { "$($_.Path | Split-Path -Leaf): $($_.Line.Substring(0, [Math]::Min(220, $_.Line.Length)))" } }
$uac = Get-ItemProperty 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Policies\System' -ErrorAction SilentlyContinue
Info 'system' "$((Get-CimInstance Win32_OperatingSystem).Caption) session $((Get-Process -Id $PID).SessionId) user $env:USERNAME EnableLUA=$($uac.EnableLUA) ConsentPromptBehaviorAdmin=$($uac.ConsentPromptBehaviorAdmin) PromptOnSecureDesktop=$($uac.PromptOnSecureDesktop)"

# The shared-memory folder 1.6.0 made; the new build removes it once
$legacy = 'C:\ProgramData\NeoDesk Desktop\portable_service_shmem'
if ($env:MODE -eq 'plain') {
  New-Item -ItemType Directory -Force -Path $legacy | Out-Null
  Set-Content -Path (Join-Path $legacy 'shared_memory_portable_service_1_2') -Value 'old'
}

$exe = Get-ChildItem $env:NEW_DESKTOP -Recurse -Filter 'neodesk-*-x86_64.exe' | Select-Object -First 1
Info 'exe' $exe.Name
$dir = Join-Path $env:RUNNER_TEMP 'portable'
New-Item -ItemType Directory -Force -Path $dir | Out-Null
$copy = Join-Path $dir $exe.Name
Copy-Item $exe.FullName $copy
if ($env:MODE -eq 'quick') { $env:NEODESK_QUICK_SUPPORT = '1' }
$app = Start-Process $copy -PassThru
Remove-Item Env:NEODESK_QUICK_SUPPORT -ErrorAction SilentlyContinue
$deadline = (Get-Date).AddSeconds(120)
while ((Get-Date) -lt $deadline -and -not (Helper)) { Start-Sleep 3 }
Start-Sleep 15
Info 'processes' ((Processes) -join ' | ')
Check 'a capture helper runs as SYSTEM' { Helper } ((Helper) -join ' | ')
Check 'the launcher took the helper after its token' { Log-Lines 'Got portable service ipc connection' } ((Log-Lines 'Got portable service ipc connection') -join ' | ')
$refusals = Log-Lines 'handshake failed|is not the launching process|different session|launcher executable does not match|creation time does not match|Failed to start portable service IPC|Missing portable service IPC token'
Check 'nothing refused the helper or its launcher' { -not $refusals } ($refusals -join ' | ')
if ($env:MODE -eq 'plain') {
  Check 'the old shared-memory folder is gone' { -not (Test-Path $legacy) }
}
Shot 'helper-running'

# A UAC prompt on the secure desktop while the helper runs: what the
# supporter needs to see. A process of this account without its
# administrator rights asks for elevation.
$policy = 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Policies\System'
Set-ItemProperty $policy -Name ConsentPromptBehaviorAdmin -Value 2 -ErrorAction SilentlyContinue
Set-ItemProperty $policy -Name PromptOnSecureDesktop -Value 1 -ErrorAction SilentlyContinue
# A task of this account without its administrator rights (RL LIMITED) in
# this session asks for elevation, as a person's program does
$ask = Join-Path $env:RUNNER_TEMP 'ask-elevation.cmd'
Set-Content -Path $ask -Value 'powershell.exe -NoProfile -Command "Start-Process cmd.exe -Verb RunAs"' -Encoding ascii
& schtasks.exe /Create /F /TN nd-ask-elevation /TR "`"$ask`"" /SC ONCE /ST 23:59 /RL LIMITED /IT /RU $env:USERNAME | Out-Null
& schtasks.exe /Run /TN nd-ask-elevation | Out-Null
Start-Sleep 12
$consent = Get-Process consent -ErrorAction SilentlyContinue
Info 'the UAC prompt (consent.exe)' (($consent | ForEach-Object { "$($_.Id)/s$($_.SessionId)" }) -join ' ')
Shot 'uac-prompt'
Start-Sleep 20
Check 'the helper still runs while the prompt is up' { Helper } ((Helper) -join ' | ')
$captureErrors = Log-Lines 'Failed to capture|capture error|DXGI|desktop switch|switch desktop|secure desktop|Winlogon'
Info 'capture and desktop lines of the logs' (($captureErrors | Select-Object -Last 15) -join ' | ')
$consent | Stop-Process -Force -ErrorAction SilentlyContinue
& schtasks.exe /Delete /F /TN nd-ask-elevation | Out-Null
Start-Sleep 5

Info 'errors in the logs' (((Log-Lines 'panicked|\[ERROR\]') | Select-Object -First 20) -join ' | ')
foreach ($root in $logRoots) {
  Get-ChildItem $root -Directory -Filter 'NeoDesk*' -ErrorAction SilentlyContinue | ForEach-Object {
    Copy-Item (Join-Path $_.FullName 'log') (Join-Path $env:OUT ("log-" + ($root -replace '[\\:]', '_') + '-' + $_.Name)) -Recurse -Force -ErrorAction SilentlyContinue
  }
}
Get-Process neodesk* -ErrorAction SilentlyContinue | Stop-Process -Force
$failed = (Get-Content $results | Where-Object { $_ -like 'FAIL*' }).Count
Write-Host "$failed failed"
exit [int]($failed -gt 0)
