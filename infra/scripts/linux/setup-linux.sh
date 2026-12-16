#!/usr/bin/env bash
# ---------------------------------------------------------------------------
# setup-linux.sh - converge an existing comp_demo stack (Linux/macOS)
#
# Bash port of setup.ps1. `up-linux.sh` builds the stack from zero; this is the
# *converge* step you run on every later session: make an existing (or
# half-broken) stack match .env, and prove it. Safe to run any number of times.
#
# What it reconciles, in order:
#   1. preflight  - docker engine, python, project files, .env policy
#   2. .env       - absolute paths and stale secrets self-heal to this folder
#   3. rebuild    - optional (--full): backup, then delegate to up-linux.sh
#   4. containers - created + started one service at a time
#   5. bench      - site present (seeded from seed/ when the volume is empty),
#                   every app installed AND its DocTypes synced, .env-level
#                   config (server_script_enabled, disable_async, setup_complete,
#                   desk home page), the MariaDB grant, app asset links
#   5b. jobs      - Frappe scheduler + worker, scheduler switch, job registry
#   5c. desk      - Workspaces for barcode_shrdc / item_tracking
#   6. ERPNext    - Administrator API token validated; rotated if it 401s
#   7. Shopify    - 24 h Admin API token minted from client credentials
#   8. Node-RED   - flows.json rebuilt with live tokens, container remounted
#                   when its bind mount points at a stale path
#   9. tunnel     - ngrok up, public URL read back from the agent API
#   9b/9c. demo   - go-kart catalogue and MES demo data (idempotent seeders)
#  10. verify     - HTTP checks local and through the tunnel
#
# Exit codes: 0 = all checks pass, 1 = something is still broken.
#
# Differences from setup.ps1, both deliberate:
#   * the compose project comes from COMPOSE_PROJECT_NAME in .env (default
#     comp_demo), so a clone can run beside a live stack - same rule as
#     up-linux.sh;
#   * --verify-only really changes nothing: the demo seeders in 9b/9c are
#     skipped instead of running (setup.ps1 runs them even with -VerifyOnly).
# ---------------------------------------------------------------------------
set -Eeuo pipefail

ROOT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../../.." && pwd)"
cd "$ROOT_DIR"

# Git Bash / Cygwin rewrites every argument that looks like a POSIX path, which
# would turn the in-container paths below into Windows ones. Harmless on Linux.
if [[ "${OSTYPE:-}" == msys* || "${OSTYPE:-}" == cygwin* ]]; then
  export MSYS_NO_PATHCONV=1
  export MSYS2_ARG_CONV_EXCL='*'
fi

usage() {
  cat <<'HELP'
Usage: ./infra/scripts/linux/setup-linux.sh [options]

Converge the comp_demo stack and verify it. Safe to run repeatedly; a full
rebuild from zero is up-linux.sh (this script delegates to it with --full).

Options:
  --verify-only       Change nothing; report the state of every component.
  --full              Rebuild from zero first (delegates to ./install.sh full),
                      then converge. 25-35 min.
  --wipe              Destructive; only with --full. Deletes the volumes,
                      including db_data (the site database). Asks for
                      confirmation unless --yes is also given.
  --yes               Skip the --wipe confirmation prompt (for automation).
  --skip-shopify      Do not mint a new Shopify token.
  --force-flow        Rebuild and redeploy the Node-RED flow even if healthy.
  --planner           Launch the erpnext-planner agent after a clean converge.
  --non-interactive   Never prompt; unset optional integrations are skipped.
  --skip-tunnel       Do not touch ngrok or the outbound webhooks.
  -h, --help          This text.

Exit codes: 0 = all checks pass, 1 = something is still broken.
HELP
}

VERIFY_ONLY=0
FULL=0
WIPE=0
ASSUME_YES=0
SKIP_SHOPIFY=0
FORCE_FLOW=0
LAUNCH_PLANNER=0
NON_INTERACTIVE=0
SKIP_TUNNEL=0

while (( $# > 0 )); do
  case "$1" in
    --verify-only)     VERIFY_ONLY=1 ;;
    --full)            FULL=1 ;;
    --wipe)            WIPE=1 ;;
    --yes|-y)          ASSUME_YES=1 ;;
    --skip-shopify)    SKIP_SHOPIFY=1 ;;
    --force-flow)      FORCE_FLOW=1 ;;
    --planner)         LAUNCH_PLANNER=1 ;;
    --non-interactive) NON_INTERACTIVE=1 ;;
    --skip-tunnel)     SKIP_TUNNEL=1 ;;
    -h|--help)         usage; exit 0 ;;
    *) echo "ERROR: unknown option '$1' (try --help)" >&2; exit 2 ;;
  esac
  shift
done

if (( FULL && VERIFY_ONLY )); then
  echo "ERROR: --full and --verify-only are mutually exclusive." >&2
  exit 2
fi
if (( WIPE && ! FULL )); then
  echo "ERROR: --wipe only makes sense with --full." >&2
  exit 2
fi

# ---------------------------------------------------------------------------
# output helpers
# ---------------------------------------------------------------------------
if [[ -t 1 ]]; then
  c_reset=$'\033[0m'; c_cyan=$'\033[36m'; c_green=$'\033[32m'
  c_yellow=$'\033[33m'; c_red=$'\033[31m'; c_gray=$'\033[90m'; c_darkcyan=$'\033[36m'
else
  c_reset=''; c_cyan=''; c_green=''; c_yellow=''; c_red=''; c_gray=''; c_darkcyan=''
fi
RULE="$(printf '%*s' 74 '' | tr ' ' '=')"

issues=()
fixed=()
optional=()

step()   { printf '\n%s%s\n  %s\n%s%s\n' "$c_darkcyan" "$RULE" "$*" "$RULE" "$c_reset"; }
ok()     { printf '  %sOK%s    %s\n' "$c_green" "$c_reset" "$*"; }
info()   { printf '  ...   %s\n' "$*"; }
change() { printf '  %sFIXED%s %s\n' "$c_yellow" "$c_reset" "$*"; fixed+=("$*"); }
warn()   { printf '  %sWARN%s  %s\n' "$c_yellow" "$c_reset" "$*"; }
fail()   { printf '  %sFAIL%s  %s\n' "$c_red" "$c_reset" "$*"; issues+=("$*"); }
skip()   { printf '  %sSKIP%s  %s\n' "$c_gray" "$c_reset" "$*"; optional+=("$*"); }

die()    { printf '  %sFAIL%s  %s\n' "$c_red" "$c_reset" "$*" >&2; exit 1; }

# capture <var> <cmd...> - run a command, keep stdout+stderr, return its status.
# `set -e` stays on for everything else, so an expected failure has to be run
# through this instead of `foo=$(...) || true` (which hides the exit code).
capture() {
  local __var=$1; shift
  local __out __rc=0
  set +e
  __out="$("$@" 2>&1)"
  __rc=$?
  set -e
  printf -v "$__var" '%s' "$__out"
  return "$__rc"
}

# ---------------------------------------------------------------------------
# .env helpers
# ---------------------------------------------------------------------------
env_value() { # env_value <KEY> <file> -> value or empty
  awk -F= -v key="$1" '
    /^[[:space:]]*#/ || !index($0, "=") { next }
    $1 == key { sub(/^[^=]*=/, ""); sub(/\r$/, ""); print; exit }
  ' "$2" 2>/dev/null || true
}

# set_env_value <file> <KEY> <value> -> 0 when the file changed, 1 when not.
# Rewrites only the matching line so comments and ordering survive. Values are
# passed through the environment, never into awk's -v (which eats backslashes
# and expands escapes - it would corrupt tokens).
set_env_value() {
  local file=$1 key=$2 value=$3 tmp rc=1
  [[ -f $file ]] || return 1
  tmp="$(mktemp)"
  ENV_KEY="$key" ENV_VAL="$value" awk '
    BEGIN { K = ENVIRON["ENV_KEY"]; V = ENVIRON["ENV_VAL"]; done = 0 }
    {
      if (!done && $0 ~ "^[[:space:]]*" K "[[:space:]]*=") { print K "=" V; done = 1; next }
      print
    }
    END { if (!done) print K "=" V }
  ' "$file" >"$tmp"
  if ! cmp -s "$file" "$tmp"; then
    cat "$tmp" >"$file"
    rc=0
  fi
  rm -f "$tmp"
  return "$rc"
}

# numeric <value> / sql_word <value>: normalise the output of a `bench ... mariadb`
# call. A broken bench prints a traceback; without this, that traceback would be
# compared as if it were the query result (e.g. "not setup-wizard" would look
# healthy, and a doctype count would turn into a 4 KB fail message).
numeric() {
  local v="${1//[[:space:]]/}"
  [[ $v =~ ^[0-9]+$ ]] && printf '%s' "$v"
  return 0
}

sql_word() {
  local v="${1//[[:space:]]/}"
  [[ $v =~ ^[A-Za-z0-9_:./-]{1,60}$ ]] && printf '%s' "$v"
  return 0
}

is_placeholder() {  local v="${1:-}"
  v="${v#"${v%%[![:space:]]*}"}"
  v="${v%"${v##*[![:space:]]}"}"
  [[ -z $v ]] && return 0
  case "${v,,}" in
    __fill_me__|changeme|change-me) return 0 ;;
  esac
  [[ ${v,,} =~ ^x+$ ]] && return 0
  [[ ${v,,} =~ ^your[-_\ ] ]] && return 0
  return 1
}

