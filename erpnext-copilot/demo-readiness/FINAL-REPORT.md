# SHRDC ERPNext v16 manufacturing demo: final readiness report

Date: 2 Dec 2026. Covers the 7-phase demo-readiness run (1 to 2 Dec 2026). Detail per phase: `demo-readiness/PHASE-NOTES.md`.

## Verdict: READY WITH CAVEATS

The demo stack is complete, consistent across every app, branded SHRDC, and covered by a validator that ends ALL GREEN
(88 pass, 2 warn, 0 fail on 2 Dec after the final commits). It also survives a restart, a recreate and a stop/start. Before showing it to a client, decide on the
two "Late" showcase orders and open the Appsmith MES once in your own browser (see "Before the demo").

## What is demo-ready

- **ERPNext v16** (stack `comp_demo`, site `frontend`, :8000):
  - The data is clean: no orphans, drafts, ledger drift or Error Log rows, and no Shopify leftovers or Go-Kart/power-tool mixing.
  - The default company stays SHRDC.
  - The Go-Kart cell P1-GKA-01 runs its own BOM, `BOM-GO-KART-003`.
- **Showcase orders**:
  - Go-Kart: `MFG-WO-2026-00235`, job cards PO-JOB00420–422 at P1-GKA-01.
  - SHRDC drill: `MFG-WO-2026-00203` and drill plan `MFG-PP-2026-00009` (orders 00224–00230).
- **Appsmith MES** (:8081):
  - Build steps come from ERPNext (the approved assembly workflow, or the BOM lines and operation instructions).
  - Badge sign-in accepts SHRDC employees.
  - Serial-numbered parts must be scanned before Issue, and finished units are handed to item_tracking.
- **Barcodes**:
  - One compact identifier per label: unit serial = barcode (e.g. `WHL-00873`). New batches are named `B-YYMM-NNN`. The old 8-digit codes still scan.
  - The printed sheets for the showcase orders are in `demo-barcodes/`.
- **Production Scheduler** (:3001):
  - Branded SHRDC.
  - It no longer invents stock: the automatic 100,000-unit receipts are gone.
  - New work orders take their company from the BOM.
- **SHRDC Copilot** (Lowdefy :3011, helper :4010/floor): the 3D warehouse floor shows only live ERPNext data, with all 13 workbenches including P1-GKA-01.
- **Metabase** (:3005):
  - Provisioned idempotently by `metabase\provision.py` in the stack repo.
  - Connects through the read-only `shrdc_reporting` user.
  - Dashboards 8 (Production Overview), 9 (Shopfloor Quality (MES)) and 10 (Inventory & Traceability) show "SHRDC P1 Shah Alam" and no Voltra.
- **Validation**: `scripts\validate_demo.py`. It covers containers, endpoints, the data audit, the rolled-back 107-case scan matrix, Metabase, branding, company defaults and the cross-app E2E for both showcase orders.

## How to start, validate, present and reset

All in `DEMO-RUNBOOK.md`:

- **Start**: §0 and §7. Run `docker compose --env-file .env --env-file versions.env start` plus `docker start appsmith` in the stack repo, then `.\start.ps1 -Port 3011 -NoOpen` in this repo.
- **Validate**: `python scripts\validate_demo.py --wait 600`. It must end ALL GREEN; warnings are allowed.
- **Present**: §4, including E2 "One order, every screen".
- **Reset**: §6. Use `mes/setup/demo_reset.py`, then regenerate the label sheets, update the order constants in `test_scan_matrix.py`, and pass the new order numbers to the validator.
- **Fix a validator failure**: §5.

## Evidence

