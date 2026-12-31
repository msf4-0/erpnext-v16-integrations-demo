# syntax=docker/dockerfile:1.7
# infra/docker/bench.Dockerfile
#
# Builds a SELF-CONTAINED bench image for comp_demo: frappe + erpnext v16 +
# custom apps + their Python dependencies, installed AT BUILD TIME.
#
# P7 (reproducible fresh deployment): the image must contain every app the
# site installs, so a clean clone needs no bind mounts, no `docker cp`, no
# manual folder placement. The apps are vendored in ./repos (git-tracked) and
# staged here according to infra/docker/apps.lock. The build FAILS LOUDLY if any app
# source is missing or malformed - a partially-populated image is worse than no
# image.
#
# Build:  docker compose build bench
#         (from the repository root; reads ERPNEXT_BASE from versions.env)
#   or:   docker build -f infra/docker/bench.Dockerfile \
#           --build-arg ERPNEXT_BASE=frappe/erpnext:v16.61.0 -t comp_demo-bench:v16 .
#
# App selection (see infra/docker/select-apps.sh for the full rules):
#   BENCH_APPS=none                    -> core-only image (frappe + erpnext, no customs)
#   BENCH_APPS="barcode_shrdc my_invois" -> exactly those custom apps
#   (unset)                            -> ALL vendored apps (backwards-compatible default)
#   Per-app keys BENCH_APPS_BARCODE / _SHOPIFY / _ITEM_TRACKING /
#   _METABASE_INTEGRATION / _MY_INVOIS select individual apps when BENCH_APPS
#   is unset. The resolved install list is baked to
#   /usr/local/bin/comp-demo-apps.list for the installer and converge scripts.

ARG ERPNEXT_BASE
FROM ${ERPNEXT_BASE}

USER root

# App-selection build args (consumed by /tmp/select-apps.sh below; declared
# here, after FROM, because they do not affect the base image choice).
ARG BENCH_APPS=""
ARG BENCH_APPS_BARCODE=""
ARG BENCH_APPS_SHOPIFY=""
ARG BENCH_APPS_ITEM_TRACKING=""
ARG BENCH_APPS_METABASE_INTEGRATION=""
ARG BENCH_APPS_MY_INVOIS=""

# ---------------------------------------------------------------------------
# Stage infra/docker/apps.lock and ONLY each app's requirements.txt FIRST,
# then resolve the app selection. Running the resolver before the slow apt/pip
# layers means a bad selection fails the build in seconds, not after half an
# hour. Each requirements.txt is normalized later (strip CR and UTF-8 BOM,
# drop blank/comment lines) so empty or BOM-only files don't trip pip.
# ---------------------------------------------------------------------------
COPY --chown=frappe:frappe infra/docker/apps.lock /tmp/apps.lock
COPY --chown=frappe:frappe \
    apps/barcode/requirements.txt \
    /tmp/app-reqs/barcode_shrdc/requirements.txt
COPY --chown=frappe:frappe \
    apps/shopify/requirements.txt \
    /tmp/app-reqs/shopify/requirements.txt
COPY --chown=frappe:frappe \
    apps/item-tracking/requirements.txt \
    /tmp/app-reqs/item_tracking/requirements.txt
COPY --chown=frappe:frappe \
    apps/metabase-integration/requirements.txt \
    /tmp/app-reqs/metabase_integration/requirements.txt
COPY --chown=frappe:frappe \
    apps/my-invois/requirements.txt \
    /tmp/app-reqs/my_invois/requirements.txt

# Rewrite apps.lock to the selected apps and bake the resolved install list
# (frappe + erpnext first, then the selected customs) to
# /usr/local/bin/comp-demo-apps.list. Requirements of excluded apps are
# pruned as well, so the pip layer below never installs their dependencies.
COPY infra/docker/select-apps.sh /tmp/select-apps.sh
RUN /tmp/select-apps.sh