prompt_shopify_credentials() {
  if (( NON_INTERACTIVE )); then
    skip 'Shopify not configured (--non-interactive) - fill SHOPIFY_* in .env later and rerun'
    return 0
  fi
  # A fresh clone has no .env and placeholder Shopify values in .env.example.
  # Collect what is missing so a new user never needs the author's secrets.
  # Every answer is optional (Enter keeps the current value).
  local store client_id client_secret access_token mode
  store="$(env_value SHOPIFY_STORE "$ENV_FILE")"
  if is_placeholder "$store"; then
    printf '\n'
    read -r -p 'Shopify store host (e.g. your-store.myshopify.com): ' store || true
    if [[ -n ${store:-} ]]; then
      set_env_value "$ENV_FILE" SHOPIFY_STORE "$store" && change 'SHOPIFY_STORE set'
    fi
  fi

  client_id="$(env_value SHOPIFY_CLIENT_ID "$ENV_FILE")"
  client_secret="$(env_value SHOPIFY_CLIENT_SECRET "$ENV_FILE")"
  access_token="$(env_value SHOPIFY_ACCESS_TOKEN "$ENV_FILE")"

  local have_client=0 have_token=0
  is_placeholder "$client_id" || is_placeholder "$client_secret" || have_client=1
  is_placeholder "$access_token" || have_token=1

  if (( ! have_client && ! have_token )); then
    printf '\n'
    warn 'Shopify is not configured. Provide client credentials (recommended - a fresh 24 h token is then minted) or a ready access token.'
    read -r -p 'Enter 1 for client credentials, 2 for a ready access token: ' mode || true
    if [[ ${mode:-1} == 2 ]]; then
      read -r -p 'Shopify Admin API access token (shpat_...): ' access_token || true
      if [[ -n ${access_token:-} ]]; then
        set_env_value "$ENV_FILE" SHOPIFY_ACCESS_TOKEN "$access_token" && change 'SHOPIFY_ACCESS_TOKEN set'
      fi
    else
      if is_placeholder "$client_id"; then
        read -r -p 'Shopify client ID (shpca_...): ' client_id || true
        if [[ -n ${client_id:-} ]]; then
          set_env_value "$ENV_FILE" SHOPIFY_CLIENT_ID "$client_id" && change 'SHOPIFY_CLIENT_ID set'
        fi
      fi
      if is_placeholder "$client_secret"; then
        read -r -p 'Shopify client secret (shpss_...): ' client_secret || true
        if [[ -n ${client_secret:-} ]]; then
          set_env_value "$ENV_FILE" SHOPIFY_CLIENT_SECRET "$client_secret" && change 'SHOPIFY_CLIENT_SECRET set'
        fi
      fi
    fi
  fi
}

# ---------------------------------------------------------------------------
# docker / bench helpers
# ---------------------------------------------------------------------------
compose() {
  "${COMPOSE_CMD[@]}" -p "$PROJECT" --env-file .env --env-file versions.env \
    -f compose/full.yml "$@"
}

# `compose exec` takes the SERVICE name (bench), while `docker start`/`inspect`
# and `docker cp` take the CONTAINER name (comp_demo-bench-1).
BENCH_SVC=bench
NODE_RED_SVC=node-red

# bench_sh / bench_sh_root: run a shell command line inside the bench container.
bench_sh()      { compose exec -T -u frappe "$BENCH_SVC" bash -lc "$*" </dev/null; }
bench_sh_root() { compose exec -T -u root   "$BENCH_SVC" bash -lc "$*" </dev/null; }
# in_bench: run a plain command (cat, test, bash script) as frappe.
in_bench()      { compose exec -T -u frappe "$BENCH_SVC" "$@" </dev/null; }
# bench_at: run bench with argv (no shell), so SQL and JSON need no re-quoting.
bench_at()      { compose exec -T -u frappe -w /home/frappe/frappe-bench "$BENCH_SVC" bench "$@"; }

name_running() { docker ps --format '{{.Names}}' | grep -qx "$1"; }
name_exists()  { docker ps -a --format '{{.Names}}' | grep -qx "$1"; }

http_status() { # http_status <url> [method] [body] [extra-header]
  local url=$1 method=${2:-GET} body=${3:-} header=${4:-} code
  if [[ -n $body ]]; then
    if [[ -n $header ]]; then
      code="$(curl -s -o /dev/null -w '%{http_code}' --max-time 25 -X "$method" \
        -H 'Content-Type: application/json' -H "$header" --data "$body" "$url" 2>/dev/null || true)"
    else
      code="$(curl -s -o /dev/null -w '%{http_code}' --max-time 25 -X "$method" \
        -H 'Content-Type: application/json' --data "$body" "$url" 2>/dev/null || true)"
    fi
  else
    code="$(curl -s -o /dev/null -w '%{http_code}' --max-time 25 -X "$method" "$url" 2>/dev/null || true)"
  fi
  printf '%s' "${code:-0}"
}

api_token_ok() {
  local token=${1:-} code
  [[ -n $token ]] || return 1
  code="$(curl -s -o /dev/null -w '%{http_code}' --max-time 20 \
    -H "Authorization: token $token" \
    "http://localhost:$ERPNEXT_PORT/api/method/frappe.auth.get_logged_user" 2>/dev/null || true)"
  [[ ${code:-0} == 200 ]]
}

shopify_token_ok() {
  local token=${1:-} code
  [[ -n $token && -n $SHOPIFY_STORE ]] || return 1
  code="$(curl -s -o /dev/null -w '%{http_code}' --max-time 30 \
    -H "X-Shopify-Access-Token: $token" \
    "https://$SHOPIFY_STORE/admin/api/$SHOPIFY_API_VERSION/shop.json" 2>/dev/null || true)"
  [[ ${code:-0} == 200 ]]
}

wait_for_http() { # wait_for_http <url> <timeout-seconds>
  local url=$1 timeout=${2:-90} deadline
  deadline=$((SECONDS + timeout))
  while (( SECONDS < deadline )); do
    [[ "$(http_status "$url")" == 200 ]] && return 0
    sleep 3
  done
  return 1
}

get_public_url() {
  local port out url
  for port in $(printf '%s\n' "$NGROK_API_PORT" 4040 | awk '!seen[$0]++'); do
    out="$(curl -s --max-time 4 "http://127.0.0.1:$port/api/tunnels" 2>/dev/null || true)"
    [[ -n $out ]] || continue
    url="$(printf '%s' "$out" | "$PYTHON" -c '
import json, sys
try:
    data = json.load(sys.stdin)
except Exception:
    raise SystemExit(0)
for t in data.get("tunnels", []):
    url = t.get("public_url") or ""
    if url:
        print(url)
        break
' 2>/dev/null || true)"
    if [[ -n $url ]]; then
      printf '%s\n' "$url"
      return 0
    fi
  done
  return 0
}

# ---------------------------------------------------------------------------
# paths / identity
# ---------------------------------------------------------------------------
ENV_FILE="$ROOT_DIR/.env"
VERSIONS_FILE="$ROOT_DIR/versions.env"
COMPOSE_FILE="$ROOT_DIR/compose/full.yml"
ENV_VALIDATOR="$ROOT_DIR/ops/scripts/validate-env.py"
FLOW_PATH="$ROOT_DIR/integrations/node-red/flows.json"
FLOW_SRC="$ROOT_DIR/integrations/node-red/source-flow.json"
FLOW_BUILDER="$ROOT_DIR/integrations/node-red/build-flows.py"
FLOW_CHECK="$ROOT_DIR/ops/scripts/check-flow.py"
WEBHOOK_SCRIPT="$ROOT_DIR/ops/scripts/fix-wire-webhooks.sh"
MES_DIR="$ROOT_DIR/erpnext-copilot/mes"

# ---------------------------------------------------------------------------
# 0. bootstrap .env (a fresh clone has no .env - it is git-ignored)
# ---------------------------------------------------------------------------
if (( ! VERIFY_ONLY )) && [[ ! -f $ENV_FILE ]]; then
  if [[ -f "$ROOT_DIR/.env.example" ]]; then
    cp "$ROOT_DIR/.env.example" "$ENV_FILE"
    chmod 600 "$ENV_FILE"
    change '.env created from .env.example (Shopify credentials are prompted next)'
  else
    : >"$ENV_FILE"
    chmod 600 "$ENV_FILE"
    warn 'no .env.example found - created an empty .env'
  fi
fi

# ---------------------------------------------------------------------------
# 1. preflight
# ---------------------------------------------------------------------------
step '1/10  preflight'

if ! command -v docker >/dev/null 2>&1; then
  die 'docker is not on PATH - install Docker Engine / Docker Desktop first'
fi
if ! command -v curl >/dev/null 2>&1; then
  die 'curl is required for ERPNext, Shopify, Node-RED and tunnel checks'
fi
if docker compose version >/dev/null 2>&1; then
  COMPOSE_CMD=(docker compose)
elif command -v docker-compose >/dev/null 2>&1; then
  COMPOSE_CMD=(docker-compose)
else
  die 'docker compose (or docker-compose) is required'
fi

if ! docker version --format '{{.Server.Version}}' >/dev/null 2>&1; then
  die 'Docker engine is not reachable - start the daemon first'
fi
ok "docker engine $(docker version --format '{{.Server.Version}}' 2>/dev/null | tr -d '[:space:]')"

missing_files=0
for f in "$COMPOSE_FILE" "$ENV_FILE" "$VERSIONS_FILE" "$ENV_VALIDATOR" \
         "$FLOW_BUILDER" "$FLOW_SRC" "$FLOW_CHECK" "$WEBHOOK_SCRIPT"; do
  if [[ ! -f $f ]]; then fail "missing required file: $f"; missing_files=1; fi
done
(( missing_files == 0 )) || die 'preflight failed (see above)'

# python3 runs validate-env.py and the flow builder/checker. Probe by
# executing: a Microsoft Store 'python3' alias sits on PATH but fails.
PYTHON=""
for candidate in python3 python; do
  if command -v "$candidate" >/dev/null 2>&1 \
     && "$candidate" -c 'import sys; raise SystemExit(0 if sys.version_info[:2] >= (3, 9) else 1)' >/dev/null 2>&1; then
    PYTHON="$candidate"
    break
  fi
done
[[ -n $PYTHON ]] || die 'a working Python 3.9+ is required (it validates .env and builds the flow)'
ok "python $("$PYTHON" --version 2>&1 | sed 's/^Python //')"

policy_out=""
if ! capture policy_out "$PYTHON" "$ENV_VALIDATOR" --env-file "$ENV_FILE"; then
  printf '%s\n' "$policy_out"
  die 'environment policy refused startup'
