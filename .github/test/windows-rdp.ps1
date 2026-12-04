# Moves this job's session from the console to Remote Desktop on a GitHub
# Windows runner, for the parts that check what a person on Remote Desktop
# sees (neodeskapp/neodesk#821). Afterwards the console is a session of its
# own with the sign-in screen, as when the person signed in over Remote
# Desktop from another computer, and this job keeps running in its session,
# which keeps drawing. Test repo only; the runner and its account are
# throwaway.
#   windows-rdp.ps1 -Action takeover   the move
#   windows-rdp.ps1 -Action sessions   qwinsta
param(
  [Parameter(Mandatory = $true)][string]$Action,
  [int]$Seconds = 90
)
$ErrorActionPreference = 'Continue'
$work = 'C:\ndrdp-secret'

function Sessions { (qwinsta 2>&1 | Out-String).TrimEnd() }

switch ($Action) {
  'sessions' { Sessions }
  'takeover' {
    # The client, mstsc, runs in session 0 as SYSTEM: nobody signs in
    # there and its window is never minimized, so the session it shows
    # keeps drawing. It signs in as this job's account with a new password.
    $me = $env:USERNAME
    $own = (Get-Process -Id $PID).SessionId
    New-Item -ItemType Directory -Force -Path $work | Out-Null
    icacls $work /inheritance:r /grant:r 'Administrators:(OI)(CI)F' 'SYSTEM:(OI)(CI)F' | Out-Null
    $mine = 'Nd-' + [guid]::NewGuid().ToString('N').Substring(0, 16) + '!b'
    net user $me $mine | Out-Null
    $psexec = Join-Path $work 'PsExec64.exe'
    if (-not (Test-Path $psexec)) { Invoke-WebRequest -UseBasicParsing 'https://live.sysinternals.com/PsExec64.exe' -OutFile $psexec }
    $ts = 'HKLM:\System\CurrentControlSet\Control\Terminal Server'
    Set-ItemProperty -Path $ts -Name fDenyTSConnections -Value 0
    Enable-NetFirewallRule -DisplayGroup 'Remote Desktop' -ErrorAction SilentlyContinue
    $cmd = Join-Path $work 'takeover.cmd'
    Set-Content -Path $cmd -Encoding ascii -Value "@echo off`r`ncmdkey /generic:TERMSRV/127.0.0.3 /user:$env:COMPUTERNAME\$me /pass:$mine`r`nreg add `"HKCU\Software\Microsoft\Terminal Server Client`" /v AuthenticationLevelOverride /t REG_DWORD /d 0 /f`r`nstart mstsc.exe /v:127.0.0.3 /w:1280 /h:800`r`n"
    $p = Start-Process -FilePath $psexec -ArgumentList @('-accepteula', '-nobanner', '-s', '-i', '0', '-d', 'cmd.exe', '/c', $cmd) -NoNewWindow -PassThru -Wait
    "mstsc started as SYSTEM in session 0 (psexec $($p.ExitCode))"
    $until = (Get-Date).AddSeconds($Seconds)
    while ((Get-Date) -lt $until -and -not ((qwinsta 2>&1 | Out-String) -match "rdp-tcp#\d+\s+$me\s")) { Start-Sleep 2 }
    Start-Sleep 10
    Remove-Item $cmd -Force -ErrorAction SilentlyContinue
    "this job's session $((Get-Process -Id $PID).SessionId) (was $own)"
    Sessions
  }
}
