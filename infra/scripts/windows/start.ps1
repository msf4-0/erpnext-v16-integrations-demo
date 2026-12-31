<#
.SYNOPSIS
    One command to go from a fresh clone to a running comp_demo.

.DESCRIPTION
    This is the entry point for someone who has never seen the project. It does
    the minimum needed to get a working demo, in the order that actually works:

      1. create .env from .env.example when it is missing
      2. `docker compose create`      (pulls the bench image, or builds it once)
      3. start db + redis, wait for the database to be healthy
      4. run the one-shot `seed` service, wait for the restore to finish
      5. start bench / node-red / metabase / planner, wait for ERPNext to answer
      6. run `setup.ps1 -NonInteractive -SkipTunnel` to mint the API tokens and
         start the background jobs (skips Shopify and ngrok, which are optional)

    Shopify and ngrok are deliberately optional here: a colleague with no store
    and no tunnel still gets a complete local demo. Run `setup.ps1` again later
    after filling SHOPIFY_* in .env to switch those on.

.PARAMETER NoWiring
    Stop after the site answers. Skips the setup.ps1 converge (tokens + jobs), so
    the planner will return 401 until you run setup.ps1 yourself.

.PARAMETER Pull
    Force a re-pull of the published bench image, even when it is already on
    this machine. Pulling is the default on a first run; use -NoPull to skip it.

.PARAMETER NoPull
    Never contact GHCR: use a local image if present, otherwise build it.

.PARAMETER Recreate
    Recreate the stateless containers (node-red, metabase, planner). Volumes are
    never deleted by this script.

.PARAMETER NoBuild
    Use the local/pulled bench image even when it is older than this checkout
    (by default a stale image is rebuilt once, 25-40 minutes).

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File .\infra\scripts\windows\start.ps1

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File .\infra\scripts\windows\start.ps1 -NoWiring
#>
param(
    [switch]$NoWiring,
    [switch]$Pull,
    [switch]$NoPull,
    [switch]$Recreate,
    [switch]$NoBuild
)

# 'Continue', not 'Stop': under Windows PowerShell 5.1 a native command's stderr
# redirected with 2>&1 becomes an ErrorRecord, and with 'Stop' the very first
# harmless docker message ("No such container", pull progress) aborts the whole
# run. Every native call below checks $LASTEXITCODE explicitly instead.
$ErrorActionPreference = 'Continue'
$Root = Split-Path -Parent (Split-Path -Parent (Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)))
Set-Location $Root
$ComposeFile = Join-Path $Root 'compose\full.yml'
$EnvPath     = Join-Path $Root '.env'
$VersionsPath = Join-Path $Root 'versions.env'
$FlowPath    = Join-Path $Root 'integrations\node-red\flows.json'

# Run child PowerShell with the SAME host that launched this script. Pinning
# `powershell.exe` silently forces Windows PowerShell 5.1 even when the caller is
# PowerShell 7, and 5.1 does two things that break this installer:
#   * with $ErrorActionPreference='Stop', one ordinary stderr line from `docker`
#     (e.g. "No such image") becomes a TERMINATING error;
#   * an empty or $null native argument is dropped, so
#     `--shopify-token $null --site frontend` reaches the program as
#     [--shopify-token, --site, frontend] and build-flows.py exits 2.
$HostExe = (Get-Process -Id $PID).Path

function Say([string]$m)  { Write-Host "  ...   $m" }
function Ok([string]$m)   { Write-Host "  OK    $m" -ForegroundColor Green }
function Warn([string]$m) { Write-Host "  WARN  $m" -ForegroundColor Yellow }
function Fail([string]$m) { Write-Host "  FAIL  $m" -ForegroundColor Red }

function Read-Env([string]$Path) {
    $map = @{}
    if (Test-Path $Path) {
        foreach ($line in Get-Content $Path) {
            if ($line -match '^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)$') {
                $map[$Matches[1]] = $Matches[2].Trim()
            }
        }
    }
    return $map
}

Write-Host ''
Write-Host ('=' * 74) -ForegroundColor DarkCyan
Write-Host '  comp_demo - start' -ForegroundColor Cyan
Write-Host ('=' * 74) -ForegroundColor DarkCyan

# ---------------------------------------------------------------------------
# 1. prerequisites
# ---------------------------------------------------------------------------
if (-not (Test-Path $ComposeFile)) { Fail "no compose\full.yml in $Root"; exit 1 }
$v = & docker version --format '{{.Server.Version}}' 2>&1
if ($LASTEXITCODE -ne 0) {
    Fail 'Docker engine is not reachable. Start Docker Desktop, wait for "Engine running", then rerun.'
    exit 1
}
Ok "docker engine $v"