- `demo-readiness/validation-2026-12-02.txt`: the phase 6 run, 88 pass, 2 warn, 0 fail. It came after restart, recreate and stop/start tests that each came out ALL GREEN.
- Phase 7 final run, after the commits: `demo-readiness/validation-2026-12-02-phase7.txt`. ALL GREEN: 88 pass, 2 warn (the Late orders), 0 fail, exit 0.
- Scan matrix: 107/107 pass, 0 commits, nothing left behind (phase 4, and every validator run since).
- Metabase provisioning: re-runs print `0 created, 0 updated, 0 archived`, and drift is repaired.
- `demo-readiness/data-audit.md` and `demo-readiness/barcode-architecture.md`.
- Backups taken before every phase that wrote anything are in `F:\ERPNEXT\erpnextcomp_demo\backups\phase2-…` to `phase6-20261202\`, plus the Appsmith Mongo dumps under `mes/state/`. Both locations are git-ignored.

## Code and where it lives

- **erpnext-copilot** (branch `demo`, remote `muhddan0-wq/Lowdefy-ERPNext-Integrations-Test`):
  - MES: build steps from ERPNext, serial scans before issue.
  - Data scripts: audit, cleanup, Go-Kart cell, unit numbering, floor logistics.
  - SHRDC copilot branding and a live-only 3D floor.
  - Regenerated label sheets.
  - The validator, scan matrix and readiness docs.
  - This report and the phase notes.
- **Stack repo** `erpnextcomp_demo` (new branch `demo`, remote `msf4-0/erpnext-v16-integrations-demo`):
  - Metabase provisioning.
  - Scheduler: no auto stock, company from the BOM, SHRDC branding.
  - item_tracking: compact serial and batch numbers.
  - Setup scripts: seed an empty site, install missing apps.
  - Shopify store fallback removed.
- **Never committed**: `.env` files, `mes/.secrets/`, Appsmith dumps and `backups/`. The staged diffs were scanned for the live `.env` and API-key values: none found.

## Before the demo

1. **The showcase orders show "Late"** (planned 30 Nov / 1 Dec). The validator warns about this. To fix it, do a clean build with `DEMO_START` set to the demo morning (runbook §6). That gives new order numbers and new label sheets.
2. **Open the Appsmith MES** at `http://localhost:8081` (Shopfloor) in your own browser. It was only checked through the Mongo DSL, the MES API and a dev harness.
3. **Sign in to Metabase** at `http://localhost:3005` and open SHRDC Demo. It was checked through signed embed URLs and the API.

## Open items and caveats

- **Bench container cannot be recreated from the repo compose.** The live bench has bind mounts for item_tracking, barcode_shrdc, metabase_integration and my_invois that the compose file lacks, and dsh_bridge was copied in with `docker cp`. Restart it, never recreate it (runbook §7). Making the compose match the live bench is a team decision.
- **Copilot does not start on its own after a reboot.** Run `start.ps1` (:4010 helper, :3011 Lowdefy). The containers come back by themselves.
- **`setup\start.ps1` cold path** runs `setup.ps1`, which may rotate tokens. Prefer `compose start` or `-NoWiring`. Not run end to end.
- **After a demo reset**, update GOKART_WO/DRILL_WO/PLAIN_WO in `test_scan_matrix.py` by hand and regenerate the sheets. New units will be numbered like `MOT-00915`, and new batches like `B-2612-001`.
- **Missing Go-Kart photos**: the Go-Kart items and RM-LABEL/RM-MANUAL/RM-CASE-BMC have no image, so the station shows "No photo". When you set one, use `frappe.db.set_value`, never `Item.save`, because the Shopify hooks call the live store.
- **No MES Assembly Workflow for GO-KART.** The station falls back to the BOM lines and operation instructions, which works.
- **Empty MES quality and genealogy cards in Metabase.** There are no scans yet since the reset. They fill once orders are scanned and finished.
- **Plain-text data source passwords.** Metabase has no `MB_ENCRYPTION_SECRET_KEY`, so they sit in plain text in its schema. Do not refresh `seed/metabase-db.sql.gz` from live.
- **Not physically tested**: no USB scanner read of the new labels, and the scheduler's "create work order" path was not run end to end (it would create a real order).
- **item_tracking gaps**: desk stock moves outside the MES leave item_tracking units stale unless `tracked_items` is filled. The known SHRDC residuals (serial_ledger_mismatch 1, tracked_ledger_mismatch 4) are left as they are.
- **Shopify**:
  - The site scheduler stays disabled; enabling it would re-import archived Shopify records.
  - 35 items share a `shopify_product_id`. That is a store-side decision.
- **Cosmetic**:
  - The Appsmith app is still named "MES TEST".
  - The copilot sider logo renders at 0×0 in this Lowdefy layout.
  - `ensure_metabase.ps1` steps 3/4 reference old helper scripts (only reached when the Metabase admin is missing).
  - The ERPNext desk still shows the plant company "Voltra Power Tools Sdn Bhd" on work orders and stock entries, by design.