# ---------------------------------------------------------------------------
# Native + Python deps for server-side barcode/QR rasterisation, plus redis
# (the running setup installed redis-server at runtime in the writable layer,
# which vanished on recreate, so it is baked here), plus procps.
# procps provides `ps`, which Frappe Flow's daemon lifecycle shells out to
# (flow/daemon/lifecycle.py `_is_daemon`); without it `bench flow-server
# setup/restart/stop` dies with FileNotFoundError: 'ps' once a daemon.pid exists.
# ---------------------------------------------------------------------------
RUN apt-get update -qq \
    && apt-get install -y -qq --no-install-recommends \
        libcairo2-dev \
        pkg-config \
        redis-server \
        procps \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /home/frappe/frappe-bench

# Server-side rasterisation + QR libs and per-app requirements into the bench
# venv using a BuildKit pip cache mount so rebuilds reuse downloaded wheels.
# The rasterisation trio is only needed by the barcode / item-tracking apps,
# so it is gated on the resolver's output: a core-only or unrelated build
# skips ~40 MB of wheels. A failing requirements file fails the build: a
# half-installed app is exactly the "Module import failed" class of bug this
# image exists to avoid. `--no-deps` is NOT used - transitive deps are wanted.
RUN --mount=type=cache,target=/root/.cache/pip \
    if grep -qx -e barcode_shrdc -e item_tracking /usr/local/bin/comp-demo-apps.list; then \
        echo "== barcode/item_tracking selected - installing reportlab qrcode pillow =="; \
        /home/frappe/frappe-bench/env/bin/pip install reportlab qrcode pillow; \
    else \
        echo "== no barcode/item_tracking selected - skipping reportlab qrcode pillow =="; \
    fi \
    && for req in /tmp/app-reqs/*/requirements.txt; do \
        [ -f "$req" ] || continue; \
        cleaned=$(tr -d '\r' < "$req" | sed -e 's/^\xef\xbb\xbf//' -e '/^[[:space:]]*$/d' -e '/^[[:space:]]*#/d'); \
        if [ -n "$cleaned" ]; then \
            echo "== pip install from $req =="; \
            printf '%s\n' "$cleaned" | /home/frappe/frappe-bench/env/bin/pip install -r /dev/stdin; \
        else \
            echo "== $req empty after normalization - nothing to install =="; \
        fi; \
    done \
    && rm -rf /tmp/app-reqs

# ---------------------------------------------------------------------------
# Stage all app sources in one `COPY apps/` pass and place each mapped app
# straight into `apps/<app>`. We deliberately do NOT use `bench get-app
# <local-path>`: bench 5.31.0 (in the current base image) regressed on local
# paths and aborts with "'App' object has no attribute 'org'". Copying into
# apps/ + writing the .pth files below is the equivalent install and does not
# hit the network.
# ---------------------------------------------------------------------------
COPY --chown=frappe:frappe apps/ /tmp/app-src/

RUN set -eu; \
    count=0; \
    while IFS= read -r line || [ -n "$line" ]; do \
        entry="${line%%#*}"; \
        entry="$(printf '%s' "$entry" | tr -d '\r' | sed -e 's/^[[:space:]]*//' -e 's/[[:space:]]*$//')"; \
        [ -n "$entry" ] || continue; \
        src_dir="${entry%%:*}"; \
        app="${entry##*:}"; \
        if [ ! -d "/tmp/app-src/$src_dir" ]; then \
            echo "BUILD ERROR: missing staged source /tmp/app-src/$src_dir for $app" >&2; \
            exit 1; \
        fi; \
        rm -rf "apps/$app"; \
        mv "/tmp/app-src/$src_dir" "apps/$app"; \
        count=$((count + 1)); \
    done < /tmp/apps.lock; \
    echo "app placement: $count custom app(s) placed (0 is valid: core-only build)"; \
    rm -rf /tmp/app-src