if (-not (Test-Path $EnvPath)) {
    Copy-Item (Join-Path $Root '.env.example') $EnvPath -Force -ErrorAction Stop
    Ok '.env created from .env.example (no secrets needed for the local demo)'
} else {
    Ok '.env present'
}
if (-not (Test-Path $VersionsPath)) { Fail "no versions.env in $Root - it pins ERPNEXT_BASE / MARIADB / NODE_RED / METABASE"; exit 1 }
# Every compose call needs BOTH env files: the stack requires ERPNEXT_BASE,
# MARIADB, NODE_RED and METABASE from versions.env and aborts with
# "required variable ERPNEXT_BASE is missing" without it.
# NOTE: no --project-directory here on purpose - Compose resolves `include:`
# entries against the project directory, and an explicit --project-directory
# pointing at the repo root would make full.yml's `../docker-compose.yml`
# resolve OUTSIDE the repo. Without the flag the default (the main file's
# directory) applies and everything resolves; core + fragment paths are
# resolved against their own files.
$Compose = @('compose', '--env-file', $EnvPath, '--env-file', $VersionsPath, '-f', $ComposeFile)
$cfg = Read-Env $EnvPath
$Project  = if ($cfg['COMPOSE_PROJECT_NAME']) { $cfg['COMPOSE_PROJECT_NAME'] } else { 'comp_demo' }
$ErpPort  = if ($cfg['ERPNEXT_PORT'])  { $cfg['ERPNEXT_PORT'] }  else { '8000' }
$NrPort   = if ($cfg['NODE_RED_PORT']) { $cfg['NODE_RED_PORT'] } else { '1880' }
$PlanPort = if ($cfg['SCHEDULER_PORT']) { $cfg['SCHEDULER_PORT'] } else { '3001' }
$MbPort   = if ($cfg['METABASE_PORT']) { $cfg['METABASE_PORT'] } else { '3005' }
$Site     = if ($cfg['SITE_NAME'])     { $cfg['SITE_NAME'] } else { 'frontend' }
$BenchName = "$Project-bench-1"

# Compose must be given BOTH files. versions.env carries the mandatory image pins
# (the compose files use ${VAR:?...} for ERPNEXT_BASE / MARIADB / NODE_RED /
# METABASE, which is a hard failure, not a warning) and .env carries the secrets
# and paths. Naming either --env-file REPLACES the implicit .env load, so both are
# passed explicitly - the same pair, in the same order, that setup.ps1 builds.
# Keeping it in one array is what stops the two scripts from drifting apart again.
$ComposeArgs = @(
    'compose', '-p', $Project,
    '--env-file', $EnvPath,
    '--env-file', $VersionsPath,
    '-f', $ComposeFile
)
function Invoke-Compose([string[]]$Arguments) {
    # Out-Host, not a plain call: compose's own output must reach the console but
    # must NOT land in the success stream, or `if ((Invoke-Compose ...) -ne 0)`
    # would be comparing an array of output lines against 0 and always "fail".
    & docker @ComposeArgs @Arguments | Out-Host
    return $LASTEXITCODE
}

# ---------------------------------------------------------------------------
# 2. containers
# ---------------------------------------------------------------------------
$existing = (& docker ps -a --format '{{.Names}}') 2>&1

# The bench image is the only slow first-run step (25-40 min to build).
# pull-bench.ps1 tries GHCR, then the public GitHub Release bundle (~1 GB, no
# account needed), and only gives up when both fail - then compose builds.
$LocalTag  = 'comp_demo-bench:v16'
$haveImage = $false
& docker image inspect $LocalTag *> $null
if ($LASTEXITCODE -eq 0) { $haveImage = $true }

$pullScript = Join-Path $PSScriptRoot 'pull-bench.ps1'
if (-not $NoPull -and (-not $haveImage -or $Pull)) {
    $pullArgs = @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', $pullScript)
    if ($Pull) { $pullArgs += '-Force' }
    & $HostExe @pullArgs
    $pullRc = $LASTEXITCODE
    & docker image inspect $LocalTag *> $null
    if ($LASTEXITCODE -eq 0) { $haveImage = $true; Ok 'bench image ready' }
    elseif ($pullRc -eq 2) { Warn 'no prebuilt image available - a local build will be used' }
} elseif ($haveImage) {
    Ok "bench image present locally ($LocalTag)"
} else {
    Say 'skipping the image fetch (-NoPull) - a local build will be used'
}

