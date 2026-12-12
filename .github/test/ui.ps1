# Reads and drives a window of the apps (test repo only). The Flutter
# windows answer Microsoft Active Accessibility once something asks, so
# the elements come with their names and places.
#   ui.ps1 -Action dump    -Title "NeoDesk Companion"
#   ui.ps1 -Action click   -Title "NeoDesk Companion" -Name "Allow"
#   ui.ps1 -Action type    -Title "NeoDesk Companion" -Name "NeoDesk server" -Text "http://127.0.0.1"
#   ui.ps1 -Action clickat -Title "NeoDesk Companion" -X 0.5 -Y 582
#   ui.ps1 -Action keys    -Title "NeoDesk Companion" -Text "{TAB}{ENTER}"
#   ui.ps1 -Action text    -Title "NeoDesk Companion" -Text "abc"
# -Title is the window's exact title (-Window picks among several with it,
# 0 for the first); -Name the element's name, or a -like
# pattern with *; -Index picks among several. clickat takes a place in the
# window: below 1 a share of its width or height, else pixels from its
# top left corner. type and text send the characters themselves (Unicode
# input): of keys sent with Shift, as capitals and the colon are, the
# Flutter fields take none. Prints one line per element (dump) or what it
# did.
param(
  [Parameter(Mandatory = $true)][string]$Action,
  [Parameter(Mandatory = $true)][string]$Title,
  [string]$Name = '',
  [string]$Text = '',
  [string]$Role = '',
  [int]$Index = 0,
  [double]$X = 0.5,
  [double]$Y = 0.5,
  # Which of several windows with this title (they come in z-order)
  [int]$Window = 0
)
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Windows.Forms
Add-Type -ReferencedAssemblies Accessibility -TypeDefinition @"
using System;
using System.Collections.Generic;
using System.Runtime.InteropServices;
using System.Text;
using Accessibility;
public static class NdUi {
  [DllImport("oleacc.dll")] static extern int AccessibleObjectFromWindow(IntPtr hwnd, uint id, ref Guid iid, [MarshalAs(UnmanagedType.Interface)] out object acc);
  [DllImport("oleacc.dll")] static extern int AccessibleChildren(IAccessible parent, int start, int count, [Out] object[] children, out int obtained);
  delegate bool EnumProc(IntPtr h, IntPtr l);
  [DllImport("user32.dll")] static extern bool EnumChildWindows(IntPtr parent, EnumProc cb, IntPtr l);
  [DllImport("user32.dll")] static extern bool EnumWindows(EnumProc cb, IntPtr l);
  [DllImport("user32.dll")] static extern bool IsWindowVisible(IntPtr h);
  [DllImport("user32.dll", CharSet = CharSet.Unicode)] static extern int GetClassName(IntPtr h, StringBuilder s, int n);
  [DllImport("user32.dll", CharSet = CharSet.Unicode)] static extern int GetWindowText(IntPtr h, StringBuilder s, int n);
  [DllImport("user32.dll")] public static extern bool SetCursorPos(int x, int y);
  [DllImport("user32.dll")] public static extern void mouse_event(uint flags, uint dx, uint dy, uint data, UIntPtr extra);
  [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr window);
  [StructLayout(LayoutKind.Sequential)] struct MouseInput { public int dx, dy; public uint data, flags, time; public IntPtr extra; }
  [StructLayout(LayoutKind.Sequential)] struct KeyInput { public ushort vk, scan; public uint flags, time; public IntPtr extra; }
  [StructLayout(LayoutKind.Explicit)] struct InputUnion { [FieldOffset(0)] public MouseInput mouse; [FieldOffset(0)] public KeyInput key; }
  [StructLayout(LayoutKind.Sequential)] struct Input { public uint type; public InputUnion u; }
  [DllImport("user32.dll", SetLastError = true)] static extern uint SendInput(uint count, Input[] inputs, int size);
  public static int TypeText(string text) {
    int sent = 0;
    foreach (char ch in text) {
      var down = new Input(); down.type = 1; down.u.key.scan = ch; down.u.key.flags = 0x0004;
      var up = new Input(); up.type = 1; up.u.key.scan = ch; up.u.key.flags = 0x0004 | 0x0002;
      sent += (int)SendInput(2, new Input[] { down, up }, Marshal.SizeOf(typeof(Input)));
      System.Threading.Thread.Sleep(25);
    }
    return sent / 2;
  }
  [StructLayout(LayoutKind.Sequential)] public struct Rect { public int Left, Top, Right, Bottom; }
  [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr h, out Rect r);

  public static List<IntPtr> Windows(string title) {
    var found = new List<IntPtr>();
    EnumWindows((h, l) => {
      var sb = new StringBuilder(512);
      GetWindowText(h, sb, 512);
      if (IsWindowVisible(h) && sb.ToString() == title) found.Add(h);
      return true;
    }, IntPtr.Zero);
    return found;
  }

