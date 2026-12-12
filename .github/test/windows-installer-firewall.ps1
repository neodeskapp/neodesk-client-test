# The exact client builds are supplied by the installer job in rename-e2e.yml.
$ErrorActionPreference = 'Stop'
New-Item -ItemType Directory -Force $env:OUT | Out-Null

function Invoke-Checked([string]$File, [string[]]$Arguments) {
    $process = Start-Process -FilePath $File -ArgumentList $Arguments -PassThru
    if (-not $process.WaitForExit(240000)) {
        throw "$File did not exit within four minutes"
    }
    if ($process.ExitCode -ne 0) {
        throw "$File returned $($process.ExitCode)"
    }
}

function Assert-Rules([string]$Product, [int]$Expected, [string]$Step) {
    $output = & netsh.exe advfirewall firewall show rule name=all
    if ($LASTEXITCODE -ne 0) { throw 'netsh could not list the firewall rules' }
    $rule = [regex]::Escape("$Product Service")
    $matches = @($output | Select-String "^\s*Rule Name:\s*(?:$rule|neodesk Service)\s*$")
    $output | Set-Content (Join-Path $env:OUT "$Product-$Step.txt")
    if ($matches.Count -ne $Expected) {
        throw "$Product $Step expected $Expected firewall rules, found $($matches.Count)"
    }
    Write-Output "PASS $Product $Step ($Expected firewall rules)"
}

function Assert-Running([string]$Product) {
    (Get-Service -Name $Product).WaitForStatus('Running', [TimeSpan]::FromSeconds(30))
}

function Assert-Removed([string]$Product) {
    $until = (Get-Date).AddSeconds(30)
    while (Get-Service -Name $Product -ErrorAction SilentlyContinue) {
        if ((Get-Date) -ge $until) { throw "$Product service was not removed" }
        Start-Sleep -Milliseconds 500
    }
    if (Test-Path "HKLM:\SOFTWARE\NeoDesk\$Product") {
        throw "$Product install registry key was not removed"
    }
}

function Product-Code([string]$Product) {
    (Get-ItemProperty "HKLM:\SOFTWARE\NeoDesk\$Product" -Name MsiProductCode).MsiProductCode
}

