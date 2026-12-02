#!/usr/bin/env bash
set -euo pipefail

cd /home/frappe/frappe-bench

# --- reject demo credentials in production ---------------------------
DEFAULT_SECRET_KEYS=""
[ "${DB_ROOT_PASSWORD:-}" != "admin" ] || DEFAULT_SECRET_KEYS="$DEFAULT_SECRET_KEYS DB_ROOT_PASSWORD"
[ "${DB_ROOT_PASSWORD:-}" != "__FILL_ME__" ] || DEFAULT_SECRET_KEYS="$DEFAULT_SECRET_KEYS DB_ROOT_PASSWORD"
[ "${ERPNEXT_ADMIN_PASSWORD:-}" != "admin" ] || DEFAULT_SECRET_KEYS="$DEFAULT_SECRET_KEYS ERPNEXT_ADMIN_PASSWORD"
[ "${ERPNEXT_ADMIN_PASSWORD:-}" != "__FILL_ME__" ] || DEFAULT_SECRET_KEYS="$DEFAULT_SECRET_KEYS ERPNEXT_ADMIN_PASSWORD"
[ "${METABASE_DB_PASS:-}" != "metabase_demo_2026" ] || DEFAULT_SECRET_KEYS="$DEFAULT_SECRET_KEYS METABASE_DB_PASS"
[ "${METABASE_DB_PASS:-}" != "__FILL_ME__" ] || DEFAULT_SECRET_KEYS="$DEFAULT_SECRET_KEYS METABASE_DB_PASS"
[ "${METABASE_ADMIN_PASSWORD:-}" != "DemoPass2026!" ] || DEFAULT_SECRET_KEYS="$DEFAULT_SECRET_KEYS METABASE_ADMIN_PASSWORD"
[ "${METABASE_ADMIN_PASSWORD:-}" != "__FILL_ME__" ] || DEFAULT_SECRET_KEYS="$DEFAULT_SECRET_KEYS METABASE_ADMIN_PASSWORD"
if [ -n "$DEFAULT_SECRET_KEYS" ]; then
  echo "startup policy: demo-default credentials:$DEFAULT_SECRET_KEYS"
else
  echo "startup policy: no demo-default credentials detected"
fi
ENV_MODE=$(printf '%s' "${ENVIRONMENT:-development}" | tr '[:upper:]' '[:lower:]')
if [ "$ENV_MODE" = "production" ] && [ -n "$DEFAULT_SECRET_KEYS" ]; then
  echo "ERROR: production startup refused; replace:$DEFAULT_SECRET_KEYS" >&2
  exit 1
fi

# --- node on PATH -----------------------------------------------------
# The frappe image ships node only under ~/.nvm/...; nothing adds it to
# PATH. Without this, every `bench build` (and therefore every asset
# rebuild) dies with "bin/sh: 1: node: not found". up.ps1 shims PATH for
# its own calls, but anything run by hand - or by a colleague following
# the troubleshooting guide - hits the failure.
NODE_BIN="$(ls -d /home/frappe/.nvm/versions/node/*/bin 2>/dev/null | tail -1)"
[ -n "$NODE_BIN" ] && export PATH="$NODE_BIN:$PATH"

# --- self-heal the site DB grant on EVERY container start -------------
# `bench new-site` creates the site's db_user bound to the bench
# container's IP at that moment (e.g. _3b8...@172.20.0.5). Any
# `docker compose down/up`, `create`, or Docker Desktop restart hands
# the container a NEW bridge IP, the grant stops matching, and the
# whole site 500s with:
#   (1045) Access denied for user '...'@'172.20.0.x' (using password: YES)
# Re-asserting a host-agnostic ('%') grant here makes the stack
# self-healing on every start without touching the data. Bounded
# (60 x 2 s) and best-effort - it must never block `bench serve`.
CFG="sites/${SITE_NAME:-frontend}/site_config.json"
if [ -f "$CFG" ]; then
  DU=$(sed -n 's/.*"db_user"[[:space:]]*:[[:space:]]*"\([^"]*\)".*/\1/p' "$CFG")
  DP=$(sed -n 's/.*"db_password"[[:space:]]*:[[:space:]]*"\([^"]*\)".*/\1/p' "$CFG")
  DN=$(sed -n 's/.*"db_name"[[:space:]]*:[[:space:]]*"\([^"]*\)".*/\1/p' "$CFG")
  if [ -n "$DU" ] && [ -n "$DP" ]; then
    for i in $(seq 1 60); do
      if MYSQL_PWD="$DB_ROOT_PASSWORD" mariadb -h db -uroot -e "SELECT 1" >/dev/null 2>&1; then
        MYSQL_PWD="$DB_ROOT_PASSWORD" mariadb -h db -uroot -e "CREATE USER IF NOT EXISTS '$DU'@'%' IDENTIFIED BY '$DP'; ALTER USER '$DU'@'%' IDENTIFIED BY '$DP'; GRANT ALL PRIVILEGES ON \`${DN:-$DU}\`.* TO '$DU'@'%'; FLUSH PRIVILEGES;" \
          && echo "db-grant: re-asserted $DU@%" || echo "db-grant: WARN could not re-assert $DU@%"
        break
      fi
      sleep 2
    done
  fi
fi

# --- Frappe Flow daemon (v16.60+) ----------------------------------
# Flow chats talk to a bench-local daemon over flow-server/flow.sock.
# `bench flow-server setup` is the only thing that provisions the site
# secret and launches it, and nothing runs it after a container
# recreate -> every restart left Flow at "flow server unreachable".
# Idempotent: setup() re-provisions and (re)starts the daemon.
if [ -f "$CFG" ] && [ -x env/bin/flow ]; then
  if ! command -v ps >/dev/null 2>&1; then rm -f flow-server/daemon.pid; fi
  timeout 120 bench flow-server setup >> logs/flow-server-boot.log 2>&1 \
    || echo "flow-server: WARN setup failed (see logs/flow-server.log)"
fi

setsid nohup env/bin/python -m frappe.realtime.server >> logs/realtime.log 2>&1 &
setsid nohup bench schedule > /tmp/bench-schedule.log 2>&1 &
setsid nohup bench worker --queue short,default,long >> logs/worker.log 2>&1 &
exec bench serve --port 8000