# The canonical first-time installer is baked in so the `seed` one-shot service
# and the bench container run the SAME code path (no bind mount needed).
COPY --chown=frappe:frappe ops/scripts/install-all-apps.sh /usr/local/bin/install-all-apps.sh
COPY --chown=frappe:frappe ops/scripts/install_apps.py /usr/local/bin/install_apps.py
COPY --chown=frappe:frappe infra/docker/entrypoint.sh /usr/local/bin/comp-demo-entrypoint.sh
RUN chmod 0755 /usr/local/bin/install-all-apps.sh /usr/local/bin/comp-demo-entrypoint.sh

USER frappe

# ---------------------------------------------------------------------------
# BUILD-TIME GUARD: every app in /tmp/apps.lock must look like a real Frappe
# app. This turns a missing/gutted source tree into a failed build instead of
# an image that starts and then dies with ModuleNotFoundError at first page load.
# ---------------------------------------------------------------------------
RUN set -eu; \
    fail=0; \
    count=0; \
    while IFS= read -r line || [ -n "$line" ]; do \
        entry="${line%%#*}"; \
        entry="$(printf '%s' "$entry" | tr -d '\r' | sed -e 's/^[[:space:]]*//' -e 's/[[:space:]]*$//')"; \
        [ -n "$entry" ] || continue; \
        app="${entry##*:}"; \
        count=$((count + 1)); \
        if [ ! -f "apps/$app/$app/hooks.py" ]; then \
            echo "BUILD ERROR: apps/$app/$app/hooks.py is missing (app source not vendored?)" >&2; fail=1; fi; \
        if [ ! -f "apps/$app/$app/__init__.py" ]; then \
            echo "BUILD ERROR: apps/$app/$app/__init__.py is missing" >&2; fail=1; fi; \
        if ! grep -qE '^__version__[[:space:]]*=' "apps/$app/$app/__init__.py" 2>/dev/null; then \
            echo "BUILD ERROR: apps/$app/$app/__init__.py has no __version__ (frappe cannot load it)" >&2; fail=1; fi; \
    done < /tmp/apps.lock; \
    [ "$fail" -eq 0 ] || exit 1; \
    echo "app-source guard: all $count custom app sources present and well-formed"

# ---------------------------------------------------------------------------
# Put each app on the bench venv's import path by writing its .pth file next to
# the frappe.pth / erpnext.pth that the base image already installed.
# ---------------------------------------------------------------------------
RUN SP=$(dirname "$(find /home/frappe/frappe-bench/env -name 'frappe.pth' -print -quit)") \
    && while IFS= read -r line || [ -n "$line" ]; do \
        entry="${line%%#*}"; \
        entry="$(printf '%s' "$entry" | tr -d '\r' | sed -e 's/^[[:space:]]*//' -e 's/[[:space:]]*$//')"; \
        [ -n "$entry" ] || continue; \
        app="${entry##*:}"; \
        printf '/home/frappe/frappe-bench/apps/%s\n' "$app" > "$SP/${app}.pth"; \
    done < /tmp/apps.lock \
    && ls -la "$SP"/*.pth

# ---------------------------------------------------------------------------
# Register every app in sites/apps.txt INSIDE the image.
# ---------------------------------------------------------------------------
RUN set -eu; \
    for f in sites/apps.txt apps.txt; do \
        [ -f "$f" ] || continue; \
        if [ -s "$f" ] && [ -n "$(tail -c 1 "$f")" ]; then printf '\n' >> "$f"; fi; \
        while IFS= read -r line || [ -n "$line" ]; do \
            entry="${line%%#*}"; \
            entry="$(printf '%s' "$entry" | tr -d '\r' | sed -e 's/^[[:space:]]*//' -e 's/[[:space:]]*$//')"; \
            [ -n "$entry" ] || continue; \
            app="${entry##*:}"; \
            grep -qx "$app" "$f" || echo "$app" >> "$f"; \
        done < /tmp/apps.lock; \
    done; \
    echo "sites/apps.txt:"; cat sites/apps.txt