fi
[[ -n $policy_out ]] && printf '%s\n' "$policy_out"

PROJECT="$(env_value COMPOSE_PROJECT_NAME "$ENV_FILE")"
PROJECT="${PROJECT:-comp_demo}"
BENCH="$PROJECT-bench-1"
NODE_RED="$PROJECT-node-red-1"
DB_CONTAINER="$PROJECT-db-1"
ok "project $ROOT_DIR (compose project $PROJECT)"

# ---------------------------------------------------------------------------
# 2. .env self-heal
# ---------------------------------------------------------------------------
step '2/10  .env paths and secrets'

# Absolute paths break the moment the folder is renamed. Rewrite them to this
# checkout every run, so a renamed/moved build converges silently.
self_heal_path() { # self_heal_path <KEY> <wanted>
  local key=$1 wanted=$2 current
  current="$(env_value "$key" "$ENV_FILE")"
  if (( VERIFY_ONLY )); then
    if [[ $current != "$wanted" ]]; then
      fail "$key points at '${current}' (expected $wanted)"
    else
      ok "$key correct"
    fi
  elif set_env_value "$ENV_FILE" "$key" "$wanted"; then
    change "$key -> $wanted"
  else
    ok "$key correct"
  fi
}

self_heal_path FLOWS_PATH "$FLOW_PATH"
self_heal_path NODE_RED_SOURCE_FLOW "$FLOW_SRC"

# same for the planner-integration env file (generated by scheduler-up)
PLANNER_ENV="$ROOT_DIR/ops/.env.fix"
if [[ -f $PLANNER_ENV ]]; then
  pe_project="$(env_value COMPOSE_PROJECT_NAME "$PLANNER_ENV")"
  if [[ -n $pe_project && $pe_project != "$PROJECT" ]] && (( ! VERIFY_ONLY )); then
    set_env_value "$PLANNER_ENV" COMPOSE_PROJECT_NAME "$PROJECT" \
      && change ".env.fix COMPOSE_PROJECT_NAME -> $PROJECT"
  fi
  pe_flow="$(env_value NODE_RED_SOURCE_FLOW "$PLANNER_ENV")"
  if [[ -n $pe_flow && ! -e $pe_flow ]] && (( ! VERIFY_ONLY )); then
    set_env_value "$PLANNER_ENV" NODE_RED_SOURCE_FLOW "$FLOW_SRC" \
      && change '.env.fix NODE_RED_SOURCE_FLOW -> this build'
  fi
fi

(( VERIFY_ONLY )) || prompt_shopify_credentials

ERPNEXT_PORT="$(env_value ERPNEXT_PORT "$ENV_FILE")";   ERPNEXT_PORT="${ERPNEXT_PORT:-8000}"
NODE_RED_PORT="$(env_value NODE_RED_PORT "$ENV_FILE")"; NODE_RED_PORT="${NODE_RED_PORT:-1880}"
PLANNER_PORT="$(env_value SCHEDULER_PORT "$ENV_FILE")"; PLANNER_PORT="${PLANNER_PORT:-3001}"
NGROK_API_PORT="$(env_value NGROK_API_PORT "$ENV_FILE")"; NGROK_API_PORT="${NGROK_API_PORT:-4040}"
SITE="$(env_value SITE_NAME "$ENV_FILE")";              SITE="${SITE:-frontend}"
SHOPIFY_STORE="$(env_value SHOPIFY_STORE "$ENV_FILE")"
SHOPIFY_API_VERSION="$(env_value SHOPIFY_API_VERSION "$ENV_FILE")"; SHOPIFY_API_VERSION="${SHOPIFY_API_VERSION:-2026-04}"
SHOPIFY_CLIENT_ID="$(env_value SHOPIFY_CLIENT_ID "$ENV_FILE")"
SHOPIFY_CLIENT_SECRET="$(env_value SHOPIFY_CLIENT_SECRET "$ENV_FILE")"
SHOPIFY_TOKEN="$(env_value SHOPIFY_ACCESS_TOKEN "$ENV_FILE")"
ERP_TOKEN="$(env_value ERPNEXT_API_TOKEN "$ENV_FILE")"
DB_ROOT_PASSWORD="$(env_value DB_ROOT_PASSWORD "$ENV_FILE")"; DB_ROOT_PASSWORD="${DB_ROOT_PASSWORD:-admin}"

shopify_configured=0
if ! is_placeholder "$SHOPIFY_STORE" && ! is_placeholder "$SHOPIFY_CLIENT_ID"; then
  shopify_configured=1
fi
if [[ -z $SHOPIFY_STORE ]]; then
  fail 'SHOPIFY_STORE missing from .env'
elif (( ! shopify_configured )); then
  skip 'Shopify not configured - the Shopify bridge stays off (core demo unaffected)'
fi
if is_placeholder "$SHOPIFY_CLIENT_ID" || is_placeholder "$SHOPIFY_CLIENT_SECRET"; then
  warn 'SHOPIFY_CLIENT_ID / SHOPIFY_CLIENT_SECRET missing - the Shopify token cannot be minted'
fi

flow_dirty=0
public_url=''

# ---------------------------------------------------------------------------
# 3. optional full rebuild
# ---------------------------------------------------------------------------
if (( FULL )); then
  step '3/10  full rebuild (delegating to the unified installer)'

  # A full rebuild may recreate the site, and --wipe drops the volumes. Take a
  # host-side backup first so 'compose down then setup --full' can never
  # silently cost another afternoon of BOMs and items.
  if [[ -x "$ROOT_DIR/infra/scripts/linux/backup-linux.sh" || -f "$ROOT_DIR/infra/scripts/linux/backup-linux.sh" ]]; then
    info 'backing up the site before the rebuild'
    bash "$ROOT_DIR/infra/scripts/linux/backup-linux.sh" || warn 'backup failed - continuing, but a wipe will lose data'
  else
    warn 'infra/scripts/linux/backup-linux.sh not present - no backup taken before the rebuild'
  fi

  if (( WIPE )); then
    if (( ! ASSUME_YES )); then
      if (( NON_INTERACTIVE )); then
        die '--wipe needs --yes when running non-interactively'
      fi
      printf '\n%sThis deletes the volumes, including db_data (the site database).%s\n' "$c_red" "$c_reset"
      read -r -p "Type 'wipe' to confirm: " confirm || true
      [[ ${confirm:-} == wipe ]] || die 'wipe cancelled'
    fi
    info 'removing the stack and its volumes'
    compose down -v
    change 'volumes wiped (including db_data)'
  fi

  info 'the installer pulls the prebuilt image (~8 min) or builds it (25-40 min)'
  full_rc=0
  # Delegate to the unified installer (single source of truth for bring-up).
  # NOT to up-linux.sh: that forwarder ends with a converge pass, and this
  # script converges right after - delegating through it would converge twice.
  bash "$ROOT_DIR/install.sh" full || full_rc=$?
  if (( full_rc != 0 )); then fail "install.sh full exited $full_rc"; else ok 'install.sh full completed'; fi
  (( full_rc == 0 )) && change 'stack rebuilt from zero'
fi

# ---------------------------------------------------------------------------
# 4. containers
# ---------------------------------------------------------------------------
step '4/10  containers'

MANDATORY_SERVICES=(db redis-cache redis-queue bench node-red)

if (( VERIFY_ONLY )); then
  for svc in "${MANDATORY_SERVICES[@]}"; do
    n="$PROJECT-$svc-1"
    if name_running "$n"; then ok "$n running"; else fail "$n not running"; fi
  done
