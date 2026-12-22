
param(
    [switch]$ConfirmGuestTemplate
)

$ErrorActionPreference = "Stop"

if (-not $ConfirmGuestTemplate) {
    throw "Guest template confirmation required."
}

$identity = [Security.Principal.WindowsIdentity]::GetCurrent()

$principal = New-Object Security.Principal.WindowsPrincipal(
    $identity
)

if (-not $principal.IsInRole(
    [Security.Principal.WindowsBuiltInRole]::Administrator
)) {
    throw "Administrator privileges required."
}

$computer = Get-CimInstance Win32_ComputerSystem

$hardware = "$($computer.Manufacturer) $($computer.Model)"

if ($hardware -notmatch "QEMU|KVM") {
    throw "QEMU/KVM guest required."
}

if ($computer.PartOfDomain) {
    throw "Domain-joined templates are not supported."
}

$sysprep = Join-Path `
    $env:WINDIR `
    "System32\Sysprep\Sysprep.exe"

if (-not (Test-Path $sysprep)) {
    throw "Sysprep executable not found."
}

Write-Host "===== SECURING WINDOWS TEMPLATE ====="

$guestAccount = Get-LocalUser | Where-Object {
    $_.SID.Value -match "-501$"
}

if ($guestAccount) {
    Disable-LocalUser -InputObject $guestAccount
}

$winlogon = "HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion\Winlogon"

Set-ItemProperty `
    -Path $winlogon `
    -Name "AutoAdminLogon" `
    -Value "0"

Remove-ItemProperty `
    -Path $winlogon `
    -Name "DefaultPassword" `
    -ErrorAction SilentlyContinue

Write-Host "PASS: Automatic login disabled"
Write-Host "PASS: Guest account disabled if present"

Write-Host "===== STARTING SYSPREP ====="

$process = Start-Process `
    -FilePath $sysprep `
    -ArgumentList @(
        "/generalize",
        "/oobe",
        "/shutdown",
        "/quiet"
    ) `
    -Wait `
    -PassThru

if ($process.ExitCode -ne 0) {
    throw "Sysprep failed with exit code $($process.ExitCode)"
}

Write-Host "Sysprep completed."
