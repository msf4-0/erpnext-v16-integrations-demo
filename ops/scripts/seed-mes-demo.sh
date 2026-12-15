#!/usr/bin/env bash
# ---------------------------------------------------------------------------
# seed-mes-demo.sh - load the MES demo data next to the go-kart catalogue.
#
# Usage (inside the bench container, after seed-gokart-demo.py):
#
#     SITE_NAME=frontend bash seed-mes-demo.sh /mes-seed
#
# The argument is a copy of erpnext-copilot/mes. Order matters:
#
#   1. seed_mes.py      Voltra P1 masters: 59 items, 17 BOMs with routings,
#                       warehouses, holiday list, plant floor, 12 workstations,
#                       and the demo Production Plan, which makes the drill,
#                       rotary hammer and saw work orders and their job cards.
#   2. gokart_setup.py  The go-kart cell P1-GKA-01 (copied from P1-FAL-01, so
#                       step 1 must run first), its three operations, the
#                       routed go-kart BOM, go-kart stock and an open go-kart
#                       work order with job cards. Needs the GO-KART items from
#                       seed-gokart-demo.py.
#
# Both steps are idempotent: seed_mes.py skips what exists and the demo plan
# when the company already has one; gokart_setup.py --seed skips stock and
# orders that are already there. Safe on every boot.
# ---------------------------------------------------------------------------
set -euo pipefail

MES_DIR="${1:-/mes-seed}"
SITE="${SITE_NAME:-frontend}"
SITE_YAML="${MES_SITE_YAML:-${MES_DIR}/sites/p1-shah-alam.yaml}"
GOKART_SETS="${GOKART_STOCK_SETS:-8}"
GOKART_ORDERS="${GOKART_ORDERS:-3}"
BENCH=/home/frappe/frappe-bench
WORK="${BENCH}/sites/mes_seed"

for f in seed_mes.py products.yaml setup/gokart_setup.py; do
    if [ ! -f "${MES_DIR}/${f}" ]; then
        echo "seed-mes: ${MES_DIR}/${f} is missing" >&2
        exit 1
    fi
done
[ -f "${SITE_YAML}" ] || { echo "seed-mes: site file ${SITE_YAML} is missing" >&2; exit 1; }

mkdir -p "${WORK}"
cp "${MES_DIR}/seed_mes.py" "${MES_DIR}/products.yaml" "${MES_DIR}/setup/gokart_setup.py" "${WORK}/"
cp "${SITE_YAML}" "${WORK}/site.yaml"

cd "${BENCH}/sites"
export FRAPPE_SITE="${SITE}"
PY="${BENCH}/env/bin/python"

echo "seed-mes: MES masters, BOMs, workstations, demo work orders and job cards"
"${PY}" -W ignore mes_seed/seed_mes.py mes_seed/products.yaml mes_seed/site.yaml

echo "seed-mes: go-kart cell, routed BOM, stock and work order"
"${PY}" -W ignore mes_seed/gokart_setup.py mes_seed/site.yaml --seed \
    --stock-sets "${GOKART_SETS}" --orders "${GOKART_ORDERS}"

"${PY}" - <<'PY'
import os

import frappe
import yaml

frappe.init(site=os.environ["FRAPPE_SITE"], sites_path=".")
frappe.connect()
company = yaml.safe_load(open("mes_seed/site.yaml"))["company"]["name"]
open_wo = {"company": company, "docstatus": 1, "status": ("not in", ["Completed", "Closed", "Cancelled"])}
counts = {
    "items": frappe.db.count("Item", {"item_code": ("like", "FG-%")}) + frappe.db.count("Item", {"item_code": ("like", "SA-%")})
    + frappe.db.count("Item", {"item_code": ("like", "RM-%")}),
    "boms": frappe.db.count("BOM", {"company": company, "docstatus": 1, "is_active": 1}),
    "workstations": frappe.db.count("Workstation", {"name": ("like", "P1-%")}),
    "open work orders": frappe.db.count("Work Order", open_wo),
    "job cards": frappe.db.count("Job Card", {"company": company, "docstatus": ("<", 2)}),
    "go-kart items": frappe.db.count("Item", {"item_code": ("in", ["GO-KART", "FRM-001", "WHL-001", "STR-001", "SEAT-001"])}),
    "go-kart open work orders": frappe.db.count("Work Order", dict(open_wo, production_item="GO-KART")),
}
print("seed-mes: " + ", ".join(f"{k} {v}" for k, v in counts.items()))
missing = [k for k, v in counts.items() if not v]
frappe.destroy()
if missing:
    raise SystemExit("seed-mes: nothing found for " + ", ".join(missing))
print("== MES demo seed: OK ==")
PY
