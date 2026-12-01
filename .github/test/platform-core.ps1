# NeoDesk Headless on Windows Server Core (platform job): runs inside a
# servercore container with the zip of a neodesk-headless.yml run unpacked
# at C:\ndh. The program without a command, install.ps1, the service's ID
# and the uninstall, as the headless workflow checks them on the full
# Windows Server.
$ErrorActionPreference = 'Continue'
$out = 'C:\ndh\out'
New-Item -ItemType Directory -Force -Path $out | Out-Null
$results = Join-Path $out 'results.txt'
Set-Content -Path $results -Value '' -Encoding utf8
function Record($kind, $name, $detail = '') { $line = "$kind`t$name`t$detail"; Add-Content -Path $results -Value $line -Encoding utf8; Write-Host $line }
function Check($name, [scriptblock]$test, $detail = '') { $ok = $false; try { $ok = [bool](& $test) } catch { $detail = "$detail $($_.Exception.Message)" }; if ($ok) { Record PASS $name $detail } else { Record FAIL $name $detail } }
function Info($name, $detail) { Record INFO $name "$detail" }
function Run($exe, [string[]]$arguments, $seconds = 60) {
  $o = Join-Path $env:TEMP "run-$(Get-Random).out"; $e = "$o.err"
  $p = Start-Process -FilePath $exe -ArgumentList $arguments -NoNewWindow -PassThru -RedirectStandardOutput $o -RedirectStandardError $e
  if (-not $p.WaitForExit($seconds * 1000)) { $p.Kill(); return [pscustomobject]@{ Code = 'timeout'; Out = '' } }
  [pscustomobject]@{ Code = $p.ExitCode; Out = ((Get-Content $o -Raw) + (Get-Content $e -Raw)) }
}

$os = Get-ItemProperty 'HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion'
Info 'system' "$($os.ProductName) $($os.InstallationType) $($os.CurrentBuild)"
$dir = Get-ChildItem 'C:\ndh\zip' -Directory | Select-Object -First 1
$exe = Join-Path $dir.FullName 'neodesk.exe'
$bare = Join-Path $out 'bare.txt'
& $exe *> $bare
$code = $LASTEXITCODE
# 0xC0000135: a DLL the program imports is missing
Check 'unpacked: the program starts without a command' { $code -eq 0 } ('exit 0x{0:X8}' -f $code)
Check 'unpacked: it prints its usage' { (Get-Content $bare -Raw) -match '--join' }
# The DLLs the program imports (deps.txt, from dumpbin on the runner) that
# this system doesn't have; api-ms-win-* are API sets the loader maps
$deps = Get-Content 'C:\ndh\deps.txt' -ErrorAction SilentlyContinue | ForEach-Object { $_.Trim() } | Where-Object { $_ -match '\.dll$' -and $_ -notlike 'api-ms-win-*' }
$missing = $deps | Where-Object { -not (Test-Path (Join-Path $env:WINDIR "System32\$_")) -and -not (Test-Path (Join-Path $dir.FullName $_)) }
Info 'unpacked: imported DLLs' ($deps -join ' ')
Check 'unpacked: every imported DLL is on this system' { -not $missing } ($missing -join ' ')

$script = Join-Path $dir.FullName 'install.ps1'
$r = Run 'powershell.exe' @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', "`"$script`"") 180
Info 'install.ps1' "exit $($r.Code): $($r.Out.Trim())"
Check 'install: the service runs' { (Get-Service 'NeoDesk Headless' -ErrorAction SilentlyContinue).Status -eq 'Running' }
$installed = Join-Path $env:ProgramFiles 'NeoDesk Headless\neodesk.exe'
$id = ''
$until = (Get-Date).AddSeconds(90)
while ((Get-Date) -lt $until) {
  $id = (Run $installed @('--get-id') 30).Out.Trim()
  if ($id -match '^\d{6,}$') { break }
  Start-Sleep -Seconds 3
}
Check 'install: the service answers --get-id' { $id -match '^\d{6,}$' } $id
$log = Join-Path $env:ProgramData 'NeoDesk Headless\log'
Get-ChildItem $log -Recurse -Filter '*.log' -ErrorAction SilentlyContinue | Select-String -Pattern 'panicked|\[ERROR\]' | Select-Object -First 15 |
  ForEach-Object { Info 'service log error' $_.Line.Substring(0, [Math]::Min(250, $_.Line.Length)) }
Copy-Item $log (Join-Path $out 'service-log') -Recurse -Force -ErrorAction SilentlyContinue

$r = Run 'powershell.exe' @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', "`"$script`"", '-Uninstall') 120
Info 'install.ps1 -Uninstall' "exit $($r.Code): $($r.Out.Trim())"
Check 'uninstall: the service is gone' { -not (Get-Service 'NeoDesk Headless' -ErrorAction SilentlyContinue) }
Check 'uninstall: the program is gone' { -not (Test-Path $installed) }
Info 'uninstall: left in ProgramData' ((Get-ChildItem (Join-Path $env:ProgramData 'NeoDesk Headless') -Recurse -ErrorAction SilentlyContinue | ForEach-Object { $_.FullName.Replace($env:ProgramData, '') }) -join '; ')
