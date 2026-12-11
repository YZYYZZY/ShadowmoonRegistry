# clean-driverstore.ps1
# Removes superseded display driver packages from the Windows DriverStore.
#
# MUST run as Administrator.
#
# Deliberately does NOT use /force: Windows refuses to delete any package that
# a device is still using. That refusal is the safety net -- keep it.
#
# Verified against the machine on 2026-12-11:
#   active:  Intel 31.0.101.2141 (oem46) | NVIDIA 32.0.16.1062 (oem206/oem208)
#            Todesk Virtual Display 16.44.2.509 (oem86)
#   stale:   everything listed in $Targets below

[Console]::OutputEncoding = [System.Text.Encoding]::GetEncoding(936)

$isAdmin = (New-Object Security.Principal.WindowsPrincipal(
    [Security.Principal.WindowsIdentity]::GetCurrent()
)).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)

if (-not $isAdmin) {
    Write-Host "ERROR: this script needs Administrator. Right-click -> Run as administrator." -ForegroundColor Red
    exit 1
}

$Targets = @(
    @{ Inf = "oem96.inf";  Label = "Intel 31.0.101.2140  (superseded by 2141)" },
    @{ Inf = "oem53.inf";  Label = "NVIDIA 32.0.15.7680" },
    @{ Inf = "oem104.inf"; Label = "NVIDIA 32.0.15.7700" },
    @{ Inf = "oem149.inf"; Label = "NVIDIA 32.0.15.8108" },
    @{ Inf = "oem187.inf"; Label = "NVIDIA 32.0.15.9579" },
    @{ Inf = "oem155.inf"; Label = "NVIDIA 32.0.15.9621" },
    @{ Inf = "oem204.inf"; Label = "GameViewer 15.6.5.199  (older of two)" }
)

$before = (Get-PSDrive C).Free
$ok = 0
$refused = @()

foreach ($t in $Targets) {
    Write-Host ""
    Write-Host ("--- {0}  {1}" -f $t.Inf, $t.Label) -ForegroundColor Cyan
    $out = & pnputil /delete-driver $t.Inf /uninstall 2>&1
    $out | ForEach-Object { Write-Host ("      " + $_) }
    if ($LASTEXITCODE -eq 0) { $ok++ } else { $refused += $t.Inf }
}

$after = (Get-PSDrive C).Free

Write-Host ""
Write-Host "================ SUMMARY ================"
Write-Host ("Deleted: {0} / {1}" -f $ok, $Targets.Count)
if ($refused.Count -gt 0) {
    Write-Host ("Refused (still in use, harmless): " + ($refused -join ", ")) -ForegroundColor Yellow
}
Write-Host ("Freed: {0:N2} GB    Free now: {1:N2} GB" -f (($after - $before) / 1GB), ($after / 1GB))
Write-Host ""
Write-Host "Press any key to close."
$null = $Host.UI.RawUI.ReadKey("NoEcho,IncludeKeyDown")
