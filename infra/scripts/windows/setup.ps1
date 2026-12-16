<#
.SYNOPSIS
    Consistent, repeatable setup for the ERPNext comp_demo build.

.DESCRIPTION
    `up.ps1` builds the stack from zero (25-35 min) and is correct for a blank
    machine. This script is the *converge* step you run on every subsequent
    session: it makes an existing (or half-broken) stack match the configuration
    in .env, and proves it. Safe to run any number of times.

    It is also self-sufficient for a site that exists but was never populated:
    an empty sites volume is seeded from seed/, and any app that is missing from
    the site is installed with ops/scripts/install-all-apps.sh. Before P9 a
    converged site could therefore look exactly like plain ERPNext, with
    sites/apps.txt listing apps the database had never heard of.

    What it reconciles, in order:
      1. preflight  - docker engine, python, compose file, project files
      2. .env       - absolute paths and stale secrets self-heal to this folder
                      (the folder gets renamed; hard-coded paths do not)
      3. containers - created + started (never `compose up`, which hangs here)
      4. bench      - site present (seeded from seed/ when the volume is
                      empty), /home/frappe/logs present
      5. apps       - every app in ops/scripts/install-all-apps.sh is
                      installed on the site; missing ones are installed
      5. ERPNext    - Administrator API token validated; rotated if it 401s
      6. Shopify    - 24 h Admin API token minted from client credentials
      7. Node-RED   - flows.json rebuilt with live tokens, container remounted
                      when its bind mount points at a stale path
      8. tunnel     - ngrok up, public URL read back from the agent API
      9. webhooks   - the three ERPNext Webhooks pointed at that URL + enabled
     10. verify     - HTTP checks local and through the tunnel; non-zero exit
                      if anything is still wrong

    Exit codes: 0 = all checks pass, 1 = something is still broken.

.PARAMETER VerifyOnly
    Change nothing. Report the state of every component.

.PARAMETER Full
    Rebuild everything from zero first by delegating to .\install.ps1 (the
    unified installer), then converge. Takes 25-35 minutes.

.PARAMETER Wipe
    Destructive; only with -Full. Calls `.\install.ps1 down --volumes --yes`,
    which deletes the volumes - including `db_data`, which holds the site
    database. This is the only way to get a clean slate; a plain stop/start
    keeps the data.

.PARAMETER SkipShopify
    Do not mint a new Shopify token (leave .env and the flow unchanged).

.PARAMETER ForceFlow
    Rebuild and redeploy the Node-RED flow even if it looks healthy.

.PARAMETER Planner
    After a successful converge, launch the `erpnext-planner` opencode agent so it
    interviews you and designs custom doctypes. Without this flag the script asks
    interactively (y/N) at the end instead.

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File .\setup.ps1
    # the everyday command: converge + verify, ~2-4 min

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File .\setup.ps1 -VerifyOnly
    # read-only health report, ~30 s

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File .\setup.ps1 -Full
    # clean machine or after `docker compose down`: full rebuild, then verify
#>
[CmdletBinding()]
param(
    [switch]$VerifyOnly,
    [switch]$Full,
    [switch]$Wipe,
    [switch]$SkipShopify,
    [switch]$ForceFlow,
    [switch]$Planner,
    [switch]$NonInteractive,
    [switch]$SkipTunnel
)

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'

# ---------------------------------------------------------------------------
# paths / identity
# ---------------------------------------------------------------------------
$DemoDir    = Split-Path -Parent (Split-Path -Parent (Split-Path -Parent $PSScriptRoot))
$OpsDir     = Join-Path $DemoDir 'ops'
$FlowDir    = Join-Path $DemoDir 'integrations\node-red'
$EnvPath    = Join-Path $DemoDir '.env'
$VersionsPath = Join-Path $DemoDir 'versions.env'
$EnvValidator = Join-Path $DemoDir 'ops/scripts/validate-env.py'
$ComposeFile = Join-Path $DemoDir 'compose\full.yml'
$FlowPath   = Join-Path $FlowDir 'flows.json'
$FlowSrc    = Join-Path $FlowDir 'source-flow.json'
$Builder    = Join-Path $FlowDir 'build-flows.py'
$FlowCheck  = Join-Path $OpsDir 'scripts\check-flow.py'
$WhScript   = Join-Path $OpsDir 'scripts\fix-wire-webhooks.sh'
$Project    = 'comp_demo'
$BenchName  = "$Project-bench-1"
$NodeRedName = "$Project-node-red-1"
$MandatoryServices = @('db', 'redis-cache', 'redis-queue', 'bench', 'node-red')

$script:Issues = New-Object System.Collections.Generic.List[string]
$script:Fixed = New-Object System.Collections.Generic.List[string]
$script:Optional = New-Object System.Collections.Generic.List[string]

# ---------------------------------------------------------------------------
# output helpers
# ---------------------------------------------------------------------------
function Write-Step([string]$m) {
    Write-Host ''
    Write-Host ('=' * 74) -ForegroundColor DarkCyan
    Write-Host "  $m" -ForegroundColor Cyan
    Write-Host ('=' * 74) -ForegroundColor DarkCyan
}
function Write-Ok([string]$m)   { Write-Host "  OK    $m" -ForegroundColor Green }
function Write-Info([string]$m) { Write-Host "  ...   $m" }
function Write-Change([string]$m) {
    Write-Host "  FIXED $m" -ForegroundColor Yellow
    $script:Fixed.Add($m)
}
function Write-Warn([string]$m) { Write-Host "  WARN  $m" -ForegroundColor Yellow }
function Write-Fail([string]$m) {
    Write-Host "  FAIL  $m" -ForegroundColor Red
    $script:Issues.Add($m)
}
# An optional-integration problem: reported, but it must not fail the run.
function Write-Skip([string]$m) {
    Write-Host "  SKIP  $m" -ForegroundColor DarkGray
    $script:Optional.Add($m)
}

# ---------------------------------------------------------------------------
# native / docker helpers
# ---------------------------------------------------------------------------
function Invoke-Native {
    param([string]$Exe, [string[]]$Arguments, [switch]$Capture)
    # Native tools write progress to stderr; with $ErrorActionPreference='Stop'
    # PowerShell 5.1 promotes those lines to terminating errors. Relax locally.
    $previous = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        $raw = & $Exe @Arguments 2>&1
        $code = $LASTEXITCODE
    } finally {
        $ErrorActionPreference = $previous
    }
    $lines = @(foreach ($item in $raw) {
        if ($item -is [System.Management.Automation.ErrorRecord]) { $item.Exception.Message }
        else { "$item" }
    })
    if ($Capture) { return [pscustomobject]@{ Output = ($lines -join "`n"); Code = $code } }
    $lines | ForEach-Object { Write-Host "  $_" }
    return $code
}
function Invoke-Docker {
    param([string[]]$Arguments, [switch]$Capture)
    Invoke-Native -Exe 'docker' -Arguments $Arguments -Capture:$Capture
}

# `docker compose up` hangs on this host (Docker Desktop agent hooks), so the
# project uses the standalone compose binary + create/start. Mirror up.ps1.
$script:ComposeExe = (Get-Command docker-compose -ErrorAction SilentlyContinue).Source
if ($script:ComposeExe) { $script:ComposeArgs = @('-p', $Project, '--env-file', $EnvPath, '--env-file', $VersionsPath, '-f', $ComposeFile) }
else { $script:ComposeExe = 'docker'; $script:ComposeArgs = @('compose', '-p', $Project, '--env-file', $EnvPath, '--env-file', $VersionsPath, '-f', $ComposeFile) }

function Invoke-Compose {
    param([string[]]$Arguments, [switch]$Capture)
    Invoke-Native -Exe $script:ComposeExe -Arguments ($script:ComposeArgs + $Arguments) -Capture:$Capture
}
function Invoke-Bench {
    param([string]$Command, [switch]$Capture)
    Invoke-Docker -Arguments @('exec', '-u', 'frappe', $BenchName, 'bash', '-lc', "$Command < /dev/null") -Capture:$Capture
}
function Invoke-BenchRoot {
    param([string]$Command, [switch]$Capture)
    Invoke-Docker -Arguments @('exec', '-u', 'root', $BenchName, 'bash', '-lc', "$Command < /dev/null") -Capture:$Capture
}

# ---------------------------------------------------------------------------
# .env helpers (BOM-safe: Windows PowerShell's UTF8 encoder adds a BOM, and
# docker compose then fails to parse the FIRST variable in the file)
# ---------------------------------------------------------------------------
function Read-EnvFile([string]$Path) {
    $table = @{}
    if (-not (Test-Path $Path)) { return $table }
    foreach ($line in Get-Content -LiteralPath $Path) {
        if ($line -match '^\s*#' -or $line -match '^\s*$') { continue }
        if ($line -match '^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*?)\s*$') { $table[$Matches[1]] = $Matches[2] }
    }
    return $table
}
function Set-EnvValue([string]$Path, [string]$Key, [string]$Value) {
    $lines = [System.Collections.Generic.List[string]](@(Get-Content -LiteralPath $Path))
    $found = $false
    for ($i = 0; $i -lt $lines.Count; $i++) {
        if ($lines[$i] -match "^\s*$([regex]::Escape($Key))\s*=") {
            if ($lines[$i] -ceq "$Key=$Value") { return $false }   # no change
            $lines[$i] = "$Key=$Value"; $found = $true; break
        }
    }
    if (-not $found) { $lines.Add("$Key=$Value") }
    $utf8 = New-Object System.Text.UTF8Encoding($false)
    [System.IO.File]::WriteAllLines($Path, $lines, $utf8)
    return $true
}

function Test-PlaceholderValue([string]$Value) {
    if ([string]::IsNullOrWhiteSpace($Value)) { return $true }
    $v = $Value.Trim()
    if ($v -eq '__FILL_ME__' -or $v -ieq 'changeme' -or $v -ieq 'change-me') { return $true }
    if ($v -match '^x+$' -or $v -match '^your[-_ ]?') { return $true }
    return $false
}

