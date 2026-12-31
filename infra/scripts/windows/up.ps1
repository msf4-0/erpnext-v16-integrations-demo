<#
.SYNOPSIS
    up.ps1 - FORWARDER to the unified installer.

.DESCRIPTION
    The bring-up implementation now lives in infra\installer\ (Python, stdlib
    only) and is driven by .\install.ps1. This forwarder keeps the documented
    Windows command working:

      1. .\install.ps1 full     - build + create + start + seed + install
      2. scheduler-up.ps1       - planner bring-up (token, demo data, verify)
      3. .\setup.ps1            - convergence (tokens, ngrok, Node-RED flow,
                                  demo seeders)

    The legacy 1036-line implementation is preserved at
    archive\legacy-up.ps1 for reference.

    For subset installs or other options use the installer directly:
      .\install.ps1 --help
      .\install.ps1 plan <bundle>
      .\install.ps1 <bundle> [--apps ...] [--no-app ...]

.EXAMPLE
    .\up.ps1
    .\up.ps1 -SkipScheduler
    .\up.ps1 -SkipProvision -SkipInstall
#>

param(
    [switch]$Fresh,
    [switch]$SkipProvision,
    [switch]$SkipInstall,
    [switch]$SkipScheduler,
    [switch]$Help
)

$ErrorActionPreference = 'Stop'

if ($Help) {
    Get-Help $PSCommandPath -Detailed
    exit 0
}

$hostExe = (Get-Process -Id $PID).Path
$installer = Join-Path $PSScriptRoot '..\..\install.ps1'
$installer = [System.IO.Path]::GetFullPath($installer)
$setup = Join-Path $PSScriptRoot 'setup.ps1'
$schedulerUp = Join-Path $PSScriptRoot 'scheduler-up.ps1'

# -Fresh wipes the volumes before rebuilding (same semantics as the legacy
# script: delete db_data + bench_sites, then install from zero).
if ($Fresh) {
    Write-Host '== up.ps1: -Fresh -> wiping the stack and its volumes ==' -ForegroundColor Yellow
    & $hostExe -NoProfile -ExecutionPolicy Bypass -File $installer down --volumes --yes
    if ($LASTEXITCODE -ne 0) {
        Write-Host "  FAIL  volume wipe failed (exit $LASTEXITCODE)" -ForegroundColor Red
        exit $LASTEXITCODE
    }
}

$installArgs = @('full')
if ($SkipProvision) { $installArgs += '--skip-provision' }
if ($SkipInstall)   { $installArgs += '--skip-apps' }

Write-Host '== up.ps1: delegating bring-up to the unified installer ==' -ForegroundColor Cyan
& $hostExe -NoProfile -ExecutionPolicy Bypass -File $installer @installArgs
if ($LASTEXITCODE -ne 0) {
    Write-Host "  FAIL  install.ps1 exited $LASTEXITCODE" -ForegroundColor Red
    exit $LASTEXITCODE
}

# The planner is a standalone service: scheduler-up.ps1 owns its token, demo
# manufacturing data and verification. -SkipBuild because the installer just
# built the scheduler image as part of the stack rebuild.
if (-not $SkipScheduler) {
    Write-Host '== up.ps1: production planner (scheduler service) ==' -ForegroundColor Cyan
    try {
        & $schedulerUp -SkipBuild
        if ($LASTEXITCODE -ne 0) {
            Write-Host '  WARN  the planner did not verify - review the output above' -ForegroundColor Yellow
        }
    } catch {
        Write-Host "  WARN  planner bring-up failed: $($_.Exception.Message)" -ForegroundColor Yellow
    }
} else {
    Write-Host '== up.ps1: planner skipped (-SkipScheduler) ==' -ForegroundColor Cyan
}

# Hand over to the convergence pass (identical to the legacy behaviour).
& $hostExe -NoProfile -ExecutionPolicy Bypass -File $setup
exit $LASTEXITCODE