# A pulled or long-lived local image can predate this checkout (the published
# v16.3 image fails the seed of current main). Compare the files the seed and
# the site depend on; a mismatch means "rebuild", not "hope".
function Get-StaleImageReasons {
    $reasons = @()
    $pairs = [ordered]@{ '/usr/local/bin/install-all-apps.sh' = 'ops/scripts/install-all-apps.sh' }
    $appDirs = [ordered]@{
        barcode_shrdc = 'apps/barcode'; shopify = 'apps/shopify'
        item_tracking = 'apps/item-tracking'; metabase_integration = 'apps/metabase-integration'; my_invois = 'apps/my-invois'
    }
    foreach ($app in $appDirs.Keys) {
        foreach ($f in @('hooks.py', '__init__.py')) {
            $pairs["/home/frappe/frappe-bench/apps/$app/$app/$f"] = "$($appDirs[$app])/$app/$f"
        }
    }
    $inImage = @{}
    $listing = (& docker run --rm --entrypoint sh $LocalTag -c ("sha256sum " + (($pairs.Keys) -join ' ') + " 2>/dev/null; echo apps.txt:; cat /home/frappe/frappe-bench/sites/apps.txt") 2>&1)
    foreach ($line in $listing) {
        if ("$line" -match '^([0-9a-f]{64})\s+(\S+)$') { $inImage[$Matches[2]] = $Matches[1] }
    }
    foreach ($imgPath in $pairs.Keys) {
        $repoPath = Join-Path $Root $pairs[$imgPath]
        if (-not (Test-Path $repoPath)) { continue }
        $want = (Get-FileHash -LiteralPath $repoPath -Algorithm SHA256).Hash.ToLower()
        if (-not $inImage.ContainsKey($imgPath)) { $reasons += "missing in image: $imgPath" }
        elseif ($inImage[$imgPath] -ne $want) { $reasons += "differs from checkout: $($pairs[$imgPath])" }
    }
    if (-not (($listing -join "`n") -match '(?m)^item_tracking\s*$')) { $reasons += 'image sites/apps.txt does not list the custom apps' }
    return $reasons
}

if ($haveImage) {
    $stale = @(Get-StaleImageReasons)
    if ($stale.Count -eq 0) {
        Ok 'bench image matches this checkout'
    } elseif ($NoBuild) {
        Warn "bench image is older than this checkout ($($stale.Count) differences) - kept because of -NoBuild"
        $stale | Select-Object -First 5 | ForEach-Object { Warn "  $_" }
    } else {
        Warn "bench image is older than this checkout ($($stale.Count) differences) - rebuilding it once (25-40 min)"
        $stale | Select-Object -First 5 | ForEach-Object { Warn "  $_" }
        & docker @Compose build bench
        if ($LASTEXITCODE -ne 0) { Fail 'docker compose build bench failed - see the output above (rerun with -NoBuild to keep the old image)'; exit 1 }
        Ok 'bench image rebuilt from this checkout'
    }
}

# Node-RED bind-mounts the flow FILE. If it does not exist when the container is
# created, Docker creates a DIRECTORY with that name and every later start fails
# with "not a directory". Make sure a real file is there before any create.
$cfgFlows = $cfg['FLOWS_PATH']
$FlowsFile = if ($cfgFlows) { $cfgFlows } else { Join-Path $Root 'integrations/node-red/flows.json' }
if (-not [IO.Path]::IsPathRooted($FlowsFile)) { $FlowsFile = Join-Path $Root $FlowsFile }
if (Test-Path -LiteralPath $FlowsFile -PathType Container) {
    if (@(Get-ChildItem -LiteralPath $FlowsFile -Force).Count -eq 0) {
        Remove-Item -LiteralPath $FlowsFile -Force
        Warn "removed the empty directory Docker created at $FlowsFile"
    } else {
        Fail "$FlowsFile is a non-empty directory - move it away so the Node-RED flow file can be created"; exit 1
    }
}
if (-not (Test-Path -LiteralPath $FlowsFile -PathType Leaf)) {
    New-Item -ItemType Directory -Force -Path (Split-Path -Parent $FlowsFile) | Out-Null
    [IO.File]::WriteAllText($FlowsFile, "[]`n")
    Ok 'wrote a placeholder flows.json (setup.ps1 builds the real flow)'
}

