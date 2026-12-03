#!/usr/bin/env bash
# ---------------------------------------------------------------------------
# seed-site.sh - create a working demo site WITHOUT running up.ps1.
#
# Runs as a one-shot compose service (`seed`) on a fresh clone. Three cases:
#
#   1. a site already exists            -> exit 0, do nothing (safe every boot)
#   2. seed/frontend-database.sql.gz     -> new-site + restore            (~5 min)
#      exists
#   3. no dump                          -> exit 1 with instructions
#
# Case 2 is the whole point: a clone gets the demo data (items, barcodes,
# company, planner work orders, demo user) in a fraction of the 25-35 minutes a
# full `up.ps1` provisioning run takes, because it never re-creates the 900
# tables one by one.
# ---------------------------------------------------------------------------
set -euo pipefail
cd /home/frappe/frappe-bench

SITE="${SITE_NAME:-frontend}"
DB_ROOT_PASSWORD="${DB_ROOT_PASSWORD:-admin}"
ADMIN_PASSWORD="${ADMIN_PASSWORD:-admin}"
# Host port Metabase is published on. The dashboard URL is embedded in the
# /metabase page, so it must use THIS stack's port, not the default 3005.
METABASE_PORT="${METABASE_PORT:-3005}"
SEED_DIR="/seed"
DUMP="${SEED_DIR}/frontend-database.sql.gz"

echo "== seed: site '${SITE}' =="

# --- case 1: already provisioned -------------------------------------------
if [ -f "sites/${SITE}/site_config.json" ]; then
    echo "seed: sites/${SITE} already exists - nothing to do"
    # The container's own startup block re-creates .pth/assets, so no work here.
    exit 0
fi

# --- case 3: nothing to restore from ---------------------------------------
if [ ! -f "${DUMP}" ]; then
    echo "seed: no site and no ${DUMP}."
    echo "      Run 'docker compose run --rm seed' after adding a dump, or run"
    echo "      up.ps1 to provision from scratch (~25-35 min)."
    exit 1
fi

if [ -d "sites/${SITE}" ]; then
    echo "seed: removing half-created sites/${SITE}"
    rm -rf "sites/${SITE}"
fi

# --- recreate the bench scaffolding a fresh bench_sites volume lacks -------
# `bench init` normally writes these; on a clone the volume is empty, and
# without them new-site talks to localhost:3306 instead of the db service.
# A fresh bench_sites volume has no logs/ directory. bench only creates it during
# `bench init`, so on a restored volume every python entrypoint dies with
#   FileNotFoundError: '/home/frappe/logs/database.log'
mkdir -p logs
mkdir -p frontend/logs
mkdir -p sites/assets
mkdir -p sites
# sites/apps.txt MUST list every app before the first `bench migrate` below.
# Docker copies the image's sites/ into a fresh volume, so the file always
# exists - usually with only frappe + erpnext - and the old "write it only if
# missing" guard never fired. Frappe's migrate then treats every DocType of an
# app missing from apps.txt as an orphan and DELETES it (Tracked Item, Barcode
# Printing, ...). Merge the full list unconditionally instead.
echo "seed: ensuring every app is listed in sites/apps.txt"
touch sites/apps.txt
if [ -s sites/apps.txt ] && [ -n "$(tail -c 1 sites/apps.txt)" ]; then printf '\n' >> sites/apps.txt; fi
for app in frappe erpnext barcode_shrdc shopify item_tracking metabase_integration my_invois; do
    [ -d "apps/${app}" ] || continue
    grep -qx "${app}" sites/apps.txt || echo "${app}" >> sites/apps.txt
done
echo "seed: sites/apps.txt -> $(tr '\n' ' ' < sites/apps.txt)"

# --- db/redis endpoints in the GLOBAL config ---------------------------------
# The base image ships a sites/common_site_config.json containing only
# `default_site`, and Docker copies image content into a fresh named volume.
# The old guard ("write it only if the file is missing") therefore never fired
# on a clean clone, so every bench command in this container resolved
# db_host=localhost:3306 / redis://localhost:6379 and `bench migrate` aborted
# with "Service redis_cache is not running" - while the site itself kept serving
# without cache/queue. Merge the keys unconditionally instead of skipping.
echo "seed: ensuring db/redis keys in sites/common_site_config.json"
/home/frappe/frappe-bench/env/bin/python - <<'PY'
import json
import os

