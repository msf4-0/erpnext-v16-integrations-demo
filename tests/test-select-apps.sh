#!/bin/bash
# ---------------------------------------------------------------------------
# Unit tests for infra/docker/select-apps.sh (bake-time app selection).
#
# The resolver runs inside the bench image build and decides WHICH custom
# apps get baked. A regression here silently produces an image that is
# missing apps (or ships apps nobody selected), which only surfaces much
# later as "app X is not installed on the site". These tests exercise the
# full behaviour matrix through the SELECT_APPS_* path overrides, so no
# Docker daemon or image build is required.
#
# Usage:  bash tests/test-select-apps.sh   (from anywhere)
# Exit:   0 = all cases pass, 1 = at least one failure.
# ---------------------------------------------------------------------------
set -u

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
RESOLVER="$ROOT/infra/docker/select-apps.sh"

[ -x "$RESOLVER" ] || { echo "FAIL: $RESOLVER is missing or not executable"; exit 1; }

BASE="$(mktemp -d)"
trap 'rm -rf "$BASE"' EXIT

# The five vendored custom apps, in apps.lock order.
ALL="barcode_shrdc shopify item_tracking metabase_integration my_invois"

write_lock() {
    # $1 = lock path; writes the standard apps.lock content.
    {
        echo "barcode:barcode_shrdc"
        echo "shopify:shopify"
        echo "item-tracking:item_tracking"
        echo "metabase-integration:metabase_integration"
        echo "my-invois:my_invois"
    } > "$1"
}

reset_reqs() {
    rm -rf "$BASE/reqs"
    mkdir -p "$BASE/reqs"
    local app
    for app in $ALL; do
        mkdir -p "$BASE/reqs/$app"
        echo "placeholder" > "$BASE/reqs/$app/requirements.txt"
    done
}

fail_count=0

# run <desc> <expect-rc> <expect-selected-space-list> [ENV=val ...]
run() {
    local desc="$1" expect_rc="$2" expect_sel="$3"
    shift 3
    local lock="$BASE/apps.lock"
    write_lock "$lock"
    reset_reqs
    (
        export SELECT_APPS_LOCK="$lock"
        export SELECT_APPS_LIST="$BASE/list"
        export SELECT_APPS_REQS="$BASE/reqs"
        env "$@" "$RESOLVER"
    ) > "$BASE/out" 2>&1
    local rc=$?
    if [ "$rc" != "$expect_rc" ]; then
        echo "FAIL[$desc]: resolver rc=$rc, expected $expect_rc"
        sed 's/^/    /' "$BASE/out"
        fail_count=$((fail_count + 1))
        return
    fi
    if [ "$expect_rc" = "0" ]; then
        # The list file always starts with frappe + erpnext; the custom apps
        # follow in lock order.
        local got
        got="$(tail -n +3 "$BASE/list" | tr '\n' ' ' | sed 's/ $//')"
        if [ "$got" != "$expect_sel" ]; then
            echo "FAIL[$desc]: selected='$got', expected='$expect_sel'"
            fail_count=$((fail_count + 1))
            return
        fi
        # Requirements of every excluded app must have been pruned, and the
        # requirements of every selected app must still be present.
        local app
        for app in $ALL; do
            case " $expect_sel " in
                *" $app "*)
                    [ -d "$BASE/reqs/$app" ] || { echo "FAIL[$desc]: reqs/$app pruned but app is selected"; fail_count=$((fail_count + 1)); } ;;
                *)
                    [ -d "$BASE/reqs/$app" ] && { echo "FAIL[$desc]: reqs/$app kept but app is excluded"; fail_count=$((fail_count + 1)); } ;;
            esac
        done
        # The rewritten lock must contain exactly the selected entries.
        local lock_apps
        lock_apps="$(sed 's/.*://' "$lock" | tr '\n' ' ' | sed 's/ $//')"
        if [ "$lock_apps" != "$expect_sel" ]; then
            echo "FAIL[$desc]: rewritten lock='$lock_apps', expected='$expect_sel'"
            fail_count=$((fail_count + 1))
        fi
    fi
    echo "ok[$desc]"
}

# --- default behaviour: nothing set -> every vendored app is baked ---------
run "default bakes all apps"            0 "$ALL"
run "empty BENCH_APPS = default"        0 "$ALL" BENCH_APPS=
run "per-app key set to empty = default" 0 "$ALL" BENCH_APPS_BARCODE=

# --- master switch ----------------------------------------------------------
run "BENCH_APPS=none bakes nothing"     0 "" BENCH_APPS=none
run "BENCH_APPS subset"                 0 "barcode_shrdc shopify" BENCH_APPS="barcode_shrdc shopify"
run "BENCH_APPS single"                 0 "my_invois" BENCH_APPS=my_invois
run "BENCH_APPS unknown app fails"      1 "" BENCH_APPS=nonexistent
run "master wins over per-app keys"     0 "shopify" BENCH_APPS=shopify BENCH_APPS_BARCODE=1

# --- per-app selection mode -------------------------------------------------
run "one per-app key selects one app"   0 "barcode_shrdc" BENCH_APPS_BARCODE=1
run "two per-app keys"                  0 "shopify my_invois" BENCH_APPS_SHOPIFY=1 BENCH_APPS_MY_INVOIS=yes
run "unset keys are skipped"            0 "" BENCH_APPS_MY_INVOIS=0
run "negative value excludes"           0 "barcode_shrdc shopify" BENCH_APPS_BARCODE=1 BENCH_APPS_SHOPIFY=1 BENCH_APPS_MY_INVOIS=no
run "false excludes"                    0 "barcode_shrdc" BENCH_APPS_BARCODE=1 BENCH_APPS_SHOPIFY=false
run "all keys on = all apps"            0 "$ALL" \
    BENCH_APPS_BARCODE=1 BENCH_APPS_SHOPIFY=1 BENCH_APPS_ITEM_TRACKING=1 \
    BENCH_APPS_METABASE_INTEGRATION=1 BENCH_APPS_MY_INVOIS=1

# --- malformed input ---------------------------------------------------------
lock="$BASE/bad.lock"
printf 'this-is-not-a-lock-line\n' > "$lock"
(
    export SELECT_APPS_LOCK="$lock" SELECT_APPS_LIST="$BASE/list" SELECT_APPS_REQS="$BASE/reqs"
    "$RESOLVER"
) > /dev/null 2>&1
if [ $? = "0" ]; then
    echo "FAIL[malformed lock line was accepted]"
    fail_count=$((fail_count + 1))
else
    echo "ok[malformed lock line rejected]"
fi

if (( fail_count > 0 )); then
    echo "FAILED: $fail_count test case(s)"
    exit 1
fi
echo "PASS: all select-apps.sh cases"