# If the containers are gone but host backups exist, this run will restore the
# seed snapshot - i.e. everything newer than the dump disappears. Say so first.
$backupDir = Join-Path $Root 'backups'
$volumes = (& docker volume ls --format '{{.Name}}') 2>&1
if (-not ($volumes -match [regex]::Escape("${Project}_db_data")) -and (Test-Path $backupDir) -and
    ((Get-ChildItem $backupDir -Directory | Measure-Object).Count -gt 0)) {
    Warn 'the db_data volume is gone but host backups exist:'
    Warn 'this run will restore data/seeds/frontend-database.sql.gz, which is older than those backups.'
    Warn "to keep your data, restore instead:  powershell -File .\infra\scripts\windows\restore.ps1 -Backup <name>"
    $answer = Read-Host 'continue and seed a fresh site? [y/N]'
    if ($answer -notmatch '^(y|yes)$') { Fail 'aborted before touching volumes'; exit 1 }
}

# --- the Node-RED flow file must exist BEFORE the container is created ------
# node-red bind-mounts ${FLOWS_PATH:-./integrations/node-red/flows.json} onto
# /data/flows.json, which the image ships as a FILE. When the host path is
# missing, Docker creates it as a DIRECTORY and the container then refuses to
# start: "not a directory: Are you trying to mount a directory onto a file".
# flows.json is git-ignored (.gitignore:9), so on a fresh clone it is ALWAYS
# missing at this point. Write a valid empty flow now; setup.ps1 step 8 rebuilds
# it for real later (and -ForceFlow is passed so it does not mistake this
# stand-in for a healthy mounted flow).
$flowPlaceholder = $false
$flowHost = if ($cfg['FLOWS_PATH']) { $cfg['FLOWS_PATH'] } else { $FlowPath }
if (Test-Path $flowHost -PathType Container) {
    Fail "$flowHost is a directory, not a file - an earlier run mounted a missing file."
    Fail "Remove it (rd `"$flowHost`") and rerun; the flow will be rebuilt."
    exit 1
}
if (-not (Test-Path $flowHost)) {
    New-Item -ItemType Directory -Force -Path (Split-Path -Parent $flowHost) | Out-Null
    [System.IO.File]::WriteAllText($flowHost, "[]`n", (New-Object System.Text.UTF8Encoding($false)))
    $flowPlaceholder = $true
    Ok "created an empty flow file at $flowHost so the container mount is a file"
}

if (-not ($existing -match [regex]::Escape($BenchName))) {
    if (-not $haveImage) {
        Warn 'the bench image is still not on this machine - the first run builds it once (25-40 minutes, ~3 GB)'
    }
    Say 'docker compose create'
    if ((Invoke-Compose @('create')) -ne 0) { Fail 'docker compose create failed - see the output above'; exit 1 }
}

if ($Recreate) {
    Say 'recreating node-red and planner (volumes untouched)'
    Invoke-Compose @('rm', '-sf', 'node-red', 'scheduler') | Out-Null
    Invoke-Compose @('create', 'node-red', 'scheduler') | Out-Null
}

# Already serving? Then this is a restart, not a first run.
$already = $false
try {
    $ping = Invoke-WebRequest "http://localhost:$ErpPort/api/method/ping" -UseBasicParsing -TimeoutSec 5
    $already = ($ping.StatusCode -eq 200)
} catch { $already = $false }

