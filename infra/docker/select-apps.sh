#!/bin/sh
# ---------------------------------------------------------------------------
# select-apps.sh - bake-time app selection for the bench image.
#
# Rewrites /tmp/apps.lock to the SELECTED app entries and records the resolved
# install list at /usr/local/bin/comp-demo-apps.list (frappe + erpnext first,
# then the selected custom apps, one per line). Every later build step - staged
# requirements, app sources, the source guard, .pth files, sites/apps.txt,
# asset symlinks, the import smoke test - reads the rewritten lock, so the
# whole image follows the selection. The installer baked into the image
# (install-all-apps.sh) and the convergence scripts read the list file, so a
# core-only build installs and verifies exactly what the image contains.
#
# Selection rules (first match wins):
#   1. BENCH_APPS set (non-empty) -> it wins:
#        BENCH_APPS=none                       -> no custom apps at all
#        BENCH_APPS="barcode_shrdc my_invois"  -> exactly those apps
#      (space-separated FRAPPE app names; unknown names fail the build)
#   2. else any BENCH_APPS_<KEY> non-empty -> selection mode:
#        empty/unset per app  -> skip (NOT baked)
#        0 / false / no       -> exclude
#        anything else        -> include
#      Keys: BENCH_APPS_BARCODE, BENCH_APPS_SHOPIFY, BENCH_APPS_ITEM_TRACKING,
#            BENCH_APPS_METABASE_INTEGRATION, BENCH_APPS_MY_INVOIS
#   3. else nothing set -> ALL apps (backwards compatible default).
#
# The requirements of excluded apps are pruned from /tmp/app-reqs as well, so
# the pip layer never installs dependencies of an app that is not baked.
#
# Runs inside the bench image build (as root) right after apps.lock and the
# per-app requirements.txt files are staged. Unit-testable via:
#   SELECT_APPS_LOCK / SELECT_APPS_LIST / SELECT_APPS_REQS  (path overrides)
# See tests/test-select-apps.sh for the behaviour matrix.
# ---------------------------------------------------------------------------
set -eu

LOCK="${SELECT_APPS_LOCK:-/tmp/apps.lock}"
LIST="${SELECT_APPS_LIST:-/usr/local/bin/comp-demo-apps.list}"
REQ_DIR="${SELECT_APPS_REQS:-/tmp/app-reqs}"

[ -f "$LOCK" ] || { echo "select-apps: ERROR: $LOCK not found" >&2; exit 1; }

# Per-app build-arg value for a frappe app name ("" when the app has no key).
per_app_value() {
    case "$1" in
        barcode_shrdc)        printf '%s' "${BENCH_APPS_BARCODE:-}" ;;
        shopify)              printf '%s' "${BENCH_APPS_SHOPIFY:-}" ;;
        item_tracking)        printf '%s' "${BENCH_APPS_ITEM_TRACKING:-}" ;;
        metabase_integration) printf '%s' "${BENCH_APPS_METABASE_INTEGRATION:-}" ;;
        my_invois)            printf '%s' "${BENCH_APPS_MY_INVOIS:-}" ;;
        *)                    printf '' ;;
    esac
}

# Explicit exclusions in selection mode.
is_negative() {
    case "$(printf '%s' "$1" | tr '[:upper:]' '[:lower:]')" in
        0|false|no) return 0 ;;
        *)          return 1 ;;
    esac
}

# --- parse the input lock into "src:app" pairs (lock order = install order) --
pairs=""
while IFS= read -r line || [ -n "$line" ]; do
    entry="${line%%#*}"
    entry="$(printf '%s' "$entry" | tr -d '\r' | sed -e 's/^[[:space:]]*//' -e 's/[[:space:]]*$//')"
    [ -n "$entry" ] || continue
    case "$entry" in
        *:*) ;;
        *) echo "select-apps: ERROR: malformed lock line (expected src:app): $line" >&2; exit 1 ;;
    esac
    src="${entry%%:*}"
    app="${entry##*:}"
    if [ -z "$src" ] || [ -z "$app" ]; then
        echo "select-apps: ERROR: malformed lock line: $line" >&2
        exit 1
    fi
    pairs="$pairs $src:$app"
done < "$LOCK"
if [ -z "$pairs" ]; then
    echo "select-apps: ERROR: $LOCK has no app entries" >&2
    exit 1
fi

# --- resolve the selection ----------------------------------------------------
master="${BENCH_APPS:-}"
master="$(printf '%s' "$master" | sed -e 's/^[[:space:]]*//' -e 's/[[:space:]]*$//')"
selected=""
mode=""

if [ -n "$master" ]; then
    # Rule 1: the master switch wins over every per-app key.
    mode="master (BENCH_APPS=$master)"
    if [ "$master" != "none" ]; then
        for want in $master; do
            hit=""
            for pair in $pairs; do
                if [ "${pair##*:}" = "$want" ]; then hit=yes; fi
            done
            if [ -z "$hit" ]; then
                echo "select-apps: ERROR: BENCH_APPS lists unknown app '$want'." >&2
                echo "select-apps: vendored apps:$(for pair in $pairs; do printf ' %s' "${pair##*:}"; done)" >&2
                exit 1
            fi
            case " $selected " in
                *" $want "*) ;;
                *) selected="$selected $want" ;;
            esac
        done
    fi
else
    # Rule 2 vs 3: any non-empty per-app key switches the build into
    # selection mode, where only explicitly enabled apps are baked.
    any=0
    for pair in $pairs; do
        if [ -n "$(per_app_value "${pair##*:}")" ]; then any=1; fi
    done
    if [ "$any" = "1" ]; then
        mode="selection (per-app BENCH_APPS_* keys)"
        for pair in $pairs; do
            app="${pair##*:}"
            val="$(per_app_value "$app")"
            if [ -z "$val" ]; then continue; fi        # empty/unset -> skip
            if is_negative "$val"; then continue; fi   # 0/false/no -> exclude
            case " $selected " in
                *" $app "*) ;;
                *) selected="$selected $app" ;;
            esac
        done
    else
        mode="default (nothing set - all apps)"
        for pair in $pairs; do
            selected="$selected ${pair##*:}"
        done
    fi
fi

# --- write outputs (always in lock order, frappe/erpnext first in the list) ---
tmp_lock="$LOCK.tmp"
tmp_list="$LIST.tmp"
: > "$tmp_lock"
# frappe + erpnext ship in the base image and always lead the install list.
printf 'frappe\nerpnext\n' > "$tmp_list"
count=0
for pair in $pairs; do
    app="${pair##*:}"
    src="${pair%%:*}"
    case " $selected " in
        *" $app "*)
            printf '%s:%s\n' "$src" "$app" >> "$tmp_lock"
            printf '%s\n' "$app" >> "$tmp_list"
            count=$((count + 1))
            ;;
        *)
            # Drop the excluded app's staged requirements so the pip layer
            # never installs them either.
            if [ -d "$REQ_DIR/$app" ]; then rm -rf "$REQ_DIR/$app"; fi
            ;;
    esac
done
mv "$tmp_lock" "$LOCK"
mv "$tmp_list" "$LIST"

echo "select-apps: mode: $mode"
echo "select-apps: baking $count custom app(s); install list -> $LIST:"
sed 's/^/   /' "$LIST"