function Prompt-ShopifyCredentials([hashtable]$cfg, [string]$EnvPath) {
    if ($NonInteractive) {
        Write-Skip 'Shopify not configured (-NonInteractive) - fill SHOPIFY_* in .env later and rerun setup.ps1'
        return
    }

    # A fresh clone has no .env (git-ignored) and placeholder Shopify values in
    # .env.example. Collect what is missing so a new user never needs the
    # original author's secrets. Every answer is optional (Enter keeps the
    # current value) and is persisted to .env immediately.
    $store = $cfg['SHOPIFY_STORE']
    if (Test-PlaceholderValue $store) {
        Write-Host ''
        $store = Read-Host 'Shopify store host (e.g. your-store.myshopify.com)'
        if ($store) { Set-EnvValue $EnvPath 'SHOPIFY_STORE' $store | Out-Null; Write-Change 'SHOPIFY_STORE set' }
    }

    $clientId     = $cfg['SHOPIFY_CLIENT_ID']
    $clientSecret = $cfg['SHOPIFY_CLIENT_SECRET']
    $accessToken  = $cfg['SHOPIFY_ACCESS_TOKEN']
    $haveClient   = (-not (Test-PlaceholderValue $clientId)) -and (-not (Test-PlaceholderValue $clientSecret))
    $haveToken    = -not (Test-PlaceholderValue $accessToken)

    if (-not $haveClient -and -not $haveToken) {
        Write-Host ''
        Write-Warn 'Shopify is not configured. Provide client credentials (recommended - setup.ps1 then mints a fresh 24 h Admin API token) or a ready access token.'
        $mode = Read-Host 'Enter 1 for client credentials, 2 for a ready access token'
        if ($mode -eq '2') {
            $accessToken = Read-Host 'Shopify Admin API access token (shpat_...)'
            if ($accessToken) { Set-EnvValue $EnvPath 'SHOPIFY_ACCESS_TOKEN' $accessToken | Out-Null; Write-Change 'SHOPIFY_ACCESS_TOKEN set' }
        } else {
            if (Test-PlaceholderValue $clientId) {
                $clientId = Read-Host 'Shopify client ID (shpca_...)'
                if ($clientId) { Set-EnvValue $EnvPath 'SHOPIFY_CLIENT_ID' $clientId | Out-Null; Write-Change 'SHOPIFY_CLIENT_ID set' }
            }
            if (Test-PlaceholderValue $clientSecret) {
                $clientSecret = Read-Host 'Shopify client secret (shpss_...)'
                if ($clientSecret) { Set-EnvValue $EnvPath 'SHOPIFY_CLIENT_SECRET' $clientSecret | Out-Null; Write-Change 'SHOPIFY_CLIENT_SECRET set' }
            }
        }
    }
}

# ---------------------------------------------------------------------------
# HTTP helpers
# ---------------------------------------------------------------------------
function Test-ApiToken([string]$Token) {
    if (-not $Token) { return $false }
    try {
        $r = Invoke-RestMethod -Uri 'http://localhost:8000/api/method/frappe.auth.get_logged_user' `
            -Headers @{ Authorization = "token $Token" } -TimeoutSec 20
        return [bool]$r.message
    } catch { return $false }
}
function Test-ShopifyToken([string]$Token, [string]$Store, [string]$Version) {
    # A cheap authenticated GET: 200 means the 24 h token is still alive.
    if (-not $Token) { return $false }
    try {
        $null = Invoke-RestMethod -Uri "https://$Store/admin/api/$Version/shop.json" `
            -Headers @{ 'X-Shopify-Access-Token' = $Token } -TimeoutSec 30
        return $true
    } catch { return $false }
}
function Get-HttpStatus([string]$Url, [string]$Method = 'GET', [string]$Body = $null, [hashtable]$Headers = @{}) {
    try {
        $p = @{ Uri = $Url; UseBasicParsing = $true; TimeoutSec = 25; Method = $Method; Headers = $Headers }
        if ($Body) { $p.Body = $Body; $p.ContentType = 'application/json' }
        return [int](Invoke-WebRequest @p).StatusCode
    } catch {
        if ($_.Exception.Response) { return [int]$_.Exception.Response.StatusCode }
        return 0
    }
}

# ---------------------------------------------------------------------------
# HTTP helpers (cont.): Invoke-Api wraps Invoke-RestMethod so callers never
# throw on 4xx/5xx; it returns { Ok, Status, Data, Error } like the sibling
# shopify-setup script's helper. Step 5b relies on it.
# ---------------------------------------------------------------------------
function Invoke-Api {
    param(
        [string]$Method = 'GET',
        [string]$Uri,
        $Body,
        [hashtable]$Headers = @{},
        [string]$ContentType,
        [int]$TimeoutSec = 45
    )
    $p = @{ Method = $Method; Uri = $Uri; TimeoutSec = $TimeoutSec; ErrorAction = 'Stop' }
    if ($null -ne $Body) { $p['Body'] = $Body }
    if ($Headers) { $p['Headers'] = $Headers }
    if ($ContentType) { $p['ContentType'] = $ContentType }
    try {
        $data = Invoke-RestMethod @p
        return [pscustomobject]@{ Ok = $true; Status = 200; Data = $data; Error = $null }
    } catch {
        $status = 0
        try { if ($_.Exception.Response) { $status = [int]$_.Exception.Response.StatusCode } } catch { $status = 0 }
        return [pscustomobject]@{ Ok = $false; Status = $status; Data = $null; Error = $_.Exception.Message }
    }
}

# ---------------------------------------------------------------------------
# 0. bootstrap .env (a fresh clone has no .env - it is git-ignored)
# ---------------------------------------------------------------------------
if (-not $VerifyOnly -and -not (Test-Path $EnvPath)) {
    $example = Join-Path $DemoDir '.env.example'
    if (Test-Path $example) {
        Copy-Item $example $EnvPath -Force
        Write-Change '.env created from .env.example (Shopify credentials are prompted next)'
    } else {
        New-Item -ItemType File -Path $EnvPath -Force | Out-Null
        Write-Warn 'no .env.example found - created an empty .env'
    }
}

# ---------------------------------------------------------------------------
# 1. preflight
# ---------------------------------------------------------------------------
Write-Step '1/10  preflight'

foreach ($f in @($ComposeFile, $EnvPath, $VersionsPath, $EnvValidator, $Builder, $FlowSrc, $FlowCheck, $WhScript)) {
    if (-not (Test-Path $f)) { Write-Fail "missing required file: $f" }
}
if ($script:Issues.Count -gt 0) { throw "preflight failed (see above)" }

$dockerVer = (Invoke-Docker -Arguments @('version', '--format', '{{.Server.Version}}') -Capture)
if ($dockerVer.Code -ne 0) { throw 'Docker engine is not reachable - start Docker Desktop first' }
Write-Ok "docker engine $($dockerVer.Output.Trim())"

$py = (Get-Command python -ErrorAction SilentlyContinue)
if (-not $py) { $py = (Get-Command python3 -ErrorAction SilentlyContinue) }
if (-not $py) { Write-Skip 'python not found - the Node-RED flow will not be rebuilt (the mounted flow keeps running)' }
if ($py) { Write-Ok "python $((& $py.Source --version 2>&1) -replace 'Python ','')" }

$cfg = Read-EnvFile $EnvPath
if (-not (Test-Path $VersionsPath)) { throw "version pin file not found: $VersionsPath" }
$policy = Invoke-Native -Exe $py.Source -Arguments @($EnvValidator, '--env-file', $EnvPath) -Capture
Write-Host $policy.Output
if ($policy.Code -ne 0) { throw 'environment policy refused startup' }
Write-Ok "project $DemoDir"

# ---------------------------------------------------------------------------
# 2. .env self-heal
# ---------------------------------------------------------------------------
Write-Step '2/10  .env paths and secrets'

# Absolute paths in .env break the moment the folder is renamed. Rewrite them
# to this checkout every run, so a renamed/moved build converges silently.
$wantedPaths = @{
    'FLOWS_PATH'           = ($FlowPath -replace '\\', '/')
    'NODE_RED_SOURCE_FLOW' = $FlowSrc
}
foreach ($k in $wantedPaths.Keys) {
    if ($VerifyOnly) {
        if ($cfg[$k] -ne $wantedPaths[$k]) { Write-Fail "$k points at '$($cfg[$k])' (expected $($wantedPaths[$k]))" }
        else { Write-Ok "$k correct" }
    } elseif (Set-EnvValue $EnvPath $k $wantedPaths[$k]) {
        Write-Change "$k -> $($wantedPaths[$k])"
    } else {
        Write-Ok "$k correct"
    }
}

# same for the planner-integration env file
$PlannerEnv = Join-Path $OpsDir '.env.fix'
if (Test-Path $PlannerEnv) {
    $pe = Read-EnvFile $PlannerEnv
    if ($pe['COMPOSE_PROJECT_NAME'] -and $pe['COMPOSE_PROJECT_NAME'] -ne $Project) {
        if (-not $VerifyOnly) { Set-EnvValue $PlannerEnv 'COMPOSE_PROJECT_NAME' $Project | Out-Null; Write-Change ".env.fix COMPOSE_PROJECT_NAME -> $Project" }
    }
    if ($pe['NODE_RED_SOURCE_FLOW'] -and -not (Test-Path $pe['NODE_RED_SOURCE_FLOW'])) {
        if (-not $VerifyOnly) { Set-EnvValue $PlannerEnv 'NODE_RED_SOURCE_FLOW' $FlowSrc | Out-Null; Write-Change '.env.fix NODE_RED_SOURCE_FLOW -> this build' }
    }
}

$cfg = Read-EnvFile $EnvPath

# Collect any missing Shopify credentials interactively (fresh clone / fresh .env).
if (-not $VerifyOnly) {
    Prompt-ShopifyCredentials -cfg $cfg -EnvPath $EnvPath
    $cfg = Read-EnvFile $EnvPath
}