path = "/home/frappe/frappe-bench/sites/common_site_config.json"
cfg = {}
if os.path.exists(path):
    try:
        with open(path) as handle:
            cfg = json.load(handle) or {}
    except Exception:  # noqa: BLE001
        cfg = {}
cfg.update(
    {
        "db_host": "db",
        "db_port": 3306,
        "redis_cache": "redis://redis-cache:6379",
        "redis_queue": "redis://redis-queue:6379",
        "redis_socketio": "redis://redis-queue:6379",
        "socketio_port": 9000,
    }
)
with open(path, "w") as handle:
    json.dump(cfg, handle, indent=1)
print("seed: common_site_config ->", ", ".join(sorted(cfg)))
PY

# --- case 2: create the site record, then restore over it -------------------
# new-site is needed even though the dump contains everything: it creates the
# DB user + schema and writes site_config.json with credentials that the dump
# does not carry. The restore then replaces the empty schema's contents.
echo "seed: creating site record (this is the slow part, ~4-5 min)"
# --db-host/--db-port explicitly: the db service, never localhost. Do NOT use
# --no-mariadb-socket here - it pins db_host to 127.0.0.1 and new-site dies with
# "Can't connect to server on '127.0.0.1' (115)", because MariaDB is a service
# in this stack, not a socket inside this container.
bench new-site "${SITE}" \
    --db-host db \
    --db-port 3306 \
    --mariadb-root-password "${DB_ROOT_PASSWORD}" \
    --admin-password "${ADMIN_PASSWORD}" \
    --force

# Bind the default site. Without this the bench answers
# `404 localhost does not exist` for every request, because Frappe resolves the
echo "seed: setting default site -> ${SITE}"
bench use "${SITE}"

echo "seed: restoring ${DUMP}"
bench --site "${SITE}" restore "${DUMP}" \
    --mariadb-root-password "${DB_ROOT_PASSWORD}" \
    --force

# The restored DB carries the previous site's db_password; align it with the
# fresh site_config.json so the running bench can actually log in.
echo "seed: migrating + clearing cache"
bench --site "${SITE}" migrate --skip-search-index || true
bench --site "${SITE}" clear-cache
bench --site "${SITE}" clear-website-cache || true

# --- turn the scheduler back on ---------------------------------------------
# The dump carries System Settings.enable_scheduler = 0, so a restored site had
# the scheduler switched off even though setup.ps1 step 5b starts `bench
# schedule`. start_scheduler -> enqueue_events_for_all_sites -> (scheduler.py
# :118) is_scheduler_inactive() -> is_scheduler_disabled() reads THIS field, so
# the process ran and enqueued nothing: tabScheduled Job Log stayed at 0 rows
# and no scheduled job ever fired on a fresh clone.
# It must go through System Settings; `bench set-config enable_scheduler 1`
# writes site_config.json, which is_scheduler_disabled() does not consult.
echo "seed: enabling the scheduler (System Settings.enable_scheduler)"
bench --site "${SITE}" execute frappe.utils.scheduler.enable_scheduler \
    || echo "seed: WARN - could not enable the scheduler; scheduled jobs will not fire" >&2

# --- all eight apps: install whatever the dump predates ---------------------
# The dump was taken at some earlier point in the demo's life, so it does not
# carry every app that is now in the image (historically it lacked my_invois;
# item_tracking / metabase_integration were mounted and installed by hand).
# Rather than special-casing one app per restore, run the SAME canonical
# installer the bench image ships. It is idempotent, ordered, and fails loudly
# if an app cannot be installed - a silently half-installed site is the bug
# this whole package exists to remove.
#   SKIP_APPS="my_invois" opts a conflicting LHDN layer out for one site.
echo "seed: installing all apps (idempotent; the dump covers most of them)"
# Prefer the checkout's copy (mounted read-only at /sandbox-scripts): a prebuilt
# image published before an installer fix would otherwise keep running the
# old, buggy logic on every fresh clone.
INSTALLER=/usr/local/bin/install-all-apps.sh
if [ -f /sandbox-scripts/install-all-apps.sh ]; then
    INSTALLER=/sandbox-scripts/install-all-apps.sh