else
  # bench and db both hold state worth protecting. The bench app tree lives in
  # the container's writable layer; the site DB is on the durable db_data
  # volume. Recreating EITHER is a --full situation, not "start it again".
  for critical in bench db; do
    cn="$PROJECT-$critical-1"
    name_running "$cn" && continue
    if name_exists "$cn"; then
      info "$cn is stopped - starting it (state survives a stop)"
      docker start "$cn" >/dev/null
      change "$cn started"
    else
      die "$cn does not exist - its writable layer (the whole bench) is gone. From scratch run ./infra/scripts/linux/up-linux.sh; ./infra/scripts/linux/setup-linux.sh --full also works but takes longer"
    fi
  done

  # Everything else is stateless enough to recreate individually. One service at
  # a time keeps `compose create` from touching bench/db.
  #
  # `--no-deps` is NOT cosmetic: `compose create <svc>` also (re)creates that
  # service's dependencies, and every service here depends_on bench. When the
  # config hash has drifted, that RECREATES the bench container - destroying its
  # writable layer (compiled assets, flow-server socket) and leaving it stopped,
  # because docker accepts whatever create produced. bench/db are converged above
  # and must never be touched by a per-service create.
  start_list=()
  for svc in "${MANDATORY_SERVICES[@]}"; do
    n="$PROJECT-$svc-1"
    name_running "$n" && continue
    if ! name_exists "$n"; then
      compose create --no-deps "$svc" >/dev/null
    fi
    start_list+=("$n")
  done
  if (( ${#start_list[@]} > 0 )); then
    docker start "${start_list[@]}" >/dev/null
    change "started: ${start_list[*]}"
  fi

  deadline=$((SECONDS + 150))
  while (( SECONDS < deadline )); do
    all_up=1
    for svc in "${MANDATORY_SERVICES[@]}"; do
      name_running "$PROJECT-$svc-1" || { all_up=0; break; }
    done
    (( all_up )) && break
    sleep 3
  done

  still_down=()
  for svc in "${MANDATORY_SERVICES[@]}"; do
    name_running "$PROJECT-$svc-1" || still_down+=("$svc")
  done
  if (( ${#still_down[@]} == 0 )); then
    ok 'all 5 services running'
  else
    fail "not running: ${still_down[*]}"
  fi
fi

if pgrep -x ngrok >/dev/null 2>&1; then ok 'ngrok agent process present'; fi

# ---------------------------------------------------------------------------
# 5. bench sanity
# ---------------------------------------------------------------------------
step '5/10  bench site'

site_present=0
in_bench test -d "/home/frappe/frappe-bench/sites/$SITE" >/dev/null 2>&1 && site_present=1

if (( ! site_present && ! VERIFY_ONLY )); then
  # Seeding used to be start.ps1's job only, so a bare converge on an empty
  # sites volume could only fail. The one-shot `seed` service restores the demo
  # dump AND runs the installer; it is a no-op when a site already exists.
  info "site '$SITE' is missing - restoring the demo dump via the seed service (one time, long)"
  SEED="$PROJECT-seed-1"
  if ! name_exists "$SEED"; then compose create --no-deps seed >/dev/null; fi
  docker start "$SEED" >/dev/null
  # A full seed measured ~90 min on an HDD-backed host, so a 15 min cap aborted
  # a healthy seed. This cap only stops an endless hang; the seed has its own
  # failure exits (same reasoning as up-linux.sh).
  seed_deadline=$((SECONDS + 10800))
  seed_state=''
  while (( SECONDS < seed_deadline )); do
    seed_state="$(docker inspect -f '{{.State.Status}} {{.State.ExitCode}}' "$SEED" 2>/dev/null || true)"
    case "$seed_state" in
      running*|created*|restarting*) sleep 5 ;;
      *) break ;;
    esac
  done
  if [[ $seed_state != 'exited 0' ]]; then
    fail "the seed service did not finish cleanly (${seed_state:-missing}) - inspect: docker logs $SEED"
  else
    change 'demo site restored by the seed service'
  fi
  site_present=0
  in_bench test -d "/home/frappe/frappe-bench/sites/$SITE" >/dev/null 2>&1 && site_present=1
fi

EXPECTED_APPS=(frappe erpnext barcode_shrdc shopify item_tracking metabase_integration my_invois)

if (( ! site_present )); then
  fail "site '$SITE' is missing and could not be seeded - the sites volume is empty"
else
  ok "site '$SITE' present"

  # Listed in apps.txt is not the same as installed AND synced: a migrate that
  # ran while an app was missing from apps.txt deletes that app's DocTypes as
  # orphans, and the app still looks installed. The canonical installer checks
  # every DocType each app ships and re-migrates when any is missing, so run the
  # checkout's copy (newer than whatever the image baked) on every pass.
  apps_txt="$(in_bench cat /home/frappe/frappe-bench/sites/apps.txt 2>/dev/null || true)"
  apps_missing=()
  for app in "${EXPECTED_APPS[@]}"; do
    if printf '%s\n' "$apps_txt" | tr -d '\r' | grep -qx "$app"; then
      ok "app $app listed in apps.txt"
    else
      warn "app $app missing from apps.txt"
      apps_missing+=("$app")
    fi
  done

  # apps.txt lives on the sites volume (durable); the app trees live in the
  # container's writable layer. Recreating the bench container therefore keeps
  # apps.txt while losing a locally installed app, and then EVERY frappe
  # command - including the installer that could fix it - dies with
  # ModuleNotFoundError before doing anything. Detect that state here, because
  # the installer's output is otherwise a 4 KB traceback misinterpreted as
  # "all apps are missing".
  dangling=()
  while IFS= read -r app; do
    [[ -n $app ]] || continue
    in_bench test -f "/home/frappe/frappe-bench/apps/$app/$app/hooks.py" >/dev/null 2>&1 \
      || dangling+=("$app")
  done < <(printf '%s\n' "$apps_txt" | tr -d '\r' | grep -v '^[[:space:]]*$' || true)
  if (( ${#dangling[@]} > 0 )); then
    die "sites/apps.txt lists '${dangling[*]}' but apps/${dangling[0]} has no importable package - bench cannot run any command in this state. Put the app back under apps/<app> (and its .pth in env/lib/python*/site-packages), or remove it from sites/apps.txt; then re-run"
  fi

  installer_src="$ROOT_DIR/ops/scripts/install-all-apps.sh"
  if [[ -f $installer_src ]]; then
    if (( VERIFY_ONLY )); then
      dt_count="$(bench_at --site "$SITE" mariadb -N -B -e \
        "select count(*) from tabDocType where name in ('Tracked Item','Barcode Printing')" 2>/dev/null \
        | tr -d '[:space:]' || true)"
      dt_count="$(numeric "$dt_count")"
      if [[ ${dt_count:-} == 2 ]]; then
        ok 'custom app DocTypes present (Tracked Item, Barcode Printing)'
      else
        fail "custom app DocTypes missing (${dt_count:-0}/2 of Tracked Item, Barcode Printing) - run ./infra/scripts/linux/setup-linux.sh without --verify-only to re-sync them"
      fi
    else
      docker cp "$installer_src" "$BENCH:/tmp/install-all-apps.sh" >/dev/null
      bench_sh_root 'chown frappe /tmp/install-all-apps.sh' >/dev/null
      info 'ensuring every app is installed AND its DocTypes are synced (install-all-apps.sh)'
      inst_rc=0
      capture inst_out bench_sh "cd /home/frappe/frappe-bench && SITE_NAME=$SITE bash /tmp/install-all-apps.sh" || inst_rc=$?
      printf '%s\n' "$inst_out" | grep -E 'migrate|missing|ERROR|present on the site|reason' \
        | while IFS= read -r line; do info "$line"; done
      if (( inst_rc == 0 )); then
        if printf '%s' "$inst_out" | grep -q '== migrate'; then
          change 'apps re-synced (missing DocTypes restored by bench migrate)'
        else
          ok 'all apps installed and every app DocType present'
        fi
      else
        fail "install-all-apps.sh exited $inst_rc - run it by hand to see the full log"
      fi
    fi
  elif (( ${#apps_missing[@]} > 0 )); then
    fail "apps missing from apps.txt: ${apps_missing[*]}"
  fi

  # --- install whatever the site is missing -------------------------------
  # Ask the database, not apps.txt: data/seeds/seed-site.sh writes that file itself,
  # before anything is installed, so the list above proves nothing.
  installed_out="$(bench_at --site "$SITE" execute frappe.get_installed_apps 2>/dev/null || true)"
  db_query_failed=0
  if ! printf '%s' "$installed_out" | grep -q '\["'; then
    # A traceback here means bench itself is broken, not that every app is
    # missing - installing seven apps on top of that just buries the cause.
    fail "bench cannot list the installed apps: $(printf '%s' "$installed_out" | tr -d '\n' | tail -c 300)"
    db_query_failed=1
  fi
  db_missing=()
  for app in "${EXPECTED_APPS[@]}"; do
    printf '%s' "$installed_out" | grep -q "\"$app\"" || db_missing+=("$app")
  done
  if (( db_query_failed )); then
    :   # already reported above; do not cascade into an install
  elif (( ${#db_missing[@]} == 0 )); then
    ok 'all 7 apps are installed on the site'
  elif (( VERIFY_ONLY )); then
    fail "app(s) not installed on the site: ${db_missing[*]} - the demo will look like plain ERPNext (fix: re-run ./infra/scripts/linux/setup-linux.sh)"
  else
    info "app(s) missing: ${db_missing[*]} - installing with the canonical installer"
    installer_path=/usr/local/bin/install-all-apps.sh
    if ! bench_sh "test -f $installer_path" >/dev/null 2>&1; then
      # An older (pre-P7) bench image has no baked copy; the repo always does.
      [[ -f $installer_src ]] || die "no installer available: $installer_src is missing"
      docker cp "$installer_src" "$BENCH:/tmp/install-all-apps.sh" >/dev/null
      installer_path=/tmp/install-all-apps.sh
      info 'bench image has no /usr/local/bin/install-all-apps.sh - staging the repo copy'
    fi
    inst_rc=0
    capture inst_out bench_sh "cd /home/frappe/frappe-bench && SITE_NAME=$SITE bash $installer_path" || inst_rc=$?
    printf '%s\n' "$inst_out" | grep -E '^-- (installing|present|skip|installed)|^== |^ERROR|^import ok' \
      | while IFS= read -r line; do info "$line"; done
    if (( inst_rc != 0 )); then
      fail "install-all-apps.sh exited $inst_rc - the site is still missing apps (see the lines above)"
    else
      change "installed the missing app(s): ${db_missing[*]}"
    fi
  fi

  # --- DocTypes actually exist? ------------------------------------------
  # apps.txt is a FILE LIST, not proof that a DocType exists.
  dt_count="$(bench_at --site "$SITE" mariadb -N -B -e \
    "select count(*) from tabDocType where name in ('Barcode Printing','Tracked Item')" 2>/dev/null \
    | tr -d '[:space:]' || true)"
  dt_count="$(numeric "$dt_count")"
  case "${dt_count:-0}" in
    2) ok 'docTypes Barcode Printing + Tracked Item are in the database' ;;
    *)
      if (( VERIFY_ONLY )); then
        fail "the Barcode Printing / Tracked Item doctypes are missing (found ${dt_count:-0} of 2) - the apps are registered but were never installed (fix: run ./infra/scripts/linux/setup-linux.sh)"
      else
        warn "the Barcode Printing / Tracked Item doctypes are missing (found ${dt_count:-0} of 2) - install-all-apps.sh did not complete"
      fi
      ;;
  esac

  # A doctype no Workspace points at is INVISIBLE in the v16 desk.
  ws_count="$(bench_at --site "$SITE" mariadb -N -B -e \
    "select count(*) from tabWorkspace where app in ('barcode_shrdc','item_tracking')" 2>/dev/null \
    | tr -d '[:space:]' || true)"
  ws_count="$(numeric "$ws_count")"
  if [[ ${ws_count:-} =~ ^[0-9]+$ ]] && (( ws_count > 0 )); then
    ok "$ws_count workspace(s) expose the barcode / tracking doctypes"
  elif (( VERIFY_ONLY )); then
    fail 'neither Barcode Printing nor Tracked Item has a Workspace - they exist but the desk sidebar cannot reach them (fix: re-run ./infra/scripts/linux/setup-linux.sh)'
  else
    info 'no barcode/tracking Workspace yet - section 5c creates them'
  fi

  # frappe's logger needs this; a recreated container loses it
  if ! bench_sh_root 'test -d /home/frappe/logs' >/dev/null 2>&1; then
    if (( VERIFY_ONLY )); then
      fail '/home/frappe/logs missing'
    else
      bench_sh_root 'mkdir -p /home/frappe/logs && chown frappe /home/frappe/logs' >/dev/null
      change '/home/frappe/logs recreated'
    fi
  fi

  # --- server_script_enabled ---------------------------------------------
  ss_out="$(bench_sh_root 'grep -F server_script_enabled /home/frappe/frappe-bench/sites/common_site_config.json' 2>/dev/null || true)"
  if printf '%s' "$ss_out" | grep -qE ':[[:space:]]*1'; then
    ok 'server_script_enabled=1'
  elif (( VERIFY_ONLY )); then
    fail 'server_script_enabled is not 1 - planner Job Card drags will only move the first operation'
  else
    bench_sh 'cd /home/frappe/frappe-bench && bench set-config -g server_script_enabled 1' >/dev/null
    bench_sh "cd /home/frappe/frappe-bench && bench --site $SITE clear-cache" >/dev/null
    change 'server_script_enabled set to 1 (required for Job Card drags)'
  fi

  # --- realtime / socket.io ----------------------------------------------
  # Nothing serves /socket.io in this stack (plain `bench serve`, no nginx), so
  # the desk's realtime client retried it forever and the page looked like a
  # reload loop. `disable_async` is Frappe's own boot flag that tells the client
  # not to open a socket at all. If you later add an nginx proxying /socket.io,
  # delete this block.
  async_hits="$(bench_sh "grep -c disable_async /home/frappe/frappe-bench/sites/$SITE/site_config.json" 2>/dev/null || true)"
  async_hits="${async_hits//[[:space:]]/}"
  if [[ ${async_hits:-0} != 0 ]]; then
    ok 'disable_async set (desk will not poll /socket.io)'
  elif (( VERIFY_ONLY )); then
    fail 'disable_async not set - the desk will hammer /socket.io for 404s and look like a reload loop'
  else
    bench_sh "cd /home/frappe/frappe-bench && bench --site $SITE set-config disable_async 1" >/dev/null
    bench_sh "cd /home/frappe/frappe-bench && bench --site $SITE clear-cache" >/dev/null
    change 'disable_async set - stops the /socket.io 404 storm (no socketio server here)'
  fi

  # --- setup wizard / desk boot (THE reload loop) ------------------------
  # With setup_complete unset, Frappe boots /desk into the setup wizard on every
  # document load and the wizard reloads forever. The flag lives in the
  # database, so a cache wipe does not help.
  setup_val="$(bench_at --site "$SITE" mariadb -N -B -e \
    "select ifnull((select value from tabSingles where doctype='System Settings' and field='setup_complete' limit 1), 0)" \
    2>/dev/null | tr -d '[:space:]' || true)"
  setup_val="$(sql_word "$setup_val")"
  if [[ ${setup_val:-} =~ ^(1|True)$ ]]; then
    ok 'setup_complete=1 (desk boots straight to the workspace, no wizard loop)'
  elif (( VERIFY_ONLY )); then
    fail 'setup_complete is not 1 - the desk will boot the setup wizard on every load and reload-loop'
  else
    bench_at --site "$SITE" mariadb -e \
      "insert into tabSingles (doctype, field, value) values ('System Settings','setup_complete','1') on duplicate key update value='1'" >/dev/null
    bench_sh "cd /home/frappe/frappe-bench && bench --site $SITE clear-cache" >/dev/null
    change 'setup_complete set to 1 - stops the desk setup-wizard reload loop'
  fi

  # `desktop:home_page` pointing at the setup-wizard page is what actually
  # caused the endless reload: boot.py puts it in frappe.boot.home_page, so the
  # desk routed to setup-wizard/0 on every load. setup_complete alone is not
  # enough - this default has to move too.
  home_val="$(bench_at --site "$SITE" mariadb -N -B -e \
    "select ifnull((select defvalue from tabDefaultValue where defkey='desktop:home_page' and parent='__default' limit 1), 0)" \
    2>/dev/null | tr -d '[:space:]' || true)"
  home_val="$(sql_word "$home_val")"
  if [[ -n ${home_val:-} && $home_val != setup-wizard ]]; then
    ok "desk home page is '$home_val' (not the setup wizard)"
  elif (( VERIFY_ONLY )); then
    fail "desktop:home_page is '${home_val:-unreadable}' - the desk routes to the setup wizard on every load and reload-loops"
  else
    bench_at --site "$SITE" mariadb -e \
      "update tabDefaultValue set defvalue='workspaces' where defkey='desktop:home_page' and parent='__default'" >/dev/null
    bench_sh "cd /home/frappe/frappe-bench && bench --site $SITE clear-cache" >/dev/null
    change 'desk home page moved off setup-wizard - stops the reload loop'
  fi

  # --- MariaDB grant self-heal -------------------------------------------
  # `bench new-site` scopes the site's db_user to the bench container's IP at
  # that moment. Every `compose down`/`create` gives the bench a NEW bridge IP,
  # so the grant stops matching and every query dies with
  #   (1045) Access denied for user '_3b8...'@'172.20.0.3'
  # The data is fine; only the host half of the grant is stale. Re-asserting a
  # '%' grant costs ~0.2 s and is idempotent.
  db_cfg="$(in_bench cat "/home/frappe/frappe-bench/sites/$SITE/site_config.json" 2>/dev/null || true)"
  if [[ -n $db_cfg ]]; then
    db_fields="$(printf '%s' "$db_cfg" | "$PYTHON" -c '
import json, sys
try:
    cfg = json.load(sys.stdin)
except Exception:
    cfg = {}
print("\t".join([cfg.get("db_user") or "", cfg.get("db_name") or "", cfg.get("db_password") or ""]))
' 2>/dev/null || true)"
    IFS=$'\t' read -r db_user db_name db_pass <<<"$db_fields" || true
    if [[ -n ${db_user:-} ]]; then
      db_name="${db_name:-$db_user}"
      grant_sql="CREATE USER IF NOT EXISTS '${db_user}'@'%' IDENTIFIED BY '${db_pass:-}'; ALTER USER '${db_user}'@'%' IDENTIFIED BY '${db_pass:-}'; GRANT ALL PRIVILEGES ON \`${db_name}\`.* TO '${db_user}'@'%'; FLUSH PRIVILEGES;"
      if (( VERIFY_ONLY )); then
        host_agnostic="$(docker exec -e "MYSQL_PWD=$DB_ROOT_PASSWORD" "$DB_CONTAINER" \
          mariadb -uroot -N -B -e "SELECT 1 FROM mysql.user WHERE User='$db_user' AND Host='%';" 2>/dev/null \
          | tr -d '[:space:]' || true)"
        if [[ ${host_agnostic:-} == 1 ]]; then
          ok "db grant for $db_user accepts any host"
        else
          fail "db grant for $db_user is pinned to an old container IP - ERPNext will 500 (fix: re-run ./infra/scripts/linux/setup-linux.sh)"
        fi
      else
        grant_rc=0
        capture grant_out docker exec -e "MYSQL_PWD=$DB_ROOT_PASSWORD" "$DB_CONTAINER" \
          mariadb -uroot -e "$grant_sql" || grant_rc=$?
        if (( grant_rc == 0 )); then
          ok "db grant for $db_user re-asserted for any host"
        else
          warn "could not re-assert the db grant for $db_user : $(printf '%s' "$grant_out" | tr -d '\n')"
        fi
      fi
    fi
  fi

  # --- app asset links ---------------------------------------------------
  # `bench install-app` does NOT create sites/assets/<app> - only `bench build`
  # does. A missing symlink 404s every path in that app's app_include_js and the
  # desk reloads itself in a loop. Test the symlink itself, build only when it
  # is missing.
  node_bin='export PATH=$(ls -d /home/frappe/.nvm/versions/node/*/bin 2>/dev/null | tail -1):$PATH'
  while IFS= read -r app; do
    [[ -n $app ]] || continue
    case "$app" in frappe|erpnext) continue ;; esac
    # An app with no public/ ships no browser assets, so nothing to link.
    if ! in_bench test -d "/home/frappe/frappe-bench/apps/$app/$app/public" >/dev/null 2>&1; then
      continue
    fi
    if in_bench test -e "/home/frappe/frappe-bench/sites/assets/$app" >/dev/null 2>&1; then
      ok "$app assets linked"
      continue
    fi
    if (( VERIFY_ONLY )); then
      fail "$app assets missing - its app_include_js 404s and the desk reload-loops (fix: re-run ./infra/scripts/linux/setup-linux.sh)"
      continue
    fi
    info "linking $app assets (bench build)"
    if bench_sh "$node_bin; cd /home/frappe/frappe-bench && bench build --app $app" >/dev/null 2>&1; then
      change "$app assets built and linked"
    else
      warn "bench build failed for $app - its app_include_js will 404"
    fi
  done < <(printf '%s\n' "$apps_txt" | tr -d '\r' | grep -v '^[[:space:]]*$' || true)
fi

# ---------------------------------------------------------------------------
# 5b. background jobs: Frappe scheduler + worker
# ---------------------------------------------------------------------------
# The compose stack starts the bench container with `sleep infinity` and only
# `bench serve` gets started, so BOTH were missing: no `all`/cron hook ever
# fires and no queued job ever executes - which is why Shopify orders stopped
# importing (scheduled_retrieve_shopify_orders is an "all" hook).
#
# Also re-sync the Scheduled Job Type registry: `bench migrate` -> sync_jobs()
# normally seeds those rows, so starting the scheduler alone is not enough.
step '5b/10  background jobs (scheduler + worker)'

if (( site_present )); then
  # The bench image ships no procps, so `ps -eo args` prints "ps: command not
  # found" and returns nothing - every run then started another scheduler and
  # worker, and the duplicates accumulated. Read /proc through a bundled script.
  proc_list="$(docker exec -i -u frappe "$BENCH" bash -s \
    <"$ROOT_DIR/ops/scripts/bench-procs.sh" 2>/dev/null || true)"

  start_job() { # start_job <match> <label> <command> <why>
    local match=$1 label=$2 cmd=$3 why=$4
    if printf '%s\n' "$proc_list" | grep -qx "$match"; then
      ok "$label running"
    elif (( VERIFY_ONLY )); then
      fail "$label is not running - $why"
    else
      bench_sh "$cmd" >/dev/null
      change "started $label"
      proc_list="$proc_list"$'\n'"$match"
    fi
  }
  start_job schedule 'bench schedule' \
    'cd /home/frappe/frappe-bench && setsid nohup bench schedule > /tmp/bench-schedule.log 2>&1 &' \
    'no background/cron hook will ever fire'
  start_job worker 'bench worker' \
    'cd /home/frappe/frappe-bench && setsid nohup bench worker --queue short,default,long >> logs/worker.log 2>&1 &' \
    'queued jobs will never execute'

  if (( ! VERIFY_ONLY )); then
    # The seed dump carries System Settings.enable_scheduler = 0. Starting
    # `bench schedule` alone therefore enqueued nothing: the process ran,
    # tabScheduled Job Log stayed empty. Must be the System Settings value -
    # `bench set-config` writes site_config.json, which this predicate ignores.
    if bench_at --site "$SITE" execute frappe.utils.scheduler.enable_scheduler >/dev/null 2>&1; then
      ok 'scheduler enabled (System Settings.enable_scheduler)'
    else
      fail 'could not enable the Frappe scheduler'
    fi

    if bench_at --site "$SITE" execute \
      frappe.core.doctype.scheduled_job_type.scheduled_job_type.sync_jobs >/dev/null 2>&1; then
      ok 'scheduled job registry synced from hooks'
    else
      fail 'could not sync the scheduled job registry'
    fi

    # Confirm the shopify hooks are schedulable now: they are absent until
    # sync_jobs runs, which is why starting the scheduler alone was not enough.
    ERP_TOKEN="$(env_value ERPNEXT_API_TOKEN "$ENV_FILE")"
    if [[ -n $ERP_TOKEN ]]; then
      hooks_json="$(curl -s --max-time 20 -H "Authorization: token $ERP_TOKEN" \
        --get --data-urlencode 'filters=[["method","like","shopify%"]]' \
        --data-urlencode 'fields=["method"]' \
        --data-urlencode 'limit_page_length=0' \
        "http://localhost:$ERPNEXT_PORT/api/resource/Scheduled%20Job%20Type" 2>/dev/null || true)"
      hook_count="$(printf '%s' "$hooks_json" | "$PYTHON" -c '
import json, sys
try:
    data = json.load(sys.stdin)
except Exception:
    raise SystemExit(0)
rows = data.get("data") or []
print(len(rows))
' 2>/dev/null || true)"
      if [[ ${hook_count:-0} =~ ^[0-9]+$ ]] && (( hook_count > 0 )); then
        ok "$hook_count shopify hooks are schedulable"
      else
        warn 'no shopify scheduled jobs registered - check apps/shopify/hooks.py and re-run sync_jobs'
      fi
    fi
  fi

  ord_sync="$(bench_sh_root "grep -c shopify_order_sync_since /home/frappe/frappe-bench/sites/$SITE/site_config.json" 2>/dev/null || true)"
  ord_sync="${ord_sync//[[:space:]]/}"
  if [[ ${ord_sync:-0} == 1 ]]; then
    ok 'Shopify order import has a created_at cutoff (history not bulk-imported)'
  else
    warn 'no shopify_order_sync_since cutoff - the next order sync will import the WHOLE order history'
  fi
fi

# ---------------------------------------------------------------------------
# 5c. desk navigation for the vendor apps
# ---------------------------------------------------------------------------
# `bench install-app` creates DocTypes but NOT a Workspace, and the v16 desk
# sidebar is built from Workspace rows. Both vendor apps ship only the v13
# config/desktop.py that frappe 16 never reads, so even a perfect install leaves
# the desk with no entry for Barcode Printing or Tracked Item.
if (( site_present && ! VERIFY_ONLY )); then
  ws_script="$ROOT_DIR/ops/scripts/fix-app-workspaces.py"
  if [[ -f $ws_script ]]; then
    info 'ensuring a Workspace exists for barcode_shrdc and item_tracking'
    docker cp "$ws_script" "$BENCH:/tmp/fix-app-workspaces.py" >/dev/null
    capture ws_out bench_sh "cd /home/frappe/frappe-bench && ./env/bin/python /tmp/fix-app-workspaces.py --site $SITE" || true
    printf '%s\n' "$ws_out" | grep -E 'MARK|WARN|ERROR' | while IFS= read -r line; do info "$line"; done
    bench_sh "cd /home/frappe/frappe-bench && bench --site $SITE clear-cache" >/dev/null
  else
    warn "missing $ws_script - the barcode/tracking doctypes stay unreachable in the desk"
  fi
fi

# ---------------------------------------------------------------------------
# 6. ERPNext API token (used by the Node-RED flow)
# ---------------------------------------------------------------------------
step '6/10  ERPNext API token'

if api_token_ok "$ERP_TOKEN"; then
  ok 'token in .env is valid'
elif (( VERIFY_ONLY )); then
  fail 'token in .env is rejected (401)'
else
  info 'token rejected - rotating via generate_keys()'
  # frappe.db.set_value writes api_secret as plaintext, but User.api_secret is a
  # Password field: authentication then compares a hash and always 401s.
  # generate_keys() encrypts it the way the auth layer expects.
  mint_py="$(mktemp)"
  cat >"$mint_py" <<'PY'
import frappe
from frappe.core.doctype.user.user import generate_keys


def run(user="Administrator"):
	"""Rotate an API key using ERPNext's own generator."""
	frappe.set_user("Administrator")
	keys = generate_keys(user)
	frappe.db.commit()
	frappe.clear_cache(user=user)
	print("MARK_TOKEN %s:%s" % (keys["api_key"], keys["api_secret"]))
PY
  mint_dest=/home/frappe/frappe-bench/apps/barcode_shrdc/barcode_shrdc/_fix_setup_mint.py
  docker cp "$mint_py" "$BENCH:$mint_dest" >/dev/null
  rm -f "$mint_py"
  mint_out="$(bench_at --site "$SITE" execute barcode_shrdc._fix_setup_mint.run 2>&1 || true)"
  bench_sh "rm -f $mint_dest" >/dev/null 2>&1 || true
  new_token="$(printf '%s' "$mint_out" | sed -n 's/.*MARK_TOKEN[[:space:]]\{1,\}\([0-9A-Za-z]*:[0-9A-Za-z]*\).*/\1/p' | tail -1)"
  if [[ -n $new_token ]]; then
    ERP_TOKEN=$new_token
    set_env_value "$ENV_FILE" ERPNEXT_API_TOKEN "$ERP_TOKEN" || true
    flow_dirty=1   # the flow bakes this token too
    change "ERPNext API token rotated (${ERP_TOKEN%%:*}...)"
    if api_token_ok "$ERP_TOKEN"; then ok 'new token authenticates'; else fail 'new token still rejected'; fi
  else
    fail "could not mint an API token: $(printf '%s' "$mint_out" | tr -d '\n' | tail -c 400)"
  fi
fi

# ---------------------------------------------------------------------------
# 7. Shopify 24 h token
# ---------------------------------------------------------------------------
step '7/10  Shopify Admin API token'

shopify_valid=0
if [[ -n $SHOPIFY_TOKEN ]] && shopify_token_ok "$SHOPIFY_TOKEN"; then shopify_valid=1; fi

if (( SKIP_SHOPIFY )) && [[ -n $SHOPIFY_TOKEN ]]; then
  ok 'kept the existing SHOPIFY_ACCESS_TOKEN (--skip-shopify)'
elif (( VERIFY_ONLY )); then
  if (( ! shopify_configured )); then
    skip 'Shopify not configured - nothing to verify'
  elif [[ -z $SHOPIFY_TOKEN ]]; then
    fail 'SHOPIFY_ACCESS_TOKEN missing'
  elif (( shopify_valid )); then
    ok 'token valid against the Shopify Admin API'
  else
    fail 'SHOPIFY_ACCESS_TOKEN is expired or rejected (401)'
  fi
elif (( shopify_valid )); then
  # Minting unconditionally every run would rotate the token in .env while the
  # deployed flow still carries the previous one, i.e. silent drift. Only mint
  # when the live token is actually dead.
  ok 'token still valid - not re-minted'
elif is_placeholder "$SHOPIFY_CLIENT_ID" || is_placeholder "$SHOPIFY_CLIENT_SECRET"; then
  warn 'client credentials missing - keeping the existing token'
else
  token_body="$("$PYTHON" -c '
import json, sys
print(json.dumps({"client_id": sys.argv[1], "client_secret": sys.argv[2], "grant_type": "client_credentials"}))
' "$SHOPIFY_CLIENT_ID" "$SHOPIFY_CLIENT_SECRET")"
  token_resp="$(curl -s --max-time 45 -X POST -H 'Content-Type: application/json' \
    --data "$token_body" "https://$SHOPIFY_STORE/admin/oauth/access_token" 2>/dev/null || true)"
  if [[ -z $token_resp ]]; then
    fail 'Shopify token mint failed: no response'
  else
    read -r new_shopify_token expires_in scopes < <(printf '%s' "$token_resp" | "$PYTHON" -c '
import json, sys
try:
    data = json.load(sys.stdin)
except Exception:
    data = {}
print(data.get("access_token") or "-", data.get("expires_in") or 0, data.get("scope") or "")
' 2>/dev/null || true) || true
    if [[ -n ${new_shopify_token:-} && $new_shopify_token != '-' ]]; then
      SHOPIFY_TOKEN=$new_shopify_token
      set_env_value "$ENV_FILE" SHOPIFY_ACCESS_TOKEN "$SHOPIFY_TOKEN" || true
      flow_dirty=1   # the flow bakes this token, so it must be rebuilt
      hours="$("$PYTHON" -c 'import sys; print(round(int(sys.argv[1] or 0) / 3600, 1))' "${expires_in:-0}" 2>/dev/null || echo 0)"
      scope_count="$(printf '%s' "${scopes:-}" | awk -F, 'NF>1{print NF} NF==1 && length($1){print 1}')"
      change "Shopify token minted: ${SHOPIFY_TOKEN:0:12}... valid ${hours}h, ${scope_count:-0} scopes"
    else
      fail 'Shopify returned no access_token'
    fi
  fi
fi

# ---------------------------------------------------------------------------
# 8. Node-RED flow + mount
# ---------------------------------------------------------------------------
step '8/10  Node-RED flow'

# The flow is only useful if its file is actually mounted: the container binds
# FLOWS_PATH, and when that path is stale Docker leaves /data/flows.json missing
# while a previously-loaded flow keeps running from memory. It then vanishes on
# the next restart.
mount_ok=0
# `sh -c`, not `bash -lc`: the node-red image is Alpine and ships no bash.
if compose exec -T "$NODE_RED_SVC" sh -c 'test -s /data/flows.json' >/dev/null 2>&1; then
  mount_ok=1
fi

rebuild_flow=0
if (( FORCE_FLOW )) || (( ! mount_ok )) || (( flow_dirty )); then rebuild_flow=1; fi

flow_node_count=0
if (( VERIFY_ONLY )); then
  if (( mount_ok )); then ok 'flows.json mounted in the container'; else fail '/data/flows.json is not mounted (stale FLOWS_PATH) - the flow dies on restart'; fi
  live_flows="$(curl -s --max-time 15 "http://localhost:$NODE_RED_PORT/flows" 2>/dev/null || true)"
  live_count="$(printf '%s' "$live_flows" | "$PYTHON" -c '
import json, sys
try:
    print(len(json.load(sys.stdin)))
except Exception:
    raise SystemExit(0)
' 2>/dev/null || true)"
  if [[ ${live_count:-0} =~ ^[0-9]+$ ]] && (( live_count > 0 )); then
    ok "flow running: $live_count nodes"
  else
    fail 'Node-RED /flows not readable'
  fi
else
  if (( rebuild_flow )); then
    if [[ -z $SHOPIFY_TOKEN ]]; then
      warn 'no Shopify token - the flow will bake an empty value'
    fi
    # Build first, so a rebuild never leaves the container with an empty flow.
    builder_rc=0
    "$PYTHON" "$FLOW_BUILDER" --src "$FLOW_SRC" --out "$FLOW_PATH" \
      --erpnext-url 'http://bench:8000' --erpnext-token "$ERP_TOKEN" \
      --shopify-store "$SHOPIFY_STORE" --shopify-version "$SHOPIFY_API_VERSION" \
      --shopify-token "$SHOPIFY_TOKEN" --site "$SITE" >/dev/null || builder_rc=$?
    if (( builder_rc != 0 )); then
      fail "flow builder exited $builder_rc"
    elif [[ ! -f $FLOW_PATH ]]; then
      fail 'flow builder produced no file'
    else
      check_out="$("$PYTHON" "$FLOW_CHECK" "$FLOW_PATH" 2>&1 || true)"
      flow_node_count="$(printf '%s' "$check_out" | sed -n 's/^nodes[[:space:]]*:[[:space:]]*\([0-9]\{1,\}\).*/\1/p' | head -1)"
      flow_node_count="${flow_node_count:-0}"
      if (( flow_node_count < 40 )); then
        fail "built flow has only $flow_node_count nodes - refusing to deploy"
      else
        ok "flow rebuilt ($flow_node_count nodes, 3 endpoints)"
        if (( ! mount_ok )); then
          info 'recreating node-red so the container binds the real path'
          # `--no-deps`: node-red depends_on bench, so a plain create would
          # recreate (and stop) the bench container as a side effect.
          docker rm -f "$NODE_RED" >/dev/null 2>&1 || true
          compose create --no-deps node-red >/dev/null
          docker start "$NODE_RED" >/dev/null
          # Defensive: never leave the bench down if compose touched it anyway.
          if ! name_running "$BENCH"; then
            warn 'bench was stopped by the node-red recreate - starting it again'
            docker start "$BENCH" >/dev/null
            change 'bench restarted after the node-red recreate'
          fi
          wait_for_http "http://localhost:$NODE_RED_PORT/" 90 || true
          change 'node-red recreated with a correct flows.json mount'
        else
          docker restart "$NODE_RED" >/dev/null
          wait_for_http "http://localhost:$NODE_RED_PORT/" 90 || true
          change 'node-red restarted with the rebuilt flow'
        fi
      fi
    fi
  else
    ok 'flow file already mounted (use --force-flow to rebuild)'
  fi
fi

# ---------------------------------------------------------------------------
# 9. tunnel + webhooks
# ---------------------------------------------------------------------------
step '9/10  ngrok tunnel and ERPNext webhooks'

public_url="$(get_public_url || true)"
public_url="${public_url%%$'\n'*}"

if (( SKIP_TUNNEL )); then
  skip 'ngrok skipped (--skip-tunnel) - the three outbound webhooks stay unwired'
elif [[ -z $public_url ]] && (( ! VERIFY_ONLY )); then
  ngrok_exe="$(command -v ngrok || true)"
  if [[ -n $ngrok_exe ]]; then
    mkdir -p "$ROOT_DIR/.cache"
    info "starting ngrok http localhost:$NODE_RED_PORT"
    nohup "$ngrok_exe" http "$NODE_RED_PORT" --log stdout \
      >"$ROOT_DIR/.cache/ngrok.log" 2>"$ROOT_DIR/.cache/ngrok.err.log" &
    deadline=$((SECONDS + 60))
    while (( SECONDS < deadline )); do
      sleep 4
      public_url="$(get_public_url || true)"
      public_url="${public_url%%$'\n'*}"
      [[ -n $public_url ]] && break
    done
    if [[ -n $public_url ]]; then change "tunnel started: $public_url"; fi
  else
    skip 'no ngrok binary found - webhooks stay off (core demo unaffected)'
  fi
fi

if [[ -z $public_url ]]; then
  skip 'no ngrok tunnel - the three ERPNext webhooks stay off (core demo unaffected)'
elif (( SKIP_TUNNEL )); then
  skip 'webhook wiring skipped (--skip-tunnel)'
else
  ok "tunnel $public_url -> localhost:$NODE_RED_PORT"

  HOOK_PATHS=(/delivery-note /stock-entry /stock-recon)

  # Read current state with the (now valid) token.
  webhooks_json=''
  if [[ -n $ERP_TOKEN ]]; then
    webhooks_json="$(curl -s --max-time 25 -H "Authorization: token $ERP_TOKEN" \
      --get --data-urlencode 'fields=["name","webhook_doctype","webhook_docevent","request_url","enabled"]' \
      --data-urlencode 'limit_page_length=50' \
      "http://localhost:$ERPNEXT_PORT/api/resource/Webhook" 2>/dev/null || true)"
  fi

  need_wire=0
  if [[ -z $webhooks_json ]]; then
    need_wire=1
  else
    wire_report="$(printf '%s' "$webhooks_json" | "$PYTHON" -c '
import json, sys
url = sys.argv[1]
hooks = [("Delivery Note", "/delivery-note"), ("Stock Entry", "/stock-entry"), ("Stock Reconciliation", "/stock-recon")]
try:
    rows = (json.load(sys.stdin).get("data") or [])
except Exception:
    print("NOREAD")
    raise SystemExit(0)
for doctype, path in hooks:
    row = next((r for r in rows if r.get("webhook_doctype") == doctype and r.get("webhook_docevent") == "on_submit"), None)
    if row is None:
        print("MISSING\t%s" % doctype)
    elif (row.get("request_url") or "").rstrip("/") != (url + path).rstrip("/"):
        print("STALE\t%s\t%s" % (doctype, row.get("request_url")))
    elif not row.get("enabled"):
        print("DISABLED\t%s" % doctype)
    else:
        print("OK\t%s\t%s" % (doctype, path))
' "$public_url" 2>/dev/null || true)"

    if [[ -z $wire_report ]]; then need_wire=1
    elif printf '%s' "$wire_report" | grep -qvE '^(OK|)$'; then need_wire=1; fi
  fi

  if (( VERIFY_ONLY )); then
    if [[ -z $webhooks_json ]]; then
      fail 'webhook records unreadable'
    else
      while IFS=$'\t' read -r status a b; do
        case "$status" in
          ''|NOREAD) [[ $status == NOREAD ]] && fail 'webhook records unreadable' ;;
          OK)       ok "webhook $a -> $b" ;;
          MISSING)  fail "webhook missing: $a" ;;
          STALE)    fail "webhook $a -> $b (stale)" ;;
          DISABLED) fail "webhook $a disabled" ;;
        esac
      done <<<"$wire_report"
    fi
  elif (( need_wire )); then
    bench_sh_root 'mkdir -p /tmp/scripts' >/dev/null
    docker cp "$WEBHOOK_SCRIPT" "$BENCH:/tmp/scripts/fix-wire-webhooks.sh" >/dev/null
    bench_sh_root 'chown frappe /tmp/scripts/fix-wire-webhooks.sh' >/dev/null
    capture wire_out bench_sh "SITE_NAME=$SITE bash /tmp/scripts/fix-wire-webhooks.sh $public_url" || true
    if printf '%s' "$wire_out" | grep -q 'webhooks configured and enabled'; then
      change "3 webhooks pointed at $public_url"
    else
      fail "webhook wiring failed: $(printf '%s' "$wire_out" | tr -d '\n' | tail -c 300)"
    fi
  else
    ok '3 webhooks already current'
  fi

  i=0
  while (( i < ${#HOOK_PATHS[@]} )); do
    code="$(http_status "$public_url${HOOK_PATHS[$i]}" POST '{}' 'ngrok-skip-browser-warning: 1')"
    if [[ $code == 200 ]]; then
      ok "tunnel POST ${HOOK_PATHS[$i]} -> 200"
    else
      fail "tunnel POST ${HOOK_PATHS[$i]} -> $code"
    fi
    i=$((i + 1))
  done
fi

# ---------------------------------------------------------------------------
# 9b. demo catalogue (go-kart) - converge step
# ---------------------------------------------------------------------------
# A restored dump carries no kart, so converge has to be able to put it back.
# The seeder is idempotent - it reports SKIPPED when everything is in place.
step '9b/10  demo catalogue (go-kart items + BOM)'

gokart_script="$ROOT_DIR/ops/scripts/seed-gokart-demo.py"
if (( VERIFY_ONLY )); then
  skip 'demo seeders skipped (--verify-only changes nothing)'
elif [[ ! -f $gokart_script ]]; then
  fail "go-kart seeder missing: $gokart_script"
elif (( ! site_present )); then
  fail 'no site to seed - skipping the go-kart catalogue'
else
  bench_sh_root 'mkdir -p /tmp/scripts' >/dev/null
  docker cp "$gokart_script" "$BENCH:/tmp/scripts/seed-gokart-demo.py" >/dev/null
  bench_sh_root 'chown frappe /tmp/scripts/seed-gokart-demo.py' >/dev/null
  capture seed_out bench_sh "cd /home/frappe/frappe-bench && SITE_NAME=$SITE ./env/bin/python /tmp/scripts/seed-gokart-demo.py" || true
  if printf '%s' "$seed_out" | grep -q 'go-kart demo seed: OK'; then
    seed_writes="$(printf '%s\n' "$seed_out" | grep -cE '^[[:space:]]+(CREATED|UPDATED)[[:space:]]' || true)"
    if [[ ${seed_writes:-0} =~ ^[0-9]+$ ]] && (( seed_writes > 0 )); then
      change "go-kart catalogue converged ($seed_writes record(s) created or updated)"
    else
      ok 'go-kart catalogue already current (GO-KART + BOM present)'
    fi
  else
    fail "go-kart seeding failed: $(printf '%s' "$seed_out" | tr -d '\n' | tail -c 400)"
  fi
fi

# ---------------------------------------------------------------------------
# 9c. MES demo data
# ---------------------------------------------------------------------------
# Voltra P1 items, BOMs, workstations, demo work orders and job cards, plus the
# go-kart cell, routed BOM, stock and an open go-kart order. Runs after 9b
# because the go-kart cell needs the GO-KART items. Idempotent.
step '9c/10  MES demo data (items, BOMs, workstations, work orders, job cards)'

mes_script="$ROOT_DIR/ops/scripts/seed-mes-demo.sh"
MES_FILES=(seed_mes.py products.yaml setup/gokart_setup.py sites/p1-shah-alam.yaml)

if (( VERIFY_ONLY )); then
  skip 'MES seeder skipped (--verify-only changes nothing)'
elif [[ ! -f $mes_script || ! -d $MES_DIR ]]; then
  fail "MES seeder missing: $mes_script or $MES_DIR"
elif (( ! site_present )); then
  fail 'no site to seed - skipping the MES demo data'
else
  bench_sh_root 'rm -rf /tmp/mes-seed && mkdir -p /tmp/mes-seed/setup /tmp/mes-seed/sites /tmp/scripts' >/dev/null
  for f in "${MES_FILES[@]}"; do
    docker cp "$MES_DIR/$f" "$BENCH:/tmp/mes-seed/$f" >/dev/null
  done
  docker cp "$mes_script" "$BENCH:/tmp/scripts/seed-mes-demo.sh" >/dev/null
  bench_sh_root 'chown -R frappe /tmp/mes-seed /tmp/scripts/seed-mes-demo.sh' >/dev/null
  capture mes_out bench_sh "SITE_NAME=$SITE bash /tmp/scripts/seed-mes-demo.sh /tmp/mes-seed" || true
  if printf '%s' "$mes_out" | grep -q 'MES demo seed: OK'; then
    ok "$(printf '%s\n' "$mes_out" | grep -E '^seed-mes: items' | tail -1 | sed 's/^[[:space:]]*//')"
  else
    fail "MES demo seeding failed: $(printf '%s' "$mes_out" | tr -d '\n' | tail -c 400)"
  fi
fi

# ---------------------------------------------------------------------------
# 10. verify
# ---------------------------------------------------------------------------
step '10/10  verification'

erp_ping="$(http_status "http://localhost:$ERPNEXT_PORT/api/method/ping")"
if [[ $erp_ping == 200 ]]; then ok "ERPNext   http://localhost:$ERPNEXT_PORT"; else fail "ERPNext -> $erp_ping"; fi

planner_health="$(curl -s --max-time 10 "http://localhost:$PLANNER_PORT/api/health" 2>/dev/null || true)"
planner_ok=0
if printf '%s' "$planner_health" | grep -q '"status"'; then
  planner_ok=1
elif [[ "$(http_status "http://localhost:$PLANNER_PORT/api/health")" == 200 ]]; then
  planner_ok=1
fi
if (( planner_ok )); then ok "Planner   http://localhost:$PLANNER_PORT"; else fail "Planner on :$PLANNER_PORT not healthy"; fi

nr_root="$(http_status "http://localhost:$NODE_RED_PORT/")"
if [[ $nr_root == 200 ]]; then ok "Node-RED  http://localhost:$NODE_RED_PORT"; else fail "Node-RED -> $nr_root"; fi

flow_summary="$(curl -s --max-time 15 "http://localhost:$NODE_RED_PORT/flows" 2>/dev/null || true)"
read -r nr_nodes nr_in < <(printf '%s' "$flow_summary" | "$PYTHON" -c '
import json, sys
try:
    flow = json.load(sys.stdin)
except Exception:
    raise SystemExit(0)
print(len(flow), sum(1 for n in flow if n.get("type") == "http in"))
' 2>/dev/null || true) || true
nr_nodes="${nr_nodes:-0}"; nr_in="${nr_in:-0}"
if (( nr_nodes >= 40 && nr_in >= 3 )); then
  ok "flow deployed: $nr_nodes nodes, $nr_in http endpoints"
else
  fail "flow looks incomplete: $nr_nodes nodes, $nr_in endpoints"
fi

for p in /delivery-note /stock-entry /stock-recon; do
  code="$(http_status "http://localhost:$NODE_RED_PORT$p" POST '{}')"
  if [[ $code == 200 ]]; then ok "local POST $p -> 200"; else fail "local POST $p -> $code"; fi
done

if [[ -n $ERP_TOKEN ]]; then
  if api_token_ok "$ERP_TOKEN"; then ok 'ERPNext API token authenticates'; else fail 'ERPNext API token rejected'; fi
fi

# ---------------------------------------------------------------------------
# summary
# ---------------------------------------------------------------------------
printf '\n'
if (( ${#issues[@]} == 0 )); then
  printf '%s%s%s\n' "$c_green" "$RULE" "$c_reset"
  if (( ${#optional[@]} == 0 )); then
    printf '%s  SETUP COMPLETE - all checks pass%s\n' "$c_green" "$c_reset"
  else
    printf '%s  SETUP COMPLETE (core demo) - optional integrations skipped%s\n' "$c_green" "$c_reset"
  fi
  printf '%s%s%s\n' "$c_green" "$RULE" "$c_reset"
else
  printf '%s%s%s\n' "$c_red" "$RULE" "$c_reset"
  printf '%s  SETUP INCOMPLETE - %d problem(s)%s\n' "$c_red" "${#issues[@]}" "$c_reset"
  printf '%s%s%s\n' "$c_red" "$RULE" "$c_reset"
fi

printf "  ERPNext   : http://localhost:%s   (Administrator / admin, site '%s')\n" "$ERPNEXT_PORT" "$SITE"
printf '  Planner   : http://localhost:%s\n' "$PLANNER_PORT"
printf '  Node-RED  : http://localhost:%s\n' "$NODE_RED_PORT"
printf '  ngrok API : http://localhost:%s\n' "$NGROK_API_PORT"
[[ -n $public_url ]] && printf '  Public    : %s\n' "$public_url"

if (( ${#fixed[@]} > 0 )); then
  printf '\n  changes made:\n'
  for m in "${fixed[@]}"; do printf '    - %s\n' "$m"; done
fi
if (( ${#issues[@]} > 0 )); then
  printf '\n  outstanding:\n'
  for m in "${issues[@]}"; do printf '    - %s\n' "$m"; done
fi
if (( ${#optional[@]} > 0 )); then
  printf '\n  skipped (optional - the core demo still works):\n'
  for m in "${optional[@]}"; do printf '    - %s\n' "$m"; done
fi
printf '\n'

# ---------------------------------------------------------------------------
# 11. optional: hand off to the erpnext-planner agent (custom doctypes)
# ---------------------------------------------------------------------------
launch_planner=0
if (( ! VERIFY_ONLY && ${#issues[@]} == 0 )); then
  if (( LAUNCH_PLANNER )); then
    launch_planner=1
  elif (( ! NON_INTERACTIVE )); then
    answer=''
    read -r -p 'Launch the erpnext-planner agent to design custom doctypes? [y/N] ' answer || true
    [[ ${answer:-} =~ ^(y|yes)$ ]] && launch_planner=1
  fi
fi

if (( launch_planner )); then
  if ! command -v opencode >/dev/null 2>&1; then
    warn 'opencode is not on PATH - install it (npm i -g opencode-ai), then run: opencode . --agent erpnext-planner'
  else
    printf '\n%sOpening opencode with the erpnext-planner agent (it will start the interview).%s\n' "$c_cyan" "$c_reset"
    printf '%sAnswer the questions, review the Spec + Impact Matrix, then reply "approved" to begin coding.%s\n' "$c_cyan" "$c_reset"
    opencode "$ROOT_DIR" --agent erpnext-planner \
      --prompt 'Start a new ERPNext customization: run your interview protocol, then produce the Requirements Spec + Impact Matrix + Implementation Plan and wait for my approval.' || true
  fi
fi

(( ${#issues[@]} == 0 )) || exit 1
exit 0