$erpPort      = if ($cfg['ERPNEXT_PORT'])      { $cfg['ERPNEXT_PORT'] }      else { '8000' }
$nodeRedPort  = if ($cfg['NODE_RED_PORT'])     { $cfg['NODE_RED_PORT'] }     else { '1880' }
$plannerPort  = if ($cfg['SCHEDULER_PORT'])    { $cfg['SCHEDULER_PORT'] }    else { '3001' }
$ngrokApiPort = if ($cfg['NGROK_API_PORT'])    { $cfg['NGROK_API_PORT'] }    else { '4040' }
$siteName     = if ($cfg['SITE_NAME'])         { $cfg['SITE_NAME'] }         else { 'frontend' }
$shopifyStore = $cfg['SHOPIFY_STORE']
$shopifyVer   = if ($cfg['SHOPIFY_API_VERSION']) { $cfg['SHOPIFY_API_VERSION'] } else { '2026-04' }

$shopifyConfigured = $shopifyStore -and ($shopifyStore -notmatch '^_*FILL_ME_*$') -and
                    $cfg['SHOPIFY_CLIENT_ID'] -and $cfg['SHOPIFY_CLIENT_ID'] -notmatch '_*FILL_ME_*$'
if (-not $shopifyStore) { Write-Fail 'SHOPIFY_STORE missing from .env' }
elseif (-not $shopifyConfigured) { Write-Skip 'Shopify not configured - the Shopify bridge stays off (core demo unaffected)' }
if ((Test-PlaceholderValue $cfg['SHOPIFY_CLIENT_ID']) -or (Test-PlaceholderValue $cfg['SHOPIFY_CLIENT_SECRET'])) {
    Write-Warn 'SHOPIFY_CLIENT_ID / SHOPIFY_CLIENT_SECRET missing - the Shopify token cannot be minted'
}

