# Reads and drives a window of the apps through Windows UI Automation (test
# repo only): the Flutter windows answer it once something asks.
#   ui.ps1 -Action dump  -Title "NeoDesk Companion"
#   ui.ps1 -Action click -Title "NeoDesk Companion" -Name "Allow"
#   ui.ps1 -Action type  -Title "NeoDesk Companion" -Name "Server address" -Text "127.0.0.1"
# -Title is the window's exact title; -Name the element's name, or a
# -like pattern with *. Prints one line per element (dump) or what it did.
param(
  [Parameter(Mandatory = $true)][string]$Action,
  [Parameter(Mandatory = $true)][string]$Title,
  [string]$Name = '',
  [string]$Text = '',
  [string]$Type = '',
  [int]$Index = 0
)
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName UIAutomationClient, UIAutomationTypes, System.Windows.Forms
Add-Type @"
using System;
using System.Runtime.InteropServices;
public static class NdInput {
  [DllImport("user32.dll")] public static extern bool SetCursorPos(int x, int y);
  [DllImport("user32.dll")] public static extern void mouse_event(uint flags, uint dx, uint dy, uint data, UIntPtr extra);
  [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr window);
}
"@
$auto = [System.Windows.Automation.AutomationElement]
$scope = [System.Windows.Automation.TreeScope]

function Find-Windows {
  $cond = New-Object System.Windows.Automation.PropertyCondition($auto::NameProperty, $Title)
  @($auto::RootElement.FindAll($scope::Children, $cond))
}
function Elements($window) {
  @($window.FindAll($scope::Descendants, [System.Windows.Automation.Condition]::TrueCondition))
}
function Line($e) {
  $r = $e.Current.BoundingRectangle
  $kind = $e.Current.ControlType.ProgrammaticName -replace '^ControlType\.', ''
  $box = if ($r.IsEmpty) { 'no box' } else { "$([int]$r.X),$([int]$r.Y) $([int]$r.Width)x$([int]$r.Height)" }
  "$kind`t$($e.Current.Name -replace '\s+', ' ')`t$box`t$(if ($e.Current.IsEnabled) { 'enabled' } else { 'disabled' })"
}

$windows = Find-Windows
if ($windows.Count -eq 0) { Write-Output "NOWINDOW`t$Title"; exit 3 }
# The first question turns the window's accessibility tree on; ask again
# until it has elements.
$all = @()
for ($try = 0; $try -lt 8; $try++) {
  $all = @(); foreach ($w in $windows) { $all += Elements $w }
  if ($all.Count -gt 3) { break }
  Start-Sleep -Milliseconds 1500
  $windows = Find-Windows
}
if ($Action -eq 'dump') {
  Write-Output "WINDOWS`t$($windows.Count)`tELEMENTS`t$($all.Count)"
  foreach ($e in $all) { try { Write-Output (Line $e) } catch { } }
  exit 0
}

$hits = @($all | Where-Object {
    try {
      ($_.Current.Name -like $Name) -and (-not $Type -or $_.Current.ControlType.ProgrammaticName -eq "ControlType.$Type") -and -not $_.Current.BoundingRectangle.IsEmpty
    } catch { $false }
  })
if ($hits.Count -le $Index) { Write-Output "NOELEMENT`t$Name`t$($hits.Count) of $($all.Count)"; exit 4 }
$target = $hits[$Index]
$r = $target.Current.BoundingRectangle
$x = [int]($r.X + $r.Width / 2); $y = [int]($r.Y + $r.Height / 2)
foreach ($w in $windows) { try { [NdInput]::SetForegroundWindow([IntPtr]$w.Current.NativeWindowHandle) | Out-Null } catch { } }
Start-Sleep -Milliseconds 300
[NdInput]::SetCursorPos($x, $y) | Out-Null
Start-Sleep -Milliseconds 150
[NdInput]::mouse_event(2, 0, 0, 0, [UIntPtr]::Zero)
Start-Sleep -Milliseconds 80
[NdInput]::mouse_event(4, 0, 0, 0, [UIntPtr]::Zero)
Write-Output "CLICKED`t$(Line $target)`tat $x,$y"
if ($Action -eq 'type') {
  Start-Sleep -Milliseconds 500
  $escaped = [regex]::Replace($Text, '[+^%~(){}\[\]]', { param($m) "{$($m.Value)}" })
  [System.Windows.Forms.SendKeys]::SendWait($escaped)
  Write-Output "TYPED`t$($Text.Length) characters"
}
exit 0