# ---------------------------------------------------------------------------
# Bake the GLOBAL site config endpoints into the image.
# ---------------------------------------------------------------------------
RUN /home/frappe/frappe-bench/env/bin/python - <<'PY'
import json
import os

path = "/home/frappe/frappe-bench/sites/common_site_config.json"
os.makedirs(os.path.dirname(path), exist_ok=True)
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
print("baked common_site_config ->", ", ".join(sorted(cfg)))
PY

# ---------------------------------------------------------------------------
# BUILD-TIME ASSET SYMLINKS & HOOKS ASSET CHECK:
# ---------------------------------------------------------------------------
RUN /home/frappe/frappe-bench/env/bin/python - <<'PY'
import os
import re
import sys

bench_dir = "/home/frappe/frappe-bench"
assets_dir = os.path.join(bench_dir, "assets")
os.makedirs(assets_dir, exist_ok=True)

apps = []
with open("/tmp/apps.lock", encoding="utf-8") as handle:
    for raw in handle:
        line = raw.split("#", 1)[0].strip()
        if not line or ":" not in line:
            continue
        apps.append(line.split(":", 1)[1].strip())

errors = []

for app in apps:
    public_dir = os.path.join(bench_dir, "apps", app, app, "public")
    link_path = os.path.join(assets_dir, app)
    if os.path.isdir(public_dir):
        if os.path.islink(link_path) or os.path.exists(link_path):
            if os.path.islink(link_path) or os.path.isfile(link_path):
                os.unlink(link_path)
        os.symlink(f"../apps/{app}/{app}/public", link_path)

asset_ref_re = re.compile(r"""["'](/assets/[^"'\s)]+\.(?:js|css))["']""")
for app in apps:
    hooks_path = os.path.join(bench_dir, "apps", app, app, "hooks.py")
    if not os.path.isfile(hooks_path):
        continue
    with open(hooks_path, encoding="utf-8", errors="replace") as handle:
        active_lines = [
            line.split("#", 1)[0]
            for line in handle
            if not line.lstrip().startswith("#")
        ]
    content = "\n".join(active_lines)
    for match in asset_ref_re.findall(content):
        rel = match[len("/assets/"):]
        target = os.path.realpath(os.path.join(assets_dir, rel))
        if not os.path.isfile(target):
            errors.append(f"{hooks_path} references {match} -> missing target {target}")

if errors:
    for err in errors:
        print(f"BUILD ERROR (asset check): {err}", file=sys.stderr)
    sys.exit(1)
print("build-time assets & hooks.py asset check passed")
PY

# ---------------------------------------------------------------------------
# IMPORT SMOKE TEST + CLEANUP OF LOCK FILE: importing each app package is
# what Frappe does on every request (`load_doctype_module`). Catching it here
# means a missing dependency breaks the build, not the demo.
# ---------------------------------------------------------------------------
RUN cd /home/frappe/frappe-bench && env/bin/python - <<'PY'
import importlib, sys

apps = []
with open("/tmp/apps.lock", encoding="utf-8") as handle:
    for raw in handle:
        line = raw.split("#", 1)[0].strip()
        if not line or ":" not in line:
            continue
        apps.append(line.split(":", 1)[1].strip())

failed = []
for app in apps:
    try:
        mod = importlib.import_module(app)
        print(f"import ok: {app} {getattr(mod, '__version__', '?')}")
    except Exception as exc:                     # noqa: BLE001
        failed.append((app, repr(exc)))
if failed:
    for app, exc in failed:
        print(f"IMPORT FAILED: {app}: {exc}", file=sys.stderr)
    sys.exit(1)
PY

RUN rm -f /tmp/apps.lock /tmp/select-apps.sh

# The running stack runs `sleep infinity` and drives the bench via `exec`. Keep
# that contract so up.ps1's `Invoke-Bench` helpers work unchanged.
USER frappe
CMD ["sleep", "infinity"]