if (-not $already) {
    # db + redis first: the seeder and bench both need them up before they start.
    Say 'starting database and redis'
    & docker start "$Project-db-1" "$Project-redis-cache-1" "$Project-redis-queue-1" 2>&1 | Out-Null

    # A first boot initialises the MariaDB datadir before it accepts TCP; that
    # took 4.5 min on an HDD, so 150 s aborted perfectly healthy fresh installs.
    Say 'waiting for the database (first boot: up to ~10 min on a slow disk)'
    $deadline = (Get-Date).AddSeconds(600)
    do {
        Start-Sleep -Seconds 3
        $health = (& docker inspect -f '{{if .State.Health}}{{.State.Health.Status}}{{else}}none{{end}}' "$Project-db-1") 2>&1
    } while ((Get-Date) -lt $deadline -and "$health" -ne 'healthy')
    if ("$health" -ne 'healthy') { Fail "database did not become healthy ($health)"; exit 1 }
    Ok 'database healthy'

    # The seed service restores the demo dump. It is a run-once container, so a
    # previous successful run means "already seeded" - do not restore twice.
    $seedState = (& docker inspect -f '{{.State.Status}} {{.State.ExitCode}}' "$Project-seed-1" 2>$null) 2>&1
    if ("$seedState" -match '^exited 0') {
        Ok 'seed already completed - site data present'
    } else {
        Say 'seeding the demo database (one time: ~5-6 min on an SSD, 90+ min on an HDD)'
        & docker start "$Project-seed-1" 2>&1 | Out-Null
        $deadline = (Get-Date).AddSeconds(10800)
        do {
            Start-Sleep -Seconds 5
            $seedState = (& docker inspect -f '{{.State.Status}} {{.State.ExitCode}}' "$Project-seed-1" 2>$null) 2>&1
        } while ((Get-Date) -lt $deadline -and "$seedState" -match '^(running|created|restarting)')
        if ("$seedState" -match '^running') {
            Fail "seed is still running after 3 h - it has not failed; rerun this script to keep waiting (docker logs -f $Project-seed-1)"
            exit 1
        }
        if ("$seedState" -notmatch '^exited 0') {
            Fail "seed did not finish cleanly ($seedState). Inspect: docker logs $Project-seed-1"
            exit 1
        }
        Ok 'site restored'
    }

    Say 'starting bench, node-red, metabase, planner'
    & docker start $BenchName "$Project-node-red-1" 2>&1 | Out-Null
    & docker start "$Project-metabase-1" "$Project-scheduler-1" 2>&1 | Out-Null

    $deadline = (Get-Date).AddSeconds(300)
    $ok = $false
    do {
        Start-Sleep -Seconds 5
        try {
            $r = Invoke-WebRequest "http://localhost:$ErpPort/api/method/ping" -UseBasicParsing -TimeoutSec 10
            $ok = ($r.StatusCode -eq 200)
        } catch { $ok = $false }
    } while ((Get-Date) -lt $deadline -and -not $ok)

    if (-not $ok) {
        # Classic fresh-volume symptom: bench serve started before the site existed.
        Warn 'ERPNext is not answering yet - restarting the bench container once'
        & docker restart $BenchName | Out-Null
        $deadline = (Get-Date).AddSeconds(180)
        do {
            Start-Sleep -Seconds 5
            try {
                $r = Invoke-WebRequest "http://localhost:$ErpPort/api/method/ping" -UseBasicParsing -TimeoutSec 10
                $ok = ($r.StatusCode -eq 200)
            } catch { $ok = $false }
        } while ((Get-Date) -lt $deadline -and -not $ok)
    }
    if (-not $ok) { Fail "ERPNext did not answer on :$ErpPort - check: docker logs $BenchName"; exit 1 }
}
Ok "ERPNext answers on http://localhost:$ErpPort"

# ---------------------------------------------------------------------------
# 3. tokens, background jobs, verification
# ---------------------------------------------------------------------------
if (-not $NoWiring) {
    Say 'wiring tokens and background jobs (setup.ps1 -NonInteractive -SkipTunnel)'
    $setupArgs = @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', (Join-Path $PSScriptRoot 'setup.ps1'), '-NonInteractive', '-SkipTunnel')
    if ($flowPlaceholder) {
        # The file on disk is the empty stand-in written above, not a real flow:
        # force step 8 to rebuild it with the tokens this run just minted.
        $setupArgs += '-ForceFlow'
    }
    & $HostExe @setupArgs
    if ($LASTEXITCODE -ne 0) {
        Warn "setup.ps1 reported problems (exit $LASTEXITCODE). The site still runs; see 'outstanding' above."
    }
} else {
    Warn 'skipped token wiring (-NoWiring) - the planner API will answer 401 until setup.ps1 runs'
}

# ---------------------------------------------------------------------------
# 4. what to do next
# ---------------------------------------------------------------------------
Write-Host ''
Write-Host ('=' * 74) -ForegroundColor Green
Write-Host '  READY' -ForegroundColor Green
Write-Host ('=' * 74) -ForegroundColor Green
Write-Host "  ERPNext   http://localhost:$ErpPort    Administrator / admin  (site '$Site')"
Write-Host "            http://localhost:$ErpPort    demo@compdemo.local / demo  (non-admin)"
Write-Host "  Planner   http://localhost:$PlanPort"
Write-Host "  Node-RED  http://localhost:$NrPort"
Write-Host "  Metabase  http://localhost:$MbPort"
Write-Host ''
Write-Host '  optional integrations (off until configured):'
Write-Host '    Shopify  fill SHOPIFY_* in .env, then: .\setup.ps1'
Write-Host '    ngrok    install + "ngrok config add-authtoken <token>", then: .\setup.ps1'
Write-Host '  health check (read only):  .\setup.ps1 -VerifyOnly'
Write-Host ''