fi
echo "seed: installer -> ${INSTALLER}"
if [ ! -f "${INSTALLER}" ]; then
    echo "seed: ERROR - ${INSTALLER} is missing from the bench image." >&2
    echo "      The image is older than P7; rebuild with: docker compose build bench" >&2
    exit 1
fi
SITE_NAME="${SITE}" bash "${INSTALLER}"

# Re-assert a host-agnostic grant: the restored dump's user was created bound to
# some old container IP, which is the classic post-restore 1045 failure.
DU=$(sed -n 's/.*"db_user"[[:space:]]*:[[:space:]]*"\([^"]*\)".*/\1/p' "sites/${SITE}/site_config.json")
DP=$(sed -n 's/.*"db_password"[[:space:]]*:[[:space:]]*"\([^"]*\)".*/\1/p' "sites/${SITE}/site_config.json")
DN=$(sed -n 's/.*"db_name"[[:space:]]*:[[:space:]]*"\([^"]*\)".*/\1/p' "sites/${SITE}/site_config.json")
if [ -n "${DU}" ] && [ -n "${DP}" ]; then
    MYSQL_PWD="${DB_ROOT_PASSWORD}" mariadb -h db -uroot -e "
        CREATE USER IF NOT EXISTS '${DU}'@'%' IDENTIFIED BY '${DP}';
        ALTER USER '${DU}'@'%' IDENTIFIED BY '${DP}';
        GRANT ALL PRIVILEGES ON \`${DN:-$DU}\`.* TO '${DU}'@'%';
        FLUSH PRIVILEGES;" || echo "seed: WARN could not re-assert grant for ${DU}"
fi

# --- self-check: a restore that silently produced an empty site is the exact
# failure this service exists to prevent, so fail loudly instead of letting the
# stack come up empty. bash quoting is clean here; doing this from PowerShell
# through docker exec is what made the earlier count unreliable.
ITEM_COUNT=$(bench --site "${SITE}" execute frappe.db.count --args "['Item']" 2>/dev/null | tail -1 | tr -d '[:space:]')
echo "seed: items after restore: ${ITEM_COUNT:-unknown}"
case "${ITEM_COUNT}" in
    ''|0) echo "seed: ERROR - restore produced no Item rows"; exit 1 ;;
esac

# --- go-kart demo catalogue -------------------------------------------------
# The committed dump predates the Go-Kart demo, and the `seed_demo_manufacturing`
# patch only builds the generic 15-item dataset. Without this step a fresh clone
# restores a site with no kart at all, which is easy to mistake for "the seeder
# is broken". The seeder is idempotent: on a volume that already has the kart it
# reports SKIPPED for every row, so it is safe on every boot.
GOKART_SEEDER="/sandbox-scripts/seed-gokart-demo.py"
if [ -f "${GOKART_SEEDER}" ]; then
    echo "seed: go-kart demo catalogue (items, prices, BOM, serials)"
    if ! SITE_NAME="${SITE}" /home/frappe/frappe-bench/env/bin/python "${GOKART_SEEDER}"; then
        echo "seed: WARN go-kart seeding failed - the kart BOM will be missing" >&2
    fi
else
    echo "seed: WARN ${GOKART_SEEDER} not mounted - skipping go-kart demo data" >&2
fi

# --- MES demo data ------------------------------------------------------------
# The MES pages need the Voltra P1 items, BOMs, workstations and open work
# orders with job cards, and the go-kart needs its routed BOM on cell P1-GKA-01
# so its orders get job cards too. None of that is in the dump. Idempotent.
MES_SEEDER="/sandbox-scripts/seed-mes-demo.sh"
if [ -f "${MES_SEEDER}" ] && [ -d /mes-seed ]; then
    echo "seed: MES demo data (items, BOMs, workstations, work orders, job cards, go-kart cell)"
    if ! SITE_NAME="${SITE}" bash "${MES_SEEDER}" /mes-seed; then
        echo "seed: WARN MES demo seeding failed - the MES pages will be empty" >&2
    fi
else
    echo "seed: WARN ${MES_SEEDER} or /mes-seed not mounted - skipping MES demo data" >&2
fi

# --- Metabase metadata (dashboards + the ERPNext data source) --------------
# Metabase keeps its own metadata in the `metabase` schema, which a `bench
# backup` of the SITE does not contain. Without this, every clone gets a blank
# Metabase: no admin, no ERPNext data source, no "ERPNext Monitoring" dashboard.
MB_DUMP="/seed/metabase-db.sql.gz"
if [ -f "${MB_DUMP}" ]; then
    MB_TABLES=$(MYSQL_PWD="${DB_ROOT_PASSWORD}" mariadb -h db -uroot -N -B \
        -e "select count(*) from information_schema.tables where table_schema='metabase'" 2>/dev/null || echo 0)
    if [ "${MB_TABLES:-0}" = "0" ]; then
        echo "seed: restoring Metabase metadata (dashboards + ERPNext data source)"
        gunzip -c "${MB_DUMP}" | MYSQL_PWD="${DB_ROOT_PASSWORD}" mariadb -h db -uroot \
            || echo "seed: WARN Metabase restore failed - BI will start empty"
    else
        echo "seed: Metabase already initialised (${MB_TABLES} tables) - skipping"
    fi

    # A restored Metabase dump carries the previous site's database name and
    # its public dashboard UUID. Rebind the data source to the database that
    # this restore actually created, and persist the dashboard URL in the
    # site config so the /metabase page works immediately.
    echo "seed: binding Metabase data source to ${DN}"
    MYSQL_PWD="${DB_ROOT_PASSWORD}" mariadb -h db -uroot -e "
        CREATE USER IF NOT EXISTS 'metabase_user'@'%' IDENTIFIED BY 'metabase_demo_2026';
        ALTER USER 'metabase_user'@'%' IDENTIFIED BY 'metabase_demo_2026';
        -- Metabase must own its OWN metadata schema. Granting only SELECT on the
        -- ERPNext database (as this script used to) leaves the container unable
        -- to open its app DB:
        --   Access denied for user 'metabase_user'@'%' to database 'metabase'
        -- and Metabase shuts itself down, so the /metabase page never loads even
        -- though the seeded dashboards are present. A pre-existing dev machine
        -- had this grant from manual setup, which hid the bug.
        GRANT ALL PRIVILEGES ON \`metabase\`.* TO 'metabase_user'@'%';
        GRANT SELECT, SHOW VIEW ON \`${DN}\`.* TO 'metabase_user'@'%';
        UPDATE metabase.metabase_database
           SET details = JSON_SET(details, '$.dbname', '${DN}', '$.host', 'db',
                                  '$.port', 3306, '$.user', 'metabase_user',
                                  '$.password', 'metabase_demo_2026')
         WHERE name = 'ERPNext';
        FLUSH PRIVILEGES;" || echo "seed: WARN could not rebind Metabase data source"

    MB_UUID=$(MYSQL_PWD="${DB_ROOT_PASSWORD}" mariadb -h db -uroot -N -B \
        -e "select public_uuid from metabase.report_dashboard where id=2 and public_uuid is not null limit 1" 2>/dev/null || true)
    if [ -n "${MB_UUID:-}" ]; then
        /home/frappe/frappe-bench/env/bin/python - "$SITE" "$MB_UUID" "$METABASE_PORT" <<'PY'
import json
import sys

site, uuid, mb_port = sys.argv[1], sys.argv[2], sys.argv[3]
path = f"/home/frappe/frappe-bench/sites/{site}/site_config.json"
with open(path) as handle:
    cfg = json.load(handle)
cfg["metabase_dashboard_url"] = f"http://localhost:{mb_port}/public/dashboard/{uuid}"
with open(path, "w") as handle:
    json.dump(cfg, handle, indent=1)
print(f"seed: metabase_dashboard_url -> {cfg['metabase_dashboard_url']}")
PY
    fi
fi

echo "seed: done - site '${SITE}' restored"