# ---------------------------------------------------------------------------
# 3. optional full rebuild
# ---------------------------------------------------------------------------
if ($Full) {
    Write-Step '3/10  full rebuild (delegating to the unified installer)'
    if ($VerifyOnly) { throw '-Full and -VerifyOnly are mutually exclusive' }
    # A full rebuild may recreate the site (and -Wipe drops the volumes). Take a
    # host-side backup first, every time, so 'compose down then setup' can never
    # silently cost another afternoon of BOMs and items.
    $backupScript = Join-Path $PSScriptRoot 'backup.ps1'
    if (Test-Path $backupScript) {
        Write-Info 'backing up the site before the rebuild'
        & ((Get-Process -Id $PID).Path) -NoProfile -ExecutionPolicy Bypass -File $backupScript
        if ($LASTEXITCODE -ne 0) { Write-Warn 'backup failed - continuing, but a wipe will lose data' }
    }
    if ($Wipe) {
        # -Wipe is itself the explicit opt-in (same contract as legacy up.ps1
        # -Fresh); the backup above is the safety net, and it ran first.
        Write-Info 'removing the stack and its volumes'
        $rc = Invoke-Native -Exe ((Get-Process -Id $PID).Path) -Arguments @(
            '-NoProfile', '-ExecutionPolicy', 'Bypass',
            '-File', (Join-Path $PSScriptRoot '..\..\install.ps1'), 'down', '--volumes', '--yes')
        if ($rc -ne 0) { Write-Fail "volume wipe failed (exit $rc)" }
        Write-Ok 'volumes wiped (including db_data)'
    }
    # Delegate to the unified installer (single source of truth for bring-up).
    # NOT to up.ps1: that forwarder ends with a converge pass, and this script
    # converges right after - delegating through it would converge twice.
    $installer = [System.IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..\..\install.ps1'))
    Write-Info 'the installer pulls the prebuilt image (~8 min) or builds it (25-40 min)'
    $rc = Invoke-Native -Exe ((Get-Process -Id $PID).Path) -Arguments @(
        '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', $installer, 'full')
    if ($rc -ne 0) { Write-Fail "install.ps1 exited $rc" } else { Write-Ok 'install.ps1 completed' }
}

# ---------------------------------------------------------------------------
# 4. containers
# ---------------------------------------------------------------------------
Write-Step '4/10  containers'

$running = (Invoke-Docker -Arguments @('ps', '--format', '{{.Names}}') -Capture).Output

if ($VerifyOnly) {
    foreach ($svc in $MandatoryServices) {
        $n = "$Project-$svc-1"
        if ($running -match [regex]::Escape($n)) { Write-Ok "$n running" } else { Write-Fail "$n not running" }
    }
} else {
    # bench and db both hold state worth protecting. The bench app tree
    # (apps/, env/) lives in the container's writable layer - only sites/ is a
    # named volume. The site DB is on the durable `db_data` volume, so recreating
    # db keeps the data but can strand the site's grants. Recreating EITHER still
    # means a -Full situation, not a "start it again" one.
    foreach ($critical in @('bench', 'db')) {
        $cn = "$Project-$critical-1"
        if (-not $running -match [regex]::Escape($cn)) {
            $exists = (Invoke-Docker -Arguments @('ps', '-a', '--format', '{{.Names}}') -Capture).Output
            if ($exists -match [regex]::Escape($cn)) {
                Write-Info "$cn is stopped - starting it (db data lives on the db_data volume, so it survives a stop)"
                Invoke-Docker -Arguments @('start', $cn) | Out-Null
                Write-Change "$cn started"
            } else {
                throw "$cn does not exist - its writable layer (the whole bench) is gone. From scratch the fast path is .\infra\scripts\windows\start.ps1; .\setup.ps1 -Full also works but takes longer"
            }
        }
    }

    # Everything else is stateless enough to recreate individually. Creating one
    # service at a time keeps `docker compose create` from touching bench/db.
    $startList = @()
    foreach ($svc in $MandatoryServices) {
        $n = "$Project-$svc-1"
        if ($running -match [regex]::Escape($n)) { continue }
        $exists = (Invoke-Docker -Arguments @('ps', '-a', '--format', '{{.Names}}') -Capture).Output
        if ($exists -match [regex]::Escape($n)) { $startList += $n }
        else {
            Invoke-Compose @('create', $svc) | Out-Null
            $startList += $n
        }
    }
    if ($startList.Count -gt 0) {
        Invoke-Docker -Arguments (@('start') + $startList) | Out-Null
        Write-Change ("started: " + ($startList -join ', '))
    }

    $deadline = (Get-Date).AddSeconds(150)
    do {
        Start-Sleep -Seconds 3
        $running = (Invoke-Docker -Arguments @('ps', '--format', '{{.Names}}') -Capture).Output
    } while ((Get-Date) -lt $deadline -and @($MandatoryServices | Where-Object { $running -notmatch [regex]::Escape("$Project-$_-1") }).Count -gt 0)

    $stillDown = @($MandatoryServices | Where-Object { $running -notmatch [regex]::Escape("$Project-$_-1") })
    if ($stillDown.Count -eq 0) { Write-Ok 'all 5 services running' }
    else { Write-Fail ("not running: " + ($stillDown -join ', ')) }
}

if (Get-Process -Name 'ngrok' -ErrorAction SilentlyContinue) { Write-Ok 'ngrok agent process present' }

# ---------------------------------------------------------------------------
# 5. bench sanity
# ---------------------------------------------------------------------------
Write-Step '5/10  bench site'

$siteCheck = (Invoke-Bench "ls -d /home/frappe/frappe-bench/sites/$siteName 2>/dev/null" -Capture)
# Seeding used to be start.ps1's job only, which is why a single `setup.ps1`
# run on a clone with an empty sites volume could only fail. The one-shot
# `seed` service restores the demo dump AND runs the same installer used
# below (data/seeds/seed-site.sh:145-151), so one command is now enough. It is a
# no-op when a site already exists (seed-site.sh:32-36).
if (($siteCheck.Code -ne 0 -or -not $siteCheck.Output.Trim()) -and -not $VerifyOnly) {
    Write-Info "site '$siteName' is missing - restoring the demo dump (one time, ~5-6 minutes)"
    $seedName = "$Project-seed-1"
    $seedExists = ((Invoke-Docker -Arguments @('ps', '-a', '--format', '{{.Names}}') -Capture).Output -match [regex]::Escape($seedName))
    if (-not $seedExists) { Invoke-Compose @('create', 'seed') | Out-Null }
    Invoke-Docker -Arguments @('start', $seedName) | Out-Null
    $seedDeadline = (Get-Date).AddSeconds(900)
    do {
        Start-Sleep -Seconds 5
        $seedState = (Invoke-Docker -Arguments @('inspect', '-f', '{{.State.Status}} {{.State.ExitCode}}', $seedName) -Capture).Output
    } while ((Get-Date) -lt $seedDeadline -and $seedState -match '^(running|created|restarting)')
    if ($seedState -notmatch '^exited 0') {
        Write-Fail "the seed service did not finish cleanly ($seedState) - inspect: docker logs $seedName"
    } else {
        Write-Change 'demo site restored by the seed service'
    }
    $siteCheck = (Invoke-Bench "ls -d /home/frappe/frappe-bench/sites/$siteName 2>/dev/null" -Capture)
}
if ($siteCheck.Code -ne 0 -or -not $siteCheck.Output.Trim()) {
    Write-Fail "site '$siteName' is missing and could not be seeded - the sites volume is empty"
} else {
    Write-Ok "site '$siteName' present"
    # Listed in apps.txt is not the same as installed AND synced: a migrate that
    # ran while an app was missing from apps.txt deletes that app's DocTypes as
    # orphans, and the app still looks installed. The canonical installer checks
    # every DocType each app ships and re-migrates when any is missing, so run
    # the checkout's copy (newer than whatever the image baked) on every pass.
    $apps = (Invoke-Bench 'cat /home/frappe/frappe-bench/sites/apps.txt' -Capture).Output
    $appsMissing = @()
    foreach ($app in @('frappe', 'erpnext', 'barcode_shrdc', 'shopify', 'item_tracking', 'metabase_integration', 'my_invois')) {
        if ($apps -match "(?m)^\s*$([regex]::Escape($app))\s*$") { Write-Ok "app $app listed in apps.txt" } else { Write-Warn "app $app missing from apps.txt"; $appsMissing += $app }
    }
    $installerSrc = Join-Path $OpsDir 'scripts\install-all-apps.sh'
    if (Test-Path $installerSrc) {
        Invoke-Docker -Arguments @('cp', $installerSrc, "${BenchName}:/tmp/install-all-apps.sh") -Capture | Out-Null
        Invoke-BenchRoot 'chown frappe:frappe /tmp/install-all-apps.sh' -Capture | Out-Null
        if ($VerifyOnly) {
            # hex literals: quoted strings do not survive PowerShell -> bash -lc
            $dtNames = '0x547261636b6564204974656d, 0x426172636f6465205072696e74696e67'   # Tracked Item, Barcode Printing
            $dtSql = "select count(*) from tabDocType where name in ($dtNames)"
            $dtRaw = (Invoke-Bench ("cd /home/frappe/frappe-bench && bench --site $siteName mariadb -N -B -e '" + $dtSql + "'") -Capture).Output
            $dtCount = if ($dtRaw -match '(?m)^\s*(\d+)\s*$') { [int]$Matches[1] } else { -1 }
            if ($dtCount -eq 2) { Write-Ok 'custom app DocTypes present (Tracked Item, Barcode Printing)' }
            else { Write-Fail "custom app DocTypes missing ($dtCount/2 of Tracked Item, Barcode Printing) - run .\setup.ps1 without -VerifyOnly to re-sync them" }
        } else {
            Write-Info 'ensuring every app is installed AND its DocTypes are synced (install-all-apps.sh)'
            $inst = Invoke-Bench "cd /home/frappe/frappe-bench && SITE_NAME=$siteName bash /tmp/install-all-apps.sh" -Capture
            $inst.Output -split "`n" | Where-Object { $_ -match 'migrate|missing|ERROR|present on the site|reason' } | ForEach-Object { Write-Info $_.Trim() }
            if ($inst.Code -eq 0) {
                if ($inst.Output -match '== migrate') { Write-Change 'apps re-synced (missing DocTypes restored by bench migrate)' }
                else { Write-Ok 'all apps installed and every app DocType present' }
            } else {
                Write-Fail "install-all-apps.sh exited $($inst.Code) - run it by hand to see the full log"
            }
        }
    } elseif ($appsMissing.Count -gt 0) {
        Write-Fail ("apps missing from apps.txt: " + ($appsMissing -join ', '))
    }

    # --- install whatever the site is missing --------------------------
    # A site can exist with ONLY frappe+erpnext (bench new-site, a hand-built
    # site), while sites/apps.txt lists every app - data/seeds/seed-site.sh:61 writes
    # that file itself, before anything is installed. So the file list above
    # proves nothing. Ask the database, then install the difference with the
    # canonical installer: ordered, idempotent, and it fails loudly
    # (ops/scripts/install-all-apps.sh).
    $expectedApps = @('frappe', 'erpnext', 'barcode_shrdc', 'shopify', 'item_tracking', 'metabase_integration', 'my_invois')
    $installedOut = (Invoke-Bench "cd /home/frappe/frappe-bench && bench --site $siteName execute frappe.get_installed_apps" -Capture).Output
    $missingApps = @($expectedApps | Where-Object { $installedOut -notmatch ('"' + [regex]::Escape($_) + '"') })
    if ($missingApps.Count -eq 0) {
        Write-Ok 'all 7 apps are installed on the site'
    } elseif ($VerifyOnly) {
        Write-Fail ("app(s) not installed on the site: " + ($missingApps -join ', ') + " - the demo will look like plain ERPNext (fix: re-run setup.ps1)")
    } else {
        Write-Info ("app(s) missing: " + ($missingApps -join ', ') + " - installing with the canonical installer")
        $installerPath = "/usr/local/bin/install-all-apps.sh"
        $hasImageCopy = ((Invoke-Bench "test -f $installerPath && echo yes || echo no" -Capture).Output -match 'yes')
        if (-not $hasImageCopy) {
            # An older (pre-P7) bench image has no baked copy. The repo always
            # does, and `bash script` needs read permission only, not +x.
            $repoInstaller = Join-Path $OpsDir 'scripts/install-all-apps.sh'
            if (-not (Test-Path $repoInstaller)) { throw "no installer available: $repoInstaller is missing" }
            Invoke-Docker -Arguments @('cp', $repoInstaller, "${BenchName}:/tmp/install-all-apps.sh") -Capture | Out-Null
            $installerPath = "/tmp/install-all-apps.sh"
            Write-Info 'bench image has no /usr/local/bin/install-all-apps.sh - staging the repo copy'
        }
        $inst = Invoke-Bench "cd /home/frappe/frappe-bench && SITE_NAME=$siteName bash $installerPath" -Capture
        $inst.Output -split "`n" | Where-Object { $_ -match '^-- (installing|present|skip|installed)|^== |^ERROR|^import ok' } | ForEach-Object { Write-Info $_.Trim() }
        if ($inst.Code -ne 0) {
            Write-Fail "install-all-apps.sh exited $($inst.Code) - the site is still missing apps (see the lines above)"
        } else {
            Write-Change ("installed the missing app(s): " + ($missingApps -join ', '))
        }
    }

    # apps.txt is a FILE LIST, not proof that a DocType exists: data/seeds/seed-site.sh:61
    # writes that list itself on a fresh volume, so the loop above can print
    # "OK app barcode_shrdc" for an app whose DocTypes were never created - and then
    # the desk shows no Barcode Printing and no Tracked Item at all. Ask the database.
    # The literals are hex encoded for the same reason as the ones further down:
    # Invoke-Bench hands the command to bash -lc, which mangles JSON quoting.
    $dtSql = "select count(*) from tabDocType where name in (0x426172636f6465205072696e74696e67, 0x547261636b6564204974656d)"
    $dtCount = (Invoke-Bench "cd /home/frappe/frappe-bench && bench --site $siteName mariadb -N -B -e '$dtSql'" -Capture).Output.Trim()
    if ($dtCount -eq '2') {
        Write-Ok 'docTypes Barcode Printing + Tracked Item are in the database'
    } elseif ($VerifyOnly) {
        Write-Fail "the Barcode Printing / Tracked Item doctypes are missing (found $dtCount of 2) - the apps are registered but were never installed (fix: run setup.ps1)"
    } else {
        Write-Warn "the Barcode Printing / Tracked Item doctypes are missing (found $dtCount of 2) - install-all-apps.sh did not complete"
    }
    # A doctype no Workspace points at is INVISIBLE in the v16 desk: the sidebar is
    # built from Workspace rows, and both vendor apps ship only the v13
    # config/desktop.py that frappe 16 never reads. See section 5c.
    $wsSql = "select count(*) from tabWorkspace where app in (0x626172636f64655f7368726463, 0x6974656d5f747261636b696e67)"
    $wsCount = (Invoke-Bench "cd /home/frappe/frappe-bench && bench --site $siteName mariadb -N -B -e '$wsSql'" -Capture).Output.Trim()
    if ($wsCount -and [int]$wsCount -gt 0) {
        Write-Ok "$wsCount workspace(s) expose the barcode / tracking doctypes"
    } elseif ($VerifyOnly) {
        Write-Fail 'neither Barcode Printing nor Tracked Item has a Workspace - they exist but the desk sidebar cannot reach them (fix: re-run setup.ps1)'
    } else {
        Write-Info 'no barcode/tracking Workspace yet - section 5c creates them'
    }
    # frappe's logger needs this; a recreated container loses it
    $logs = (Invoke-BenchRoot 'test -d /home/frappe/logs && echo yes || echo no' -Capture).Output.Trim()
    if ($logs -ne 'yes') {
        if (-not $VerifyOnly) {
            Invoke-BenchRoot 'mkdir -p /home/frappe/logs && chown frappe:frappe /home/frappe/logs' | Out-Null
            Write-Change '/home/frappe/logs recreated'
        } else { Write-Fail '/home/frappe/logs missing' }
    }
    # NB: no quotes inside the command - PowerShell -> bash -lc strips them in a
    # way that silently turns the pattern into a non-match. grep -F is enough.
    $ssLine = (Invoke-BenchRoot "grep -F server_script_enabled /home/frappe/frappe-bench/sites/common_site_config.json" -Capture).Output
    if ($ssLine -match ':\s*1') {
        Write-Ok 'server_script_enabled=1'
    } elseif ($VerifyOnly) {
        Write-Fail 'server_script_enabled is not 1 - planner Job Card drags will only move the first operation'
    } else {
        Invoke-Bench "cd /home/frappe/frappe-bench && bench set-config -g server_script_enabled 1" | Out-Null
        Invoke-Bench "cd /home/frappe/frappe-bench && bench --site $siteName clear-cache" | Out-Null
        Write-Change 'server_script_enabled set to 1 (required for Job Card drags)'
    }

    # --- realtime / socket.io --------------------------------------------
    # Nothing serves /socket.io in this compose stack: `bench serve` is a plain
    # werkzeug process, there is no nginx in front, and port 9000 is not
    # published. So the desk's realtime client retried /socket.io every ~0.5 s
    # and got 404 forever, which reads as a page that keeps reloading itself.
    # `disable_async` is Frappe's own boot flag (frappe/sessions.py) that tells
    # the client not to open a socket at all. Server-side scheduler and worker
    # are unaffected - only the browser's live-update channel is off.
    # If you later add an nginx that proxies /socket.io, delete this block.
    $asyncSet = (Invoke-Bench "grep -c disable_async /home/frappe/frappe-bench/sites/$siteName/site_config.json" -Capture).Output.Trim()
    if ($asyncSet -ne '0') {
        Write-Ok 'disable_async set (desk will not poll /socket.io)'
    } elseif ($VerifyOnly) {
        Write-Fail 'disable_async not set - the desk will hammer /socket.io for 404s and look like a reload loop'
    } else {
        Invoke-Bench "cd /home/frappe/frappe-bench && bench --site $siteName set-config disable_async 1" | Out-Null
        Invoke-Bench "cd /home/frappe/frappe-bench && bench --site $siteName clear-cache" | Out-Null
        Write-Change 'disable_async set - stops the /socket.io 404 storm (no socketio server here)'
    }

    # --- setup wizard / desk boot (THE reload loop) -----------------------
    # `System Settings.setup_complete` was 0 on this image. With that flag unset
    # Frappe boots /desk into the setup wizard on EVERY document load:
    #   - POST setup_wizard.load_languages fires on every single desk request
    #   - the wizard's step route resolves to `undefined` -> GET /undefined 404
    #   - the desk reloads and does the whole thing again, ~1 load/second, forever
    # The flag lives in the database, so a hard reload, a cache wipe and an
    # incognito window all loop exactly the same way. This is the actual fix.
    # (The asset-symlink and disable_async blocks above were real bugs too, but
    #  neither of them was what kept the page reloading.)
    # Singles are rows in `tabSingles`, so this is a plain SQL upsert. The
    # literals are hex encoded on purpose: Invoke-Bench hands the command to
    # `bash -lc`, and a JSON/quoted argument survives PowerShell's native
    # quoting badly. Hex has no quotes to mangle.
    $ssDoc = '0x53797374656d2053657474696e6773'   # System Settings
    $ssFld = '0x73657475705f636f6d706c657465'     # setup_complete
    $sqlRead = "select ifnull((select value from tabSingles where doctype = $ssDoc and field = $ssFld limit 1), 0) as v"
    $setupVal = (Invoke-Bench "cd /home/frappe/frappe-bench && bench --site $siteName mariadb -N -B -e '$sqlRead'" -Capture).Output.Trim()
    if ($setupVal -match '^\s*(1|True)\s*$') {
        Write-Ok 'setup_complete=1 (desk boots straight to the workspace, no wizard loop)'
    } elseif ($VerifyOnly) {
        Write-Fail 'setup_complete is not 1 - the desk will boot the setup wizard on every load and reload-loop'
    } else {
        $sqlSet = "insert into tabSingles (doctype, field, value) values ($ssDoc, $ssFld, 0x31) on duplicate key update value = 0x31"
        Invoke-Bench "cd /home/frappe/frappe-bench && bench --site $siteName mariadb -e '$sqlSet'" | Out-Null
        Invoke-Bench "cd /home/frappe/frappe-bench && bench --site $siteName clear-cache" | Out-Null
        Write-Change 'setup_complete set to 1 - stops the desk setup-wizard reload loop'
    }

    # The stale default that ACTUALLY caused the reload loop: `desktop:home_page`
    # was left pointing at the setup-wizard page. boot.py resolves it with
    # frappe.desk.desk_page.get() and puts it in frappe.boot.home_page, so the
    # desk routed to `setup-wizard/0` on every single load - and that page
    # reloads the document. Measured: a clean ~2 document loads/second, forever,
    # with no JS error at all (proved with an injected beforeunload beacon).
    # setup_complete=1 alone does NOT fix it; this default has to move too.
    $hpKey = '0x6465736b746f703a686f6d655f70616765'   # desktop:home_page
    $hpRoot = '0x5f5f64656661756c74'                   # __default
    $hpGood = '0x776f726b737061636573'                 # workspaces
    $sqlHp = "select ifnull((select defvalue from tabDefaultValue where defkey = $hpKey and parent = $hpRoot limit 1), 0) as v"
    $hpVal = (Invoke-Bench "cd /home/frappe/frappe-bench && bench --site $siteName mariadb -N -B -e '$sqlHp'" -Capture).Output.Trim()
    if ($hpVal -ne 'setup-wizard') {
        Write-Ok ("desk home page is '" + $hpVal + "' (not the setup wizard)")
    } elseif ($VerifyOnly) {
        Write-Fail 'desktop:home_page is setup-wizard - the desk routes there on every load and reload-loops'
    } else {
        $sqlHpSet = "update tabDefaultValue set defvalue = $hpGood where defkey = $hpKey and parent = $hpRoot"
        Invoke-Bench "cd /home/frappe/frappe-bench && bench --site $siteName mariadb -e '$sqlHpSet'" | Out-Null
        Invoke-Bench "cd /home/frappe/frappe-bench && bench --site $siteName clear-cache" | Out-Null
        Write-Change 'desk home page moved off setup-wizard - stops the reload loop'
    }

    # --- MariaDB grant self-heal -----------------------------------------
    # `bench new-site` creates the site's db_user scoped to the bench
    # container's IP AT THAT MOMENT (e.g. _3b8...@172.20.0.5). Every
    # `compose down`/`create` - i.e. every up.ps1 run - recreates the bench
    # container with a NEW bridge IP, so the grant stops matching and every
    # query dies with:
    #   (1045) Access denied for user '_3b8...'@'172.20.0.3' (using password: YES)
    # The data is fine; only the host half of the grant is stale. Result is a
    # 500 on the whole site and "could not mint an API token", which looks like
    # corruption but is not. Re-asserting a '%' grant on every converge fixes it
    # for good and costs ~0.2 s (idempotent).
    $dbCfg = (Invoke-Bench "cat /home/frappe/frappe-bench/sites/$siteName/site_config.json" -Capture).Output
    if ($dbCfg -match '"db_user"\s*:\s*"([^"]+)"') {
        $dbUser = $Matches[1]
        $dbName = if ($dbCfg -match '"db_name"\s*:\s*"([^"]+)"') { $Matches[1] } else { $dbUser }
        $dbPass = if ($dbCfg -match '"db_password"\s*:\s*"([^"]+)"') { $Matches[1] } else { '' }
        $rootPw = if ($cfg['DB_ROOT_PASSWORD']) { $cfg['DB_ROOT_PASSWORD'] } else { 'admin' }
        $dbC = "$Project-db-1"
        # single-quoted template: backticks are literal here, and '' is a quote
        $grantSql = 'CREATE USER IF NOT EXISTS ''{0}''@''%'' IDENTIFIED BY ''{1}''; ALTER USER ''{0}''@''%'' IDENTIFIED BY ''{1}''; GRANT ALL PRIVILEGES ON `{2}`.* TO ''{0}''@''%''; FLUSH PRIVILEGES;' -f $dbUser, $dbPass, $dbName

        if ($VerifyOnly) {
            $hostAgnostic = (Invoke-Docker -Arguments @('exec', '-e', "MYSQL_PWD=$rootPw", $dbC, 'mariadb', '-uroot', '-N', '-B', '-e', "SELECT 1 FROM mysql.user WHERE User='$dbUser' AND Host='%';") -Capture).Output.Trim()
            if ($hostAgnostic -eq '1') { Write-Ok "db grant for $dbUser accepts any host" }
            else { Write-Fail "db grant for $dbUser is pinned to an old container IP - ERPNext will 500 (fix: re-run setup.ps1)" }
        } else {
            $grantRes = Invoke-Docker -Arguments @('exec', '-e', "MYSQL_PWD=$rootPw", $dbC, 'mariadb', '-uroot', '-e', $grantSql) -Capture
            if ($grantRes.Code -eq 0) { Write-Ok "db grant for $dbUser re-asserted for any host" }
            else { Write-Warn "could not re-assert the db grant for $dbUser : $($grantRes.Output.Trim())" }
        }
    }

    # --- app asset links --------------------------------------------------
    # `bench install-app` does NOT create sites/assets/<app> - only `bench build`
    # does. A missing symlink 404s every path in that app's `app_include_js`,
    # and the desk responds by RELOADING ITSELF in a loop, which reads as a
    # broken site instead of a missing link. Test the symlink itself rather
    # than trusting a previous build, and build only when it is missing.
    $nodeBin = 'export PATH=$(ls -d /home/frappe/.nvm/versions/node/*/bin 2>/dev/null | tail -1):$PATH'
    $installedList = @((Invoke-Bench 'cat /home/frappe/frappe-bench/sites/apps.txt' -Capture).Output -split "`n" |
        ForEach-Object { $_.Trim() } |
        Where-Object { $_ -and $_ -notin @('frappe', 'erpnext') })
    foreach ($app in $installedList) {
        # An app with no public/ directory ships no browser assets, so there is
        # nothing to link and no app_include_js to 404 (e.g. shopify).
        if ((Invoke-Bench "test -d /home/frappe/frappe-bench/apps/$app/$app/public") -ne 0) { continue }
        if ((Invoke-Bench "test -e /home/frappe/frappe-bench/sites/assets/$app") -eq 0) {
            Write-Ok "$app assets linked"
            continue
        }
        if ($VerifyOnly) {
            Write-Fail "$app assets missing - its app_include_js 404s and the desk reload-loops (fix: re-run setup.ps1)"
            continue
        }
        Write-Info "linking $app assets (bench build)"
        if ((Invoke-Bench "$nodeBin; cd /home/frappe/frappe-bench && bench build --app $app") -eq 0) {
            Write-Change "$app assets built and linked"
        } else {
            Write-Warn "bench build failed for $app - its app_include_js will 404"
        }
    }
}

# ---------------------------------------------------------------------------
# 5b. background jobs: Frappe scheduler + worker
# ---------------------------------------------------------------------------
# The compose stack starts the bench container with `sleep infinity` and only
# `bench serve` gets started, so BOTH of these were missing. Consequence: no
# `all`/cron hook ever fires and no queued job ever executes - which is why
# Shopify orders stopped importing (shopify.retrieve_order.
# scheduled_retrieve_shopify_orders is an "all" hook).
#
# Also re-sync the Scheduled Job Type registry: those rows are normally seeded by
# `bench migrate` -> sync_jobs(). Without them the shopify hooks are not even
# schedulable, so starting the scheduler alone is not enough.
Write-Step '5b/10  background jobs (scheduler + worker)'

if ($siteCheck.Code -eq 0 -and $siteCheck.Output.Trim()) {
    # The bench image ships no procps, so `ps -eo args` printed
    # "ps: command not found" and returned an empty list. Every run therefore
    # believed neither process existed and started another scheduler + worker -
    # the duplicates accumulated. Read /proc through a bundled script instead.
    $procScript = Join-Path $OpsDir 'scripts/bench-procs.sh'
    Invoke-BenchRoot 'mkdir -p /tmp/scripts' | Out-Null
    Invoke-Docker -Arguments @('cp', $procScript, "${BenchName}:/tmp/scripts/bench-procs.sh") -Capture | Out-Null
    Invoke-BenchRoot 'chmod 0755 /tmp/scripts/bench-procs.sh' | Out-Null
    $procList = (Invoke-Bench 'bash /tmp/scripts/bench-procs.sh' -Capture).Output

    foreach ($job in @(
            @{ Match = 'schedule'; Label = 'bench schedule'; Cmd = 'cd /home/frappe/frappe-bench && setsid nohup bench schedule > /tmp/bench-schedule.log 2>&1 &'; Why = 'no background/cron hook will ever fire' },
            @{ Match = 'worker'; Label = 'bench worker'; Cmd = 'cd /home/frappe/frappe-bench && setsid nohup bench worker --queue short,default,long >> logs/worker.log 2>&1 &'; Why = 'queued jobs will never execute' }
        )) {
        if ($procList -match [regex]::Escape($job.Match)) {
            Write-Ok "$($job.Label) running"
        } elseif ($VerifyOnly) {
            Write-Fail "$($job.Label) is not running - $($job.Why)"
        } else {
            Invoke-Bench $job.Cmd | Out-Null
            Write-Change "started $($job.Label)"
        }
    }

    if (-not $VerifyOnly) {
        # The seed dump carries System Settings.enable_scheduler = 0, and
        # is_scheduler_disabled() reads exactly that field. Starting
        # `bench schedule` alone therefore enqueued nothing: the process ran,
        # tabScheduled Job Log stayed empty and no scheduled job ever fired.
        # Must be the System Settings value - `bench set-config` writes
        # site_config.json, which this predicate does not consult.
        Invoke-Bench "cd /home/frappe/frappe-bench && bench --site $siteName execute frappe.utils.scheduler.enable_scheduler" | Out-Null
        Write-Ok 'scheduler enabled (System Settings.enable_scheduler)'

        Invoke-Bench "cd /home/frappe/frappe-bench && bench --site $siteName execute frappe.core.doctype.scheduled_job_type.scheduled_job_type.sync_jobs" | Out-Null
        Write-Ok 'scheduled job registry synced from hooks'

        # Confirm the shopify hooks are actually schedulable now (they are absent
        # until sync_jobs runs, which is why starting the scheduler alone was not
        # enough). Done over REST to avoid nested shell quoting.
        $tokForCheck = (Read-EnvFile $EnvPath)['ERPNEXT_API_TOKEN']
        if ($tokForCheck) {
            $f = '[["method","like","shopify%"]]'
            $jr = Invoke-Api -Method GET -Uri "http://localhost:$erpPort/api/resource/Scheduled%20Job%20Type?filters=$([uri]::EscapeDataString($f))&fields=%5B%22method%22%5D&limit_page_length=0" `
                -Headers @{ Authorization = "token $tokForCheck" } -TimeoutSec 20
            if ($jr.Ok) {
                $n = @($jr.Data.data).Count
                if ($n -gt 0) { Write-Ok "$n shopify hooks are schedulable" }
                else { Write-Warn 'no shopify scheduled jobs registered - check apps/shopify/hooks.py and re-run sync_jobs' }
            }
        }
    }

    $ordSync = (Invoke-BenchRoot "grep -c shopify_order_sync_since /home/frappe/frappe-bench/sites/$siteName/site_config.json || true" -Capture).Output
    if ($ordSync -match '1') {
        Write-Ok 'Shopify order import has a created_at cutoff (history not bulk-imported)'
    } else {
        Write-Warn 'no shopify_order_sync_since cutoff - the next order sync will import the WHOLE order history'
    }
}

# ---------------------------------------------------------------------------
# 5c. desk navigation for the vendor apps
# ---------------------------------------------------------------------------
# `bench install-app` creates DocTypes but NOT a Workspace, and the v16 desk
# sidebar is built from Workspace rows. Both vendor apps ship only the v13
# config/desktop.py, which frappe 16 does not read at all - so even a perfect
# install leaves the desk with no entry for Barcode Printing or Tracked Item.
# The script is idempotent (it rewrites only when something changed); -VerifyOnly
# reports the state instead of changing it.
if ($siteCheck.Code -eq 0 -and $siteCheck.Output.Trim() -and -not $VerifyOnly) {
    $wsScript = Join-Path $OpsDir 'scripts/fix-app-workspaces.py'
    if (Test-Path $wsScript) {
        Write-Info 'ensuring a Workspace exists for barcode_shrdc and item_tracking'
        Invoke-Docker -Arguments @('cp', $wsScript, "${BenchName}:/tmp/fix-app-workspaces.py") -Capture | Out-Null
        $wsOut = (Invoke-Bench "cd /home/frappe/frappe-bench && ./env/bin/python /tmp/fix-app-workspaces.py --site $siteName" -Capture).Output
        $wsOut -split "`n" | Where-Object { $_ -match 'MARK|WARN|ERROR' } | ForEach-Object { Write-Info $_.Trim() }
        Invoke-Bench "cd /home/frappe/frappe-bench && bench --site $siteName clear-cache" | Out-Null
    } else {
        Write-Warn "missing $wsScript - the barcode/tracking doctypes stay unreachable in the desk"
    }
}

# ---------------------------------------------------------------------------
# 6. ERPNext API token (used by the Node-RED flow)
# ---------------------------------------------------------------------------
Write-Step '6/10  ERPNext API token'

# Set whenever a credential the flow bakes in changes, so step 8 redeploys it.
$flowDirty = $false

$erpToken = $cfg['ERPNEXT_API_TOKEN']
if (Test-ApiToken $erpToken) {
    Write-Ok 'token in .env is valid'
} elseif ($VerifyOnly) {
    Write-Fail 'token in .env is rejected (401)'
} else {
    Write-Info 'token rejected - rotating via generate_keys()'

    $mintModule = @'
import frappe
from frappe.core.doctype.user.user import generate_keys


def run(user="Administrator"):
	"""Rotate an API key using ERPNext's own generator.

	frappe.db.set_value writes api_secret as plaintext, but User.api_secret is a
	Password field, so authentication then compares a hash and always 401s.
	generate_keys() encrypts it the way the auth layer expects.
	"""
	frappe.set_user("Administrator")
	keys = generate_keys(user)
	frappe.db.commit()
	frappe.clear_cache(user=user)
	print("MARK_TOKEN %s:%s" % (keys["api_key"], keys["api_secret"]))
'@
    $tmp = Join-Path ([IO.Path]::GetTempPath()) '_setup_mint.py'
    [System.IO.File]::WriteAllText($tmp, $mintModule, (New-Object System.Text.UTF8Encoding($false)))
    $dest = '/home/frappe/frappe-bench/apps/barcode_shrdc/barcode_shrdc/_fix_setup_mint.py'
    Invoke-Docker -Arguments @('cp', $tmp, "${BenchName}:$dest") -Capture | Out-Null
    $mintOut = (Invoke-Bench "cd /home/frappe/frappe-bench && bench --site $siteName execute barcode_shrdc._fix_setup_mint.run" -Capture).Output
    Invoke-Bench "rm -f $dest" -Capture | Out-Null

    $m = [regex]::Match($mintOut, 'MARK_TOKEN\s+([0-9A-Za-z]+:[0-9A-Za-z]+)')
    if ($m.Success) {
        $erpToken = $m.Groups[1].Value
        Set-EnvValue $EnvPath 'ERPNEXT_API_TOKEN' $erpToken | Out-Null
        $cfg['ERPNEXT_API_TOKEN'] = $erpToken
        $flowDirty = $true   # the flow bakes this token too
        Write-Change "ERPNext API token rotated ($($erpToken.Split(':')[0])...)"
        if (Test-ApiToken $erpToken) { Write-Ok 'new token authenticates' } else { Write-Fail 'new token still rejected' }
    } else {
        Write-Fail "could not mint an API token: $($mintOut.Trim())"
    }
}

# ---------------------------------------------------------------------------
# 7. Shopify 24 h token
# ---------------------------------------------------------------------------
Write-Step '7/10  Shopify Admin API token'

$shopifyToken = $cfg['SHOPIFY_ACCESS_TOKEN']
$shopifyValid = $false
if ($shopifyToken) { $shopifyValid = Test-ShopifyToken $shopifyToken $shopifyStore $shopifyVer }

if ($SkipShopify -and $shopifyToken) {
    Write-Ok 'kept the existing SHOPIFY_ACCESS_TOKEN (-SkipShopify)'
} elseif ($VerifyOnly) {
    if (-not $shopifyConfigured) { Write-Skip 'Shopify not configured - nothing to verify' }
    elseif (-not $shopifyToken) { Write-Fail 'SHOPIFY_ACCESS_TOKEN missing' }
    elseif ($shopifyValid) { Write-Ok 'token valid against the Shopify Admin API' }
    else { Write-Fail 'SHOPIFY_ACCESS_TOKEN is expired or rejected (401)' }
} elseif ($shopifyValid) {
    # Minting unconditionally every run would rotate the token in .env while the
    # deployed flow still carries the previous one, i.e. silent drift. Only mint
    # when the live token is actually dead.
    Write-Ok 'token still valid - not re-minted'
} elseif ((Test-PlaceholderValue $cfg['SHOPIFY_CLIENT_ID']) -or (Test-PlaceholderValue $cfg['SHOPIFY_CLIENT_SECRET'])) {
    Write-Warn 'client credentials missing - keeping the existing token'
} else {
    try {
        $body = @{
            client_id     = $cfg['SHOPIFY_CLIENT_ID']
            client_secret = $cfg['SHOPIFY_CLIENT_SECRET']
            grant_type    = 'client_credentials'
        } | ConvertTo-Json
        $resp = Invoke-RestMethod -Uri "https://$shopifyStore/admin/oauth/access_token" -Method Post `
            -ContentType 'application/json' -Body $body -TimeoutSec 45
        if ($resp.access_token) {
            $shopifyToken = $resp.access_token
            Set-EnvValue $EnvPath 'SHOPIFY_ACCESS_TOKEN' $shopifyToken | Out-Null
            $cfg['SHOPIFY_ACCESS_TOKEN'] = $shopifyToken
            $flowDirty = $true   # the flow bakes this token, so it must be rebuilt
            $hours = [math]::Round($resp.expires_in / 3600, 1)
            $scopeCount = ($resp.scope -split ',').Count
            Write-Change "Shopify token minted: $($shopifyToken.Substring(0,12))... valid ${hours}h, $scopeCount scopes"
        } else {
            Write-Fail 'Shopify returned no access_token'
        }
    } catch {
        Write-Fail "Shopify token mint failed: $($_.Exception.Message)"
    }
}

# ---------------------------------------------------------------------------
# 8. Node-RED flow + mount
# ---------------------------------------------------------------------------
Write-Step '8/10  Node-RED flow'

# The flow is only useful if its file is actually mounted: the container binds
# FLOWS_PATH, and when that path is stale Docker leaves /data/flows.json
# missing while a previously-loaded flow keeps running from memory. It then
# vanishes on the next restart.
$mountOk = $false
$stat = (Invoke-Docker -Arguments @('exec', $NodeRedName, 'bash', '-lc', 'test -s /data/flows.json && echo yes || echo no') -Capture)
if ($stat.Output -match 'yes') { $mountOk = $true }

$rebuildFlow = $ForceFlow -or (-not $mountOk) -or $flowDirty
if ($VerifyOnly) {
    if ($mountOk) { Write-Ok 'flows.json mounted in the container' } else { Write-Fail '/data/flows.json is not mounted (stale FLOWS_PATH) - the flow dies on restart' }
    try {
        $live = Invoke-RestMethod -Uri "http://localhost:$nodeRedPort/flows" -TimeoutSec 15
        Write-Ok "flow running: $($live.Count) nodes"
    } catch { Write-Fail 'Node-RED /flows not readable' }
} else {
    # build first, so a rebuild never leaves the container with an empty flow
    if ($rebuildFlow -and -not $py) {
        Write-Skip 'flow rebuild skipped - python is not installed; the mounted flow keeps running'
    } elseif ($rebuildFlow) {
        if (-not $shopifyToken) { Write-Warn 'no Shopify token - the flow will bake an empty value' }
        & $py.Source $Builder --src $FlowSrc --out $FlowPath `
            --erpnext-url 'http://bench:8000' "--erpnext-token=$erpToken" `
            "--shopify-store=$shopifyStore" "--shopify-version=$shopifyVer" `
            "--shopify-token=$shopifyToken" "--site=$siteName" | Out-Null

        if ($LASTEXITCODE -ne 0) { Write-Fail "flow builder exited $LASTEXITCODE" }
        elseif (-not (Test-Path $FlowPath)) { Write-Fail 'flow builder produced no file' }
        else {
            $check = & $py.Source $FlowCheck $FlowPath 2>&1
            $nodeCount = 0
            $null = ($check -join "`n") -match 'nodes\s+:\s+(\d+)'
            if ($Matches) { $nodeCount = [int]$Matches[1] }
            if ($nodeCount -lt 40) {
                Write-Fail "built flow has only $nodeCount nodes - refusing to deploy"
            } else {
                Write-Ok "flow rebuilt ($nodeCount nodes, 3 endpoints)"
                if (-not $mountOk) {
                    Write-Info 'recreating node-red so the container binds the real path'

                    # Stage the webhook wiring script for later, then recreate.
                    Invoke-Docker -Arguments @('rm', '-f', $NodeRedName) -Capture | Out-Null
                    Invoke-Compose @('create', 'node-red') | Out-Null
                    Invoke-Docker -Arguments @('start', $NodeRedName) | Out-Null
                    $deadline = (Get-Date).AddSeconds(90)
                    do {
                        Start-Sleep -Seconds 3
                        $ready = (Get-HttpStatus "http://localhost:$nodeRedPort/")
                    } while ((Get-Date) -lt $deadline -and $ready -ne 200)
                    Write-Change 'node-red recreated with a correct flows.json mount'
                } else {
                    Invoke-Docker -Arguments @('restart', $NodeRedName) -Capture | Out-Null
                    $deadline = (Get-Date).AddSeconds(90)
                    do {
                        Start-Sleep -Seconds 3
                        $ready = (Get-HttpStatus "http://localhost:$nodeRedPort/")
                    } while ((Get-Date) -lt $deadline -and $ready -ne 200)
                    Write-Change 'node-red restarted with the rebuilt flow'
                }
            }
        }
    } else {
        Write-Ok 'flow file already mounted (use -ForceFlow to rebuild)'
    }
}

# ---------------------------------------------------------------------------
# 9. tunnel + webhooks
# ---------------------------------------------------------------------------
Write-Step '9/10  ngrok tunnel and ERPNext webhooks'

function Get-PublicUrl {
    foreach ($port in @($ngrokApiPort, 4040) | Select-Object -Unique) {
        try {
            $t = Invoke-RestMethod -Uri "http://127.0.0.1:$port/api/tunnels" -TimeoutSec 4
            $u = ($t.tunnels | Where-Object { $_.public_url } | Select-Object -First 1).public_url
            if ($u) { return $u }
        } catch { }
    }
    return $null
}

$publicUrl = Get-PublicUrl
if ($SkipTunnel) {
    Write-Skip 'ngrok skipped (-SkipTunnel) - the three outbound webhooks stay unwired'
} elseif (-not $publicUrl -and -not $VerifyOnly) {
    $ngrokExe = (Get-Command ngrok -ErrorAction SilentlyContinue).Source
    if (-not $ngrokExe -and $env:OS -eq 'Windows_NT') {
        $ngrokExe = Get-ChildItem 'C:\Program Files\WindowsApps\ngrok.ngrok_*' -Filter 'ngrok.exe' -ErrorAction SilentlyContinue |
            Sort-Object FullName -Descending | Select-Object -First 1 -ExpandProperty FullName
    }
    if ($ngrokExe) {
        $cacheDir = Join-Path $DemoDir '.cache'
        New-Item -ItemType Directory -Force -Path $cacheDir | Out-Null
        Write-Info "starting ngrok http localhost:$nodeRedPort"
        $ngrokArgs = @('http', $nodeRedPort, '--log', 'stdout')
        $ngrokStdout = Join-Path $cacheDir 'ngrok.log'
        $ngrokStderr = Join-Path $cacheDir 'ngrok.err.log'
        if ($env:OS -eq 'Windows_NT') {
            Start-Process -FilePath $ngrokExe -ArgumentList $ngrokArgs `
                -WindowStyle Hidden -RedirectStandardOutput $ngrokStdout `
                -RedirectStandardError $ngrokStderr | Out-Null
        } else {
            Start-Process -FilePath $ngrokExe -ArgumentList $ngrokArgs `
                -RedirectStandardOutput $ngrokStdout `
                -RedirectStandardError $ngrokStderr | Out-Null
        }
        $deadline = (Get-Date).AddSeconds(60)
        do { Start-Sleep -Seconds 4; $publicUrl = Get-PublicUrl } while ((Get-Date) -lt $deadline -and -not $publicUrl)
        if ($publicUrl) { Write-Change "tunnel started: $publicUrl" }
    } else {
        Write-Skip 'no ngrok binary found - webhooks stay off (core demo unaffected)'
    }
}

if (-not $publicUrl) {
    Write-Skip 'no ngrok tunnel - the three ERPNext webhooks stay off (core demo unaffected)'
} elseif ($SkipTunnel) {
    Write-Skip 'webhook wiring skipped (-SkipTunnel)'
} else {
    Write-Ok "tunnel $publicUrl -> localhost:$nodeRedPort"

    $hooks = @(
        @{ Doctype = 'Delivery Note';        Event = 'on_submit'; Path = '/delivery-note' },
        @{ Doctype = 'Stock Entry';          Event = 'on_submit'; Path = '/stock-entry' },
        @{ Doctype = 'Stock Reconciliation'; Event = 'on_submit'; Path = '/stock-recon' }
    )

    # Read current state with the (now valid) token.
    $current = $null
    if ($erpToken) {
        try {
            $current = (Invoke-RestMethod -Uri "http://localhost:$erpPort/api/resource/Webhook?fields=%5B%22name%22%2C%22webhook_doctype%22%2C%22webhook_docevent%22%2C%22request_url%22%2C%22enabled%22%5D&limit_page_length=50" `
                -Headers @{ Authorization = "token $erpToken" } -TimeoutSec 25).data
        } catch { }
    }

    $needWire = $false
    if (-not $current) { $needWire = $true }
    else {
        foreach ($h in $hooks) {
            $row = $current | Where-Object { $_.webhook_doctype -eq $h.Doctype -and $_.webhook_docevent -eq $h.Event } | Select-Object -First 1
            if (-not $row) { $needWire = $true; break }
            if ($row.request_url -ne "$publicUrl$($h.Path)" -or -not $row.enabled) { $needWire = $true; break }
        }
    }

    if ($VerifyOnly) {
        if (-not $current) { Write-Fail 'webhook records unreadable' }
        else {
            foreach ($h in $hooks) {
                $row = $current | Where-Object { $_.webhook_doctype -eq $h.Doctype -and $_.webhook_docevent -eq $h.Event } | Select-Object -First 1
                if (-not $row) { Write-Fail "webhook missing: $($h.Doctype)" }
                elseif ($row.request_url -ne "$publicUrl$($h.Path)") { Write-Fail "webhook $($h.Doctype) -> $($row.request_url) (stale)" }
                elseif (-not $row.enabled) { Write-Fail "webhook $($h.Doctype) disabled" }
                else { Write-Ok "webhook $($h.Doctype) -> $($h.Path)" }
            }
        }
    } elseif ($needWire) {
        $tmpScript = '/tmp/scripts/fix-wire-webhooks.sh'
        Invoke-BenchRoot 'mkdir -p /tmp/scripts' | Out-Null
        Invoke-Docker -Arguments @('cp', $WhScript, "${BenchName}:$tmpScript") -Capture | Out-Null
        Invoke-BenchRoot "chown frappe:frappe $tmpScript" | Out-Null
        $wire = (Invoke-Bench "SITE_NAME=$siteName bash $tmpScript $publicUrl" -Capture).Output
        if ($wire -match 'webhooks configured and enabled') {
            Write-Change "3 webhooks pointed at $publicUrl"
        } else {
            Write-Fail "webhook wiring failed: $($wire.Trim())"
        }
    } else {
        Write-Ok '3 webhooks already current'
    }

    foreach ($h in $hooks) {
        $code = Get-HttpStatus "$publicUrl$($h.Path)" -Method 'POST' -Body '{}' `
            -Headers @{ 'ngrok-skip-browser-warning' = '1' }
        if ($code -eq 200) { Write-Ok "tunnel POST $($h.Path) -> 200" }
        else { Write-Fail "tunnel POST $($h.Path) -> $code" }
    }
}

# ---------------------------------------------------------------------------
# 9b. demo catalogue (go-kart) - converge step
# ---------------------------------------------------------------------------
# The `seed_demo_manufacturing` patch used to DELETE these five items on every
# migrate, so the kart vanished on any rebuild. It no longer does (see
# apps/barcode/barcode_shrdc/demo.py), but a restored dump still
# carries no kart, so converge has to be able to put it back. The seeder is
# idempotent - it reports SKIPPED when everything is already in place.
Write-Step '9b/10  demo catalogue (go-kart items + BOM)'
$gokartScript = Join-Path $OpsDir 'scripts\seed-gokart-demo.py'
if (Test-Path $gokartScript) {
    $tmpSeed = '/tmp/scripts/seed-gokart-demo.py'
    Invoke-BenchRoot 'mkdir -p /tmp/scripts' | Out-Null
    Invoke-Docker -Arguments @('cp', $gokartScript, "${BenchName}:$tmpSeed") -Capture | Out-Null
    Invoke-BenchRoot "chown frappe:frappe $tmpSeed" | Out-Null
    $seedTxt = ((Invoke-Bench "cd /home/frappe/frappe-bench && SITE_NAME=$siteName ./env/bin/python $tmpSeed" -Capture).Output | Out-String)
    if ($seedTxt -match 'go-kart demo seed: OK') {
        $seedWrites = @($seedTxt -split "`n" | Where-Object { $_ -match '^\s+(CREATED|UPDATED)\s' })
        if ($seedWrites.Count -gt 0) {
            Write-Change "go-kart catalogue converged ($($seedWrites.Count) record(s) created or updated)"
        } else {
            Write-Ok 'go-kart catalogue already current (GO-KART + BOM present)'
        }
    } else {
        Write-Fail "go-kart seeding failed: $($seedTxt.Trim())"
    }
} else {
    Write-Fail "go-kart seeder missing: $gokartScript"
}

# 9c. MES demo data: Voltra P1 items, BOMs, workstations, demo work orders and
# job cards, plus the go-kart cell, routed BOM, stock and an open go-kart order.
# Runs after 9b because the go-kart cell needs the GO-KART items. Idempotent.
Write-Step '9c/10  MES demo data (items, BOMs, workstations, work orders, job cards)'
$mesDir = Join-Path $DemoDir 'erpnext-copilot\mes'
$mesScript = Join-Path $OpsDir 'scripts\seed-mes-demo.sh'
if ((Test-Path $mesScript) -and (Test-Path $mesDir)) {
    Invoke-BenchRoot 'rm -rf /tmp/mes-seed && mkdir -p /tmp/mes-seed/setup /tmp/mes-seed/sites /tmp/scripts' | Out-Null
    foreach ($f in @('seed_mes.py', 'products.yaml', 'setup\gokart_setup.py', 'sites\p1-shah-alam.yaml')) {
        Invoke-Docker -Arguments @('cp', (Join-Path $mesDir $f), "${BenchName}:/tmp/mes-seed/$($f -replace '\\', '/')") -Capture | Out-Null
    }
    Invoke-Docker -Arguments @('cp', $mesScript, "${BenchName}:/tmp/scripts/seed-mes-demo.sh") -Capture | Out-Null
    Invoke-BenchRoot 'chown -R frappe:frappe /tmp/mes-seed /tmp/scripts/seed-mes-demo.sh' | Out-Null
    $mesTxt = ((Invoke-Bench "SITE_NAME=$siteName bash /tmp/scripts/seed-mes-demo.sh /tmp/mes-seed" -Capture).Output | Out-String)
    if ($mesTxt -match 'MES demo seed: OK') {
        Write-Ok (($mesTxt -split "`n" | Where-Object { $_ -match '^seed-mes: items' } | Select-Object -Last 1).Trim())
    } else {
        Write-Fail "MES demo seeding failed: $($mesTxt.Trim())"
    }
} else {
    Write-Fail "MES seeder missing: $mesScript or $mesDir"
}

# ---------------------------------------------------------------------------
# 10. verify
# ---------------------------------------------------------------------------
Write-Step '10/10  verification'

$erpPing = Get-HttpStatus "http://localhost:$erpPort/api/method/ping"
if ($erpPing -eq 200) { Write-Ok "ERPNext   http://localhost:$erpPort" } else { Write-Fail "ERPNext -> $erpPing" }

$plannerOk = $false
try {
    $h = Invoke-RestMethod "http://localhost:$plannerPort/api/health" -TimeoutSec 10
    $plannerOk = [bool]$h.status
} catch { $plannerOk = $false }
if (-not $plannerOk) { $plannerOk = ((Get-HttpStatus "http://localhost:$plannerPort/api/health") -eq 200) }
if ($plannerOk) { Write-Ok "Planner   http://localhost:$plannerPort" } else { Write-Fail "Planner on :$plannerPort not healthy" }

$nrRoot = Get-HttpStatus "http://localhost:$nodeRedPort/"
if ($nrRoot -eq 200) { Write-Ok "Node-RED  http://localhost:$nodeRedPort" } else { Write-Fail "Node-RED -> $nrRoot" }

try {
    $flow = Invoke-RestMethod "http://localhost:$nodeRedPort/flows" -TimeoutSec 15
    $nrIn = @($flow | Where-Object { $_.type -eq 'http in' }).Count
    if ($flow.Count -ge 40 -and $nrIn -ge 3) { Write-Ok "flow deployed: $($flow.Count) nodes, $nrIn http endpoints" }
    else { Write-Fail "flow looks incomplete: $($flow.Count) nodes, $nrIn endpoints" }
} catch { Write-Fail 'cannot read /flows' }

foreach ($p in @('/delivery-note', '/stock-entry', '/stock-recon')) {
    $c = Get-HttpStatus "http://localhost:$nodeRedPort$p" -Method 'POST' -Body '{}'
    if ($c -eq 200) { Write-Ok "local POST $p -> 200" } else { Write-Fail "local POST $p -> $c" }
}

if ($erpToken) {
    if (Test-ApiToken $erpToken) { Write-Ok 'ERPNext API token authenticates' } else { Write-Fail 'ERPNext API token rejected' }
}

# ---------------------------------------------------------------------------
# summary
# ---------------------------------------------------------------------------
Write-Host ''
Write-Host ('=' * 74) -ForegroundColor $(if ($script:Issues.Count -eq 0) { 'Green' } else { 'Red' })
if ($script:Issues.Count -eq 0 -and $script:Optional.Count -eq 0) {
    Write-Host '  SETUP COMPLETE - all checks pass' -ForegroundColor Green
} elseif ($script:Issues.Count -eq 0) {
    Write-Host '  SETUP COMPLETE (core demo) - optional integrations skipped' -ForegroundColor Green
} else {
    Write-Host "  SETUP INCOMPLETE - $($script:Issues.Count) problem(s)" -ForegroundColor Red
}
Write-Host ('=' * 74) -ForegroundColor $(if ($script:Issues.Count -eq 0) { 'Green' } else { 'Red' })
Write-Host "  ERPNext   : http://localhost:$erpPort   (Administrator / admin, site '$siteName')"
Write-Host "  Planner   : http://localhost:$plannerPort"
Write-Host "  Node-RED  : http://localhost:$nodeRedPort"
Write-Host "  ngrok API : http://localhost:$ngrokApiPort"
if ($publicUrl) { Write-Host "  Public    : $publicUrl" }
if ($script:Fixed.Count -gt 0) {
    Write-Host ''
    Write-Host '  changes made:'
    $script:Fixed | ForEach-Object { Write-Host "    - $_" -ForegroundColor Yellow }
}
if ($script:Issues.Count -gt 0) {
    Write-Host ''
    Write-Host '  outstanding:'
    $script:Issues | ForEach-Object { Write-Host "    - $_" -ForegroundColor Red }
}
if ($script:Optional.Count -gt 0) {
    Write-Host ''
    Write-Host '  skipped (optional - the core demo still works):'
    $script:Optional | ForEach-Object { Write-Host "    - $_" -ForegroundColor DarkGray }
}
Write-Host ''

# ---------------------------------------------------------------------------
# 11. optional: hand off to the erpnext-planner agent (custom doctypes)
# ---------------------------------------------------------------------------
$launchPlanner = $false
if (-not $VerifyOnly -and $script:Issues.Count -eq 0) {
    if ($Planner) {
        $launchPlanner = $true
    } elseif (-not $NonInteractive) {
        $answer = Read-Host 'Launch the erpnext-planner agent to design custom doctypes? [y/N]'
        if ($answer -match '^(y|yes)$') { $launchPlanner = $true }
    }
}

if ($launchPlanner) {
    $oc = Get-Command opencode -ErrorAction SilentlyContinue
    if (-not $oc) {
        Write-Warn 'opencode is not on PATH - install it (npm i -g opencode-ai), then run: opencode . --agent erpnext-planner'
    } else {
        Write-Host ''
        Write-Host 'Opening opencode with the erpnext-planner agent (it will start the interview).' -ForegroundColor Cyan
        Write-Host 'Answer the questions, review the Spec + Impact Matrix, then reply "approved" to begin coding.' -ForegroundColor Cyan
        $prevEap = $ErrorActionPreference
        $ErrorActionPreference = 'Continue'
        try {
            & opencode $DemoDir --agent erpnext-planner --prompt 'Start a new ERPNext customization: run your interview protocol, then produce the Requirements Spec + Impact Matrix + Implementation Plan and wait for my approval.'
        } finally {
            $ErrorActionPreference = $prevEap
        }
    }
}

if ($script:Issues.Count -gt 0) { exit 1 }
exit 0