  public static List<string> Dump(IntPtr top) {
    var views = new List<IntPtr>();
    EnumChildWindows(top, (h, l) => {
      var sb = new StringBuilder(256);
      GetClassName(h, sb, 256);
      if (sb.ToString() == "FLUTTERVIEW") views.Add(h);
      return true;
    }, IntPtr.Zero);
    var lines = new List<string>();
    foreach (var view in views) {
      Guid iid = new Guid("618736E0-3C3D-11CF-810C-00AA00389B71");
      object acc;
      if (AccessibleObjectFromWindow(view, 0xFFFFFFFC, ref iid, out acc) == 0 && acc != null) Walk((IAccessible)acc, 0, lines);
    }
    return lines;
  }

  static void Walk(IAccessible a, int depth, List<string> lines) {
    if (depth > 60 || lines.Count > 800) return;
    string name = "", role = "", value = "";
    int x = 0, y = 0, w = 0, h = 0;
    try { name = a.get_accName(0); } catch { }
    try { role = Convert.ToString(a.get_accRole(0)); } catch { }
    try { value = a.get_accValue(0); } catch { }
    try { a.accLocation(out x, out y, out w, out h, 0); } catch { }
    lines.Add(role + "\t" + (name ?? "").Replace("\r", " ").Replace("\n", " ").Replace("\t", " ") + "\t" + x + "," + y + "," + w + "," + h + "\t" + (value ?? "").Replace("\n", " "));
    int count = 0;
    try { count = a.accChildCount; } catch { }
    if (count <= 0) return;
    var kids = new object[count];
    int got = 0;
    try { AccessibleChildren(a, 0, count, kids, out got); } catch { return; }
    for (int i = 0; i < got; i++) {
      var kid = kids[i] as IAccessible;
      if (kid != null) Walk(kid, depth + 1, lines);
    }
  }
}
"@

function Click-At([int]$px, [int]$py) {
  [NdUi]::SetCursorPos($px, $py) | Out-Null
  Start-Sleep -Milliseconds 200
  [NdUi]::mouse_event(2, 0, 0, 0, [UIntPtr]::Zero)
  Start-Sleep -Milliseconds 80
  [NdUi]::mouse_event(4, 0, 0, 0, [UIntPtr]::Zero)
}
function Send-Text([string]$t) { [System.Windows.Forms.SendKeys]::SendWait($t) }

$tops = @([NdUi]::Windows($Title))
if ($tops.Count -eq 0) { Write-Output "NOWINDOW`t$Title"; exit 3 }
if ($Window -ge $tops.Count) { Write-Output "NOWINDOW`t$Title`t$Window of $($tops.Count)"; exit 3 }
$top = $tops[$Window]
$rect = New-Object NdUi+Rect
[NdUi]::GetWindowRect($top, [ref]$rect) | Out-Null

if ($Action -eq 'clickat' -or $Action -eq 'keys' -or $Action -eq 'text') {
  [NdUi]::SetForegroundWindow($top) | Out-Null
  Start-Sleep -Milliseconds 400
  if ($Action -eq 'clickat') {
    $w = $rect.Right - $rect.Left; $h = $rect.Bottom - $rect.Top
    $px = if ($X -lt 1) { $rect.Left + [int]($w * $X) } else { $rect.Left + [int]$X }
    $py = if ($Y -lt 1) { $rect.Top + [int]($h * $Y) } else { $rect.Top + [int]$Y }
    Click-At $px $py
    Write-Output "CLICKED`tat $px,$py`twindow $($rect.Left),$($rect.Top) ${w}x${h}"
  }
  if ($Action -eq 'text') { Write-Output "TYPED`t$([NdUi]::TypeText($Text)) of $($Text.Length) characters" }
  elseif ($Text) { Start-Sleep -Milliseconds 400; Send-Text $Text; Write-Output "KEYS`t$($Text.Length) characters" }
  exit 0
}

# The first question turns the window's accessibility tree on; ask again
# until it has elements.
$lines = @()
for ($try = 0; $try -lt 8; $try++) {
  $lines = @([NdUi]::Dump($top))
  if ($lines.Count -gt 3) { break }
  Start-Sleep -Milliseconds 1500
}
if ($Action -eq 'dump') {
  Write-Output "WINDOW`t$($rect.Left),$($rect.Top),$($rect.Right - $rect.Left),$($rect.Bottom - $rect.Top)`tELEMENTS`t$($lines.Count)"
  $lines | ForEach-Object { Write-Output $_ }
  exit 0
}

$hits = @($lines | Where-Object {
    $f = $_ -split "`t"
    $box = $f[2] -split ','
    ($f[1] -like $Name) -and (-not $Role -or $f[0] -eq $Role) -and ([int]$box[2] -gt 0) -and ([int]$box[3] -gt 0)
  })
if ($hits.Count -le $Index) { Write-Output "NOELEMENT`t$Name`t$($hits.Count) of $($lines.Count)"; exit 4 }
$f = $hits[$Index] -split "`t"
$box = $f[2] -split ','
$px = [int]$box[0] + [int]([int]$box[2] / 2); $py = [int]$box[1] + [int]([int]$box[3] / 2)
[NdUi]::SetForegroundWindow($top) | Out-Null
Start-Sleep -Milliseconds 400
Click-At $px $py
Write-Output "CLICKED`t$($f[0])`t$($f[1])`tat $px,$py"
if ($Action -eq 'type') {
  Start-Sleep -Milliseconds 600
  Write-Output "TYPED`t$([NdUi]::TypeText($Text)) of $($Text.Length) characters"
}
exit 0
