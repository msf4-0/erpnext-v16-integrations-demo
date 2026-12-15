#!/usr/bin/env bash
set -Eeuo pipefail

ROOT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../../.." && pwd)"
cd "$ROOT_DIR"

if [[ "${1:-}" == "--help" ]]; then
  cat <<'HELP'
Usage: ./install-apps-linux.sh

Install the custom apps that are BAKED INTO the bench image into an
already-provisioned comp_demo site. The set comes from the image's baked list
(/usr/local/bin/comp-demo-apps.list, written by infra/docker/select-apps.sh
from the BENCH_APPS* build args): a full image installs barcode_shrdc, shopify,
item_tracking, metabase_integration, my_invois; a core-only image
(BENCH_APPS=none) installs nothing and exits 0. Images published before the
baked list existed fall back to the classic five-app set.
Run ./up-linux.sh first (up-linux.sh already installs these, so this
script is only useful for re-running the installer by hand).
For a one-shot install of every app use the image-baked canonical installer:
  docker compose -p comp_demo --env-file .env --env-file versions.env \
    exec -T bench bash /usr/local/bin/install-all-apps.sh
This does not configure Shopify credentials, Node-RED, ngrok, the planner, or
demo data.
HELP
  exit 0
fi
if (( $# > 0 )); then
  echo "ERROR: this installer takes no options; use --help for details." >&2
  exit 2
fi

for tool in docker python3 curl; do
  if ! command -v "$tool" >/dev/null 2>&1; then
    echo "ERROR: $tool is required." >&2
    exit 1
  fi
done
docker compose version >/dev/null
docker info >/dev/null

[[ -f .env ]] || { echo "ERROR: .env is missing; run ./up-linux.sh first." >&2; exit 1; }
[[ -f versions.env ]] || { echo "ERROR: versions.env is missing." >&2; exit 1; }
python3 ops/scripts/validate-env.py --env-file .env

env_value() {
  awk -F= -v key="$1" '
    /^[[:space:]]*#/ || !index($0, "=") { next }
    $1 == key { sub(/^[^=]*=/, ""); print; exit }
  ' "$2"
}

SITE_NAME="$(env_value SITE_NAME .env)"
SITE_NAME="${SITE_NAME:-frontend}"
ERPNEXT_PORT="$(env_value ERPNEXT_PORT .env)"
ERPNEXT_PORT="${ERPNEXT_PORT:-8000}"
FRAPPE_SERIES="$(env_value FRAPPE_SERIES versions.env)"
[[ "$FRAPPE_SERIES" =~ ^[0-9]+$ ]] || {
  echo "ERROR: FRAPPE_SERIES must be set in versions.env." >&2
  exit 1
}

compose() {
  docker compose -p comp_demo --env-file .env --env-file versions.env \
    -f docker-compose.yml "$@"
}

bench_id="$(compose ps -q bench)"
if [[ -z "$bench_id" ]] || [[ "$(docker inspect -f '{{.State.Running}}' "$bench_id" 2>/dev/null || true)" != true ]]; then
  echo "ERROR: the bench container is not running; run ./up-linux.sh first." >&2
  exit 1
fi
if ! compose exec -T -e "SITE_NAME=$SITE_NAME" bench \
  bench --site "$SITE_NAME" list-apps >/dev/null 2>&1; then
  echo "ERROR: site '$SITE_NAME' is not provisioned; run ./up-linux.sh first." >&2
  exit 1
fi

# The app set is whatever the image was built with: read the list baked by
# infra/docker/select-apps.sh and drop frappe/erpnext (base image, never
# reinstalled here). A missing/empty list file means an image published before
# the list existed -> fall back to the classic five custom apps.
baked_list="$(compose exec -T bench cat /usr/local/bin/comp-demo-apps.list 2>/dev/null || true)"
if [[ -n "$baked_list" ]]; then
  mapfile -t apps < <(printf '%s\n' "$baked_list" | tr -d '\r' \
    | grep -vE '^[[:space:]]*$' | grep -vE '^(frappe|erpnext)$')
else
  apps=(barcode_shrdc shopify item_tracking metabase_integration my_invois)
fi
if (( ${#apps[@]} == 0 )); then
  echo "This image is core-only (no custom apps baked) - nothing to install."
  exit 0
fi
echo "Apps baked into this image: ${apps[*]}"
for app in "${apps[@]}"; do
  if ! compose exec -T bench test -d "/home/frappe/frappe-bench/apps/$app"; then
    echo "ERROR: mounted app source '$app' is missing from the bench container." >&2
    exit 1
  fi
done

stage_dir=/tmp/comp-demo-installer
compose exec -T -u root bench mkdir -p "$stage_dir/lib" "$stage_dir/recipes"
docker cp ops/scripts/install-app.sh "$bench_id:$stage_dir/"
docker cp ops/scripts/fix-barcode-v16-renderdeps.sh "$bench_id:$stage_dir/"
docker cp ops/scripts/lib/common.sh "$bench_id:$stage_dir/lib/"
for recipe in barcode_shrdc item_tracking; do
  docker cp "ops/recipes/$recipe.yaml" "$bench_id:$stage_dir/recipes/"
done
compose exec -T -u root bench chown -R frappe:frappe "$stage_dir"

# The render-deps fixer hard-fails its barcode probe, so only run it when a
# barcode/tracking app is actually baked into the image.
if printf '%s\n' "${apps[@]}" | grep -qxE 'barcode_shrdc|item_tracking'; then
  echo "Preparing barcode rendering dependencies..."
  compose exec -T -u root bench bash "$stage_dir/fix-barcode-v16-renderdeps.sh"
fi

for app in "${apps[@]}"; do
  recipe=""
  case "$app" in
    barcode_shrdc|item_tracking)
      recipe="$stage_dir/recipes/$app.yaml"
      ;;
  esac
  echo "Installing $app..."
  compose exec -T -e "SITE_NAME=$SITE_NAME" bench \
    bash "$stage_dir/install-app.sh" "$app" @mounted "$FRAPPE_SERIES" "$recipe"
done

# install-app.sh skips an app that is already in tabInstalled Application, but
# "installed" is not "synced": a migrate that ran while an app was missing from
# sites/apps.txt deletes its DocTypes as orphans. The canonical installer checks
# every DocType each app ships and re-migrates when any is missing, so running
# it here turns this script into a repair for such a site, not just a no-op.
echo "Checking every app DocType is present (install-all-apps.sh)..."
docker cp ops/scripts/install-all-apps.sh "$bench_id:$stage_dir/"
compose exec -T -u root bench chown frappe:frappe "$stage_dir/install-all-apps.sh"
compose exec -T -e "SITE_NAME=$SITE_NAME" -e "SKIP_APPS=${SKIP_APPS:-}" bench \
  bash "$stage_dir/install-all-apps.sh"

for app in "${apps[@]}"; do
  if compose exec -T bench test -d \
    "/home/frappe/frappe-bench/apps/$app/$app/public"; then
    echo "Building $app assets..."
    compose exec -T -e "APP=$app" bench bash -lc \
      'export PATH="$(ls -d /home/frappe/.nvm/versions/node/*/bin 2>/dev/null | tail -1):$PATH"; cd /home/frappe/frappe-bench && bench build --app "$APP"'
  fi
done

compose restart bench
site_url="http://localhost:${ERPNEXT_PORT}/api/method/ping"
echo "Waiting for ERPNext at http://localhost:${ERPNEXT_PORT}..."
for _ in $(seq 1 80); do
  if curl --fail --silent --max-time 5 \
    -H "Host: $SITE_NAME" "$site_url" >/dev/null 2>&1; then
    app_list="$(compose exec -T -e "SITE_NAME=$SITE_NAME" bench \
      bench --site "$SITE_NAME" list-apps)"
    printf '%s\n' "$app_list"
    for app in "${apps[@]}"; do
      if ! grep -qE "^${app}([[:space:]]|$)" <<<"$app_list"; then
        echo "ERROR: $app is not listed as installed." >&2
        exit 1
      fi
    done
    echo
    echo "Custom apps are installed on site '$SITE_NAME'."
    echo "Shopify, Node-RED, ngrok, planner setup, and demo data are separate."
    exit 0
  fi
  sleep 3
done

echo "ERROR: ERPNext did not answer its ping endpoint. Check: docker compose logs bench" >&2
exit 1
