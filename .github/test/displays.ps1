# Screens of this session for the resource rule parts of console_e2e.py
# (neodeskapp/neodesk#707): list them as JSON, give one a size of its own
# (saved, as a person would), add virtual screens, and make a disc image.
$ErrorActionPreference = 'Stop'
Add-Type -TypeDefinition @'
using System; using System.Collections.Generic; using System.Runtime.InteropServices;
public static class NdScreens {
  [StructLayout(LayoutKind.Sequential, CharSet=CharSet.Unicode)] public struct DEVMODE { [MarshalAs(UnmanagedType.ByValTStr, SizeConst=32)] public string dmDeviceName; public short dmSpecVersion, dmDriverVersion, dmSize, dmDriverExtra; public int dmFields, dmPositionX, dmPositionY, dmDisplayOrientation, dmDisplayFixedOutput; public short dmColor, dmDuplex, dmYResolution, dmTTOption, dmCollate; [MarshalAs(UnmanagedType.ByValTStr, SizeConst=32)] public string dmFormName; public short dmLogPixels; public int dmBitsPerPel, dmPelsWidth, dmPelsHeight, dmDisplayFlags, dmDisplayFrequency, dmICMMethod, dmICMIntent, dmMediaType, dmDitherType, dmReserved1, dmReserved2, dmPanningWidth, dmPanningHeight; }
  [StructLayout(LayoutKind.Sequential, CharSet=CharSet.Unicode)] public struct DISPLAY_DEVICE { public int cb; [MarshalAs(UnmanagedType.ByValTStr, SizeConst=32)] public string DeviceName; [MarshalAs(UnmanagedType.ByValTStr, SizeConst=128)] public string DeviceString; public int StateFlags; [MarshalAs(UnmanagedType.ByValTStr, SizeConst=128)] public string DeviceID; [MarshalAs(UnmanagedType.ByValTStr, SizeConst=128)] public string DeviceKey; }
  [DllImport("user32.dll", CharSet=CharSet.Unicode)] static extern bool EnumDisplayDevices(string dev, int i, ref DISPLAY_DEVICE dd, int flags);
  [DllImport("user32.dll", CharSet=CharSet.Unicode)] static extern bool EnumDisplaySettings(string dev, int mode, ref DEVMODE dm);
  [DllImport("user32.dll", CharSet=CharSet.Unicode)] static extern int ChangeDisplaySettingsEx(string dev, ref DEVMODE dm, IntPtr hwnd, int flags, IntPtr lparam);
  public class Screen { public string Name, Kind; public bool On; public int Width, Height, X, Y; public List<string> Sizes = new List<string>(); }
  public static List<Screen> List() {
    var list = new List<Screen>();
    for (int i = 0; ; i++) {
      var dd = new DISPLAY_DEVICE(); dd.cb = Marshal.SizeOf(dd);
      if (!EnumDisplayDevices(null, i, ref dd, 0)) break;
      var s = new Screen { Name = dd.DeviceName, Kind = dd.DeviceString, On = (dd.StateFlags & 1) != 0 };
      var dm = new DEVMODE(); dm.dmSize = (short)Marshal.SizeOf(dm);
      if (s.On && EnumDisplaySettings(dd.DeviceName, -1, ref dm)) { s.Width = dm.dmPelsWidth; s.Height = dm.dmPelsHeight; s.X = dm.dmPositionX; s.Y = dm.dmPositionY; }
      for (int m = 0; s.On; m++) { var mm = new DEVMODE(); mm.dmSize = (short)Marshal.SizeOf(mm); if (!EnumDisplaySettings(dd.DeviceName, m, ref mm)) break; var t = mm.dmPelsWidth + "x" + mm.dmPelsHeight; if (!s.Sizes.Contains(t)) s.Sizes.Add(t); }
      list.Add(s);
    }
    return list;
  }
  // 1: CDS_UPDATEREGISTRY, the person's own setting
  public static int Set(string name, int w, int h) {
    var dm = new DEVMODE(); dm.dmSize = (short)Marshal.SizeOf(dm);
    if (!EnumDisplaySettings(name, -1, ref dm)) return -100;
    dm.dmPelsWidth = w; dm.dmPelsHeight = h; dm.dmFields = 0x80000 | 0x100000;
    return ChangeDisplaySettingsEx(name, ref dm, IntPtr.Zero, 1, IntPtr.Zero);
  }
}
'@

function Get-NdScreens { [NdScreens]::List() | Where-Object { $_.On -or $_.Kind -like '*Virtual*' } | ConvertTo-Json -Depth 3 -Compress }

function Set-NdScreen($Name, [int]$Width, [int]$Height) { [NdScreens]::Set($Name, $Width, $Height) }

# Virtual screens through the driver the NeoDesk builds ship (Amyuni
# usbmmidd, from the mirror flutter-build.yml downloads). Install before
# the job points github.com at the stand-in.
function Install-NdVirtualScreenDriver {
  $dir = Join-Path $env:RUNNER_TEMP 'usbmmidd'
  if (Test-Path "$dir\usbmmidd_v2\deviceinstaller64.exe") { return 'installed already' }
  Invoke-WebRequest -UseBasicParsing https://github.com/rustdesk-org/rdev/releases/download/usbmmidd_v2/usbmmidd_v2.zip -OutFile "$dir.zip"
  Expand-Archive "$dir.zip" -DestinationPath $dir -Force
  Push-Location "$dir\usbmmidd_v2"; .\deviceinstaller64.exe install usbmmidd.inf usbmmidd | Out-Null; Pop-Location
  Start-Sleep 5
  'installed'
}

function Add-NdVirtualScreens([int]$Count) {
  $dir = Join-Path $env:RUNNER_TEMP 'usbmmidd'
  Install-NdVirtualScreenDriver | Out-Null
  Push-Location "$dir\usbmmidd_v2"
  for ($i = 0; $i -lt $Count; $i++) { .\deviceinstaller64.exe enableidd 1 | Out-Null; Start-Sleep 4 }
  Pop-Location
}

# An ISO with this volume name, made with IMAPI2
function New-NdDiscImage($Path, $Label) {
  $fs = New-Object -ComObject IMAPI2FS.MsftFileSystemImage
  $fs.VolumeName = $Label; $fs.FileSystemsToCreate = 3
  $src = Join-Path $env:RUNNER_TEMP "iso-$Label"
  New-Item -ItemType Directory -Force $src | Out-Null; 'NeoDesk e2e' | Set-Content "$src\readme.txt"
  $fs.Root.AddTree($src, $false)
  $image = $fs.CreateResultImage()
  if (-not ('NdIso' -as [type])) {
    Add-Type -TypeDefinition @'
using System; using System.IO; using System.Runtime.InteropServices; using System.Runtime.InteropServices.ComTypes;
public static class NdIso { public static void Save(object stream, string path) { var s = (IStream)stream; using (var f = File.Create(path)) { var buf = new byte[65536]; IntPtr read = Marshal.AllocHGlobal(4); try { while (true) { s.Read(buf, buf.Length, read); int n = Marshal.ReadInt32(read); if (n <= 0) break; f.Write(buf, 0, n); } } finally { Marshal.FreeHGlobal(read); } } } }
'@
  }
  [NdIso]::Save($image.ImageStream, $Path)
}