function Invoke-Msi([string[]]$Arguments, [string]$Step) {
    $log = Join-Path $env:OUT "$Step.log"
    Invoke-Checked msiexec.exe ($Arguments + @('/qn', '/norestart', '/l*v', "`"$log`""))
}

function New-UpgradeMsi([string]$Source, [string]$Target) {
    # Give the fixture a new identity within the same upgrade family. The
    # package supports same-version major upgrades, so it removes the old MSI.
    Copy-Item $Source $Target
    $installer = New-Object -ComObject WindowsInstaller.Installer
    $db = $installer.GetType().InvokeMember('OpenDatabase', 'InvokeMethod', $null, $installer, @($Target, 1))
    try {
        $product = [Guid]::NewGuid().ToString('B').ToUpperInvariant()
        $sql = "UPDATE ``Property`` SET ``Value`` = '$product' WHERE ``Property`` = 'ProductCode'"
        $view = $db.GetType().InvokeMember('OpenView', 'InvokeMethod', $null, $db, @($sql))
        try {
            $null = $view.GetType().InvokeMember('Execute', 'InvokeMethod', $null, $view, @())
            $null = $view.GetType().InvokeMember('Close', 'InvokeMethod', $null, $view, @())
        } finally { $null = [Runtime.InteropServices.Marshal]::ReleaseComObject($view) }

        $summary = $db.GetType().InvokeMember('SummaryInformation', 'GetProperty', $null, $db, @(1))
        try {
            $package = [Guid]::NewGuid().ToString('B').ToUpperInvariant()
            $null = $summary.GetType().InvokeMember('Property', 'SetProperty', $null, $summary, @(9, $package))
            $null = $summary.GetType().InvokeMember('Persist', 'InvokeMethod', $null, $summary, @())
        } finally { $null = [Runtime.InteropServices.Marshal]::ReleaseComObject($summary) }
        $null = $db.GetType().InvokeMember('Commit', 'InvokeMethod', $null, $db, @())
    } finally {
        $null = [Runtime.InteropServices.Marshal]::ReleaseComObject($db)
        $null = [Runtime.InteropServices.Marshal]::ReleaseComObject($installer)
    }
}

foreach ($item in @(@('NeoDesk Desktop', $env:NEW_DESKTOP), @('NeoDesk Companion', $env:NEW_COMPANION))) {
    $product, $artifacts = $item
    $msi = (Get-ChildItem $artifacts -Filter 'neodesk-*.msi' -Recurse -File | Select-Object -First 1).FullName
    $exe = (Get-ChildItem $artifacts -Filter 'neodesk-*.exe' -Recurse -File | Select-Object -First 1).FullName
    $installed = Join-Path $env:ProgramFiles "$product\neodesk.exe"

    Invoke-Msi @('/i', "`"$msi`"", 'FIREWALLRULES=0') "$product-msi-opt-out"
    Assert-Running $product
    Assert-Rules $product 0 'msi-opt-out'
    $oldCode = Product-Code $product

    $upgrade = Join-Path $env:RUNNER_TEMP "$product upgrade.msi"
    New-UpgradeMsi $msi $upgrade
    Invoke-Msi @('/i', "`"$upgrade`"") "$product-msi-upgrade"
    Assert-Running $product
    $newCode = Product-Code $product
    if ($newCode -eq $oldCode) { throw "$product did not perform a major upgrade" }
    Assert-Rules $product 0 'msi-upgrade'
    Invoke-Msi @('/x', $newCode) "$product-msi-remove-opt-out"
    Assert-Removed $product

    Invoke-Msi @('/i', "`"$msi`"") "$product-msi-default"
    Assert-Running $product
    Assert-Rules $product 2 'msi-default'
    Invoke-Msi @('/x', (Product-Code $product)) "$product-msi-remove-default"
    Assert-Removed $product
    Assert-Rules $product 0 'msi-removed'

    Invoke-Checked $exe @('--silent-install', 'FIREWALLRULES=0')
    Assert-Running $product
    Assert-Rules $product 0 'exe-opt-out'
    Invoke-Checked $exe @('--silent-install')
    Assert-Running $product
    Assert-Rules $product 0 'exe-reinstall'
    Invoke-Checked $installed @('--uninstall')
    Assert-Removed $product

    Invoke-Checked $exe @('--silent-install')
    Assert-Running $product
    Assert-Rules $product 2 'exe-default'
    Invoke-Checked $installed @('--uninstall')
    Assert-Removed $product
    Assert-Rules $product 0 'exe-removed'
}

$product = 'NeoDesk Headless'
$installer = (Get-ChildItem $env:NEW_HEADLESS -Filter install.ps1 -Recurse -File | Select-Object -First 1).FullName
$command = @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', "`"$installer`"")
Invoke-Checked powershell.exe ($command + @('-FirewallRules', '0'))
Assert-Running $product
Assert-Rules $product 0 'opt-out'
Invoke-Checked powershell.exe $command
Assert-Running $product
Assert-Rules $product 0 'update'
Invoke-Checked powershell.exe ($command + '-Uninstall')
Assert-Removed $product

Invoke-Checked powershell.exe $command
Assert-Running $product
Assert-Rules $product 0 'default'
Invoke-Checked powershell.exe ($command + @('-FirewallRules', '1'))
Assert-Rules $product 2 'opt-in'
Invoke-Checked powershell.exe $command
Assert-Rules $product 2 'update-opt-in'
Invoke-Checked powershell.exe ($command + '-Uninstall')
Assert-Removed $product
Assert-Rules $product 0 'removed'
