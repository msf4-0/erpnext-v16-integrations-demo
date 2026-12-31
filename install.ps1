<#
.SYNOPSIS
    Thin Windows edge for the unified comp_demo installer.

.DESCRIPTION
    ALL install logic lives in infra\installer\ (Python, stdlib only). This
    file only finds a working Python >= 3.9 and execs the engine with the
    same arguments, so `.\install.ps1`, `.\install.ps1 full`,
    `.\install.ps1 plan commerce --dry-run` behave identically to
    ./install.sh on Linux.

    The Windows compose quirk (`up -d` hangs on Docker Desktop) is handled
    inside the engine (infra/installer/docker.py), not here.

.EXAMPLE
    .\install.ps1                # full installation (default bundle)
    .\install.ps1 plan barcode   # show what a barcode install would do
    .\install.ps1 base --apps shopify
#>

$ErrorActionPreference = 'Stop'

$rootDir = $PSScriptRoot
$engine = Join-Path $rootDir 'infra\installer\main.py'

if (-not (Test-Path -LiteralPath $engine)) {
    Write-Host "  FAIL  $engine is missing." -ForegroundColor Red
    exit 2
}

# Probe by EXECUTING: the Microsoft Store python3 alias can sit on PATH but
# fail when run. Require 3.9+ like the Linux edge and up-linux.sh.
$python = $null
foreach ($candidate in @('python', 'python3', 'py')) {
    $cmd = Get-Command $candidate -ErrorAction SilentlyContinue
    if (-not $cmd) { continue }
    & $candidate -c 'import sys; raise SystemExit(0 if sys.version_info[:2] >= (3, 9) else 1)' *> $null
    if ($LASTEXITCODE -eq 0) { $python = $candidate; break }
}
if (-not $python) {
    Write-Host "  FAIL  a working Python 3.9+ is required (it runs infra\installer)." -ForegroundColor Red
    Write-Host "        Install Python from https://python.org and re-run." -ForegroundColor Red
    exit 1
}

& $python $engine @args
exit $LASTEXITCODE