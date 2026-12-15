# Demo readiness run (started 2026-12-01)

The full brief is the user's "MASTER PROMPT — ERPNext v16 Demo Readiness" (sections 1–16, incl. 16 Metabase provisioning).
Each phase runs in its own Claude session to save tokens. Each session: reads this file, does its phase, appends a
"Phase N result" section below (what changed, where, what was verified, what is still open), then starts a new session
for the next phase with the same instructions.

## Phases

1. Inspection (done, below)
2. ERPNext data audit + DB backup + Shopify/mixed-data cleanup + repeatable seed/reset (brief §3)
3. Single source of truth: Lowdefy copilot, Production Scheduler (:3001), Appsmith MES data sources, SHRDC branding, dynamic BOM/images/instructions (brief §4–6, §8)
4. Barcode / serial / batch architecture review + software scan tests (brief §7)
5. Metabase automated provisioning: read-only reporting user, collections, SQL questions, dashboards, idempotent script (brief §16)
6. Validation script, cross-app E2E tests for Go-Kart and SHRDC drill, Docker restart/recreate tests, documentation (brief §9–13)
7. Git commit + push + final report with READY verdict (brief §2, §15)

## Phase 1 result — inspection

### Two repositories
- `C:\Users\User\OneDrive\Documents\Default Project\erpnext-copilot` (this repo): Lowdefy copilot (:3011) + Node helper
  `server/copilot-api.mjs` (:4010, 3D floor at /floor) + `mes/` (Appsmith MES build, server scripts, seed/reset scripts:
  `mes/setup/demo_reset.py`, `gokart_setup.py`, `floor_logistics.py`, label exporters). Branch `demo`, remote
  `origin = github.com/muhddan0-wq/Lowdefy-ERPNext-Integrations-Test` (NOT msf4-0). Uncommitted at start:
  `mes/setup/demo_reset.py`, `server/vendor/warehouse-floor.html` (modified), `mes/setup/floor_logistics.py`,
  `demo-barcodes/drill-plan-PP-00009/` (untracked) — likely from a parallel session; do not discard.
- `F:\ERPNEXT\erpnextcomp_demo`: the stack repo, `origin = github.com/msf4-0/erpnext-v16-integrations-demo` (the repo the
  brief names). Branch `main`, no local `demo` branch. Uncommitted user work in `.env.example`, `docker-compose.yml`,
  `repos/barcode-shrdc-v16-fixed/.../barcode_printing.py`, `repos/item_tracking/*` (hooks, tracked_item, events),
  `sandbox/node-red/*`, `scheduler/PROJECT_CONTEXT.md`, `scheduler/frontend/src/components/SalesForecast.jsx`,
  `setup.ps1.ps1`, `infra/scripts/windows/start.ps1.ps1`, untracked `sandbox/scripts/fix-app-workspaces.py`. Do not discard.
- OPEN DECISION for phase 7 (ask the user): the brief says push `demo` to msf4-0, but the MES/Lowdefy work lives in the
  muhddan0-wq repo. Options: push each repo's own `demo` branch, or bring `mes/` into the msf4-0 repo.

### Running stack (compose project `comp_demo`, file `F:\ERPNEXT\erpnextcomp_demo\docker-compose.yml`, pins in `versions.env`)
- bench `comp_demo-bench-1` (:8000, image `comp_demo-bench:v16-live`, site `frontend`), db MariaDB 11.8 (`db_data` volume),
  redis x2, node-red :1880, scheduler `comp_demo-scheduler-1` :3001 (env ERPNEXT_URL=http://bench:8000 + SCHEDULER_ERPNEXT_API_KEY/SECRET),
  metabase `comp_demo-metabase-1` :3005 (v0.58.38.2, app DB = `metabase` schema in the same MariaDB, so persisted via db_data;
  ERPNext data source currently added by hand / restored from `seed/metabase-db.sql.gz`), webhook-sink :8088.
- Appsmith `appsmith` (:8081) is NOT in any compose file; standalone container with volume `appsmith-stacks`. App id
  `6b052824bf901dfb3528487d` ("MES TEST"); deploy via mongosh (see memory shopfloor-mes-state).
- PERSISTENCE RISKS found:
  - Live bench bind mounts differ from the repo compose: live has binds for `repos/barcode-shrdc-v16-fixed`,
    `repos/item_tracking`, `repos/metabase_integration`, `repos/my_invois`; repo compose only mounts `./repos/dsh` (dsh_bridge).
  - `dsh_bridge` was installed into the live container by `docker cp` (not a mount) → lost on container recreate.
  - Recreating bench from the repo compose today would drop item_tracking/metabase_integration/my_invois mounts.
  - Appsmith app state lives only in the `appsmith-stacks` volume; no export in a repo.
- PLN references: bench repo `sandbox/scripts/seed-demo-masters.py`, `seed_planner_demo.py`, `verify-milestones.py`,
  `repos/barcode-shrdc-v16-fixed/barcode_shrdc/demo.py`, `up.ps1.ps1`, docs. Copilot repo: only generated label HTML.
- "Voltra" appears in 19 files of the copilot repo. MES brand already shows SHRDC via `brand:` in the site yaml; ERPNext
  company for MES data is still "Voltra Power Tools Sdn Bhd" (VPT). Memory rule: never change ERPNext default/session company
  away from SHRDC.

### Rules carried forward
- Shopify app hooks Item/Customer/Sales Order and calls the LIVE store: never frappe.delete_doc/save those in scripts;
  Go-Kart items (GO-KART, FRM-001, SEAT-001, WHL-001, STR-001) are linked to live Shopify products.
- Destructive cleanup (cancel/delete/submit) needs explicit user confirmation in chat; back up the DB first.
- No code comments (repo convention). Never commit secrets (.env files).
- See memory files shopfloor-mes-state, mes-in-a-box-direction, erpnext-api-user, company-default-shrdc for traps.

## Phase 2 result — data audit, backup, cleanup (2026-12-01)

- **Backup**: `F:\ERPNEXT\erpnextcomp_demo\backups\phase2-20261201\20261201_135739-frontend-database.sql.gz` (8.06 MB,
  gzip OK, 767 tables) + site config JSON; also still inside the container under `sites/frontend/private/backups/`.
  `backups/` is git-ignored in the stack repo.
- **Audit**: `demo-readiness/data-audit.md` (counts, classification, Shopify analysis, plan, result). Re-runnable
  read-only audit: `mes/setup/data_audit.py` (run in bench from `sites/`, copies live in `sites/mes_seed/`).
- **Shopify finding**: customers/orders/items can't be deleted in the UI because the app's `on_trash` hooks call the live
  store and `raise_for_status()` (422 for customers with orders, 404 if gone) — and a successful delete deletes the live
  store record. The `all` scheduler jobs re-import anything missing, so deletes would be undone once the scheduler is on
  (it is currently **disabled** for site frontend). Fix used: archive (`disabled=1` by raw SQL). There are 0 Shopify
  Sales Orders (all 1,500 imports failed on 11 Nov). Every item, including Voltra RM/SA, has a live store product.
- **User-approved cleanup** (A–I + K) applied by new `mes/setup/demo_cleanup.py` (rule-based, idempotent, `--dry-run`),
  now also called by `demo_reset.py` before the wipe (`--no-cleanup` skips, `--cleanup-only` runs just it).
- **Go-Kart separated**: `gokart_setup.py` now builds its own cell `P1-GKA-01` (type `P1 Go-Kart Assembly`, ops Kart
  Chassis Assembly / Kart Wheel & Steering Fit / Kart Final Inspection), `BOM-GO-KART-003`, deactivates older Voltra
  Go-Kart BOMs and replaces their unstarted WOs. **The Go-Kart showcase order is now `MFG-WO-2026-00235`** (was 00223).
  Runbook + `demo-barcodes/README.md` + sheet updated. SHRDC's `BOM-GO-KART-001` stays the item default.
- **Verified**: audit re-run — all orphan/leftover/draft/mixing checks 0, Bin vs ledger 0, Error Log 0; ERPNext :8000,
  scheduler :3001 and copilot-api :4010/floor respond 200.
- **Files changed (uncommitted, phase 7 commits)**: new `mes/setup/data_audit.py`, `mes/setup/demo_cleanup.py`,
  `demo-readiness/data-audit.md`, `demo-barcodes/work-orders/MFG-WO-2026-00235_GO-KART.{html,csv}`; modified
  `mes/setup/demo_reset.py` (cleanup hook; the earlier PR/DN wipe line was already there uncommitted),
  `mes/setup/gokart_setup.py`, `DEMO-RUNBOOK.md`, `demo-barcodes/README.md`, `demo-barcodes/all-work-orders.csv`;
  deleted `demo-barcodes/work-orders/MFG-WO-2026-00223_GO-KART.{html,csv}`. A Barcode Printing doc
  `BP-2026-12-01-00001` was created by the label export (normal).
- **Open for later phases**:
  - Phase 3: check the MES Shopfloor, Plant Dashboard, Production Scheduler and the 3D floor show `P1-GKA-01` (the floor
    caps workstations via the saved `floor_max_workstations` setting; 12 shown before). No sector role maps to
    `P1 Go-Kart Assembly` yet (site yaml `sector_roles`); `operators` has no P1-GKA-01 entry. `MES-WF-00003` and the 8
    MES recipes point at the non-default `BOM-FG-DRL-800-001`. No MES assembly workflow exists for GO-KART.
  - Phase 4: 0 `Item Barcode` rows; SHRDC item_tracking WIP lag and the `SET-001` seat residual (data-audit.md §4);
    item_tracking units stay "In Stock" after MES consumption (known gap).
  - `demo-barcodes/drill-plan-PP-00009/README.md` (other session's untracked file) still names 00223 in its regenerate
    command; left untouched.
  - 35 items share a `shopify_product_id` (e.g. FG-DRL-800 / FG-DRL-800-B): store-side decision for the user.

## Phase 3 result — single source of truth, SHRDC branding, Go-Kart cell (2026-12-01/02)

- **Backups first**: `F:\ERPNEXT\erpnextcomp_demo\backups\phase3-20261201` (`20261201_142939-frontend-database.sql.gz`, gzip OK,
  site config JSON, and the scheduler's old `wo-timers.json`); Appsmith Mongo dump `mes/state/appsmith-db-backup-20261202-093559.gz`
  (git-ignored).
- **Findings**: every front end already reads ERPNext live over REST (no copies of ERPNext data). What was not ERPNext-driven:
  the 3D floor fell back to a built-in sample dataset, the scheduler invented stock and forced SHRDC on every new work order,
  the MES station wrote its build steps from a fixed wording list, and the floor capped workstations at the saved setting.
- **Lowdefy copilot / helper (this repo)**:
  - `server/copilot-api.mjs`: floor shows every workstation with open job cards even above `floor_max_workstations`
    (13 P1 cells incl. P1-GKA-01); Finished Goods label drops the company-abbr suffix ("P1 Finished Goods", no "- VPT");
    new setting `brand` (default SHRDC) passed to the floor page per request; floor config `liveOnly: true`.
  - `server/vendor/warehouse-floor.html`: with `liveOnly` it never shows sample data (banner "ERPNext is not reachable" /
    "No stock in the plant warehouses", retries); heading/title "<brand> Warehouse Floor"; mapping note says live data.
    The other session's uncommitted one-line change in this file is kept.
  - Branding: `public/logo.svg` text "SHRDC Copilot", breadcrumb root "SHRDC Control Centre" on all 9 pages,
    `lowdefy.yaml` name "SHRDC ERPNext Copilot". Copilot default company stays SHRDC (setting; the API user cannot read
    Global Defaults).
- **Production Scheduler (`F:\ERPNEXT\erpnextcomp_demo\scheduler`, stack repo, uncommitted)**:
  - `server.js`: removed `autoReplenishStock` (it posted 100,000-unit Material Receipts into SHRDC Stores whenever stock ran
    short). Shortage now returns "Not enough stock of X in ERPNext…" (only on real stock errors). New work orders take the
    company from the BOM and warehouses from that company's latest work order (fallback "Work In Progress/Finished Goods -
    <abbr>"); no more hard-coded SHRDC. `/api/schedule` only returns timers for job cards/orders that are live in ERPNext.
  - Branding: tab title/nav "SHRDC Production Scheduler", header and forecast subtitles start with "SHRDC ·".
  - Frontend rebuilt on the host (`frontend/node_modules` now exists, git-ignored), image rebuilt and only the scheduler
    container recreated (`docker compose --env-file .env --env-file versions.env build scheduler; up -d --no-deps scheduler`;
    compose config hash matched the live container before).
- **Appsmith MES (`mes/`)**:
  - `appsmith/widgets/station.js` (+ `station.css`): removed the fixed `STEP_RULES` wording. Build steps now come from the
    approved MES Assembly Workflow in ERPNext (step names, instructions, checklist, images); without one, from the order's BOM
    lines with item images from ERPNext plus a first step with the operation's work instructions (Job Card
    `custom_work_instructions` or Operation description).
  - `server_scripts/mes_sf_job.py`: returns `job.work_instructions`. Error texts in `_prelude.py`, `mes_sf_job/issue/
    progress/defect`, `mes_reschedule_job_card`, `mes_work_order_action/detail` name the plant ("is not on P1 Shah Alam
    Plant") instead of the Voltra company.
  - `sites/p1-shah-alam.yaml`: sector role `MES Go-Kart Assembly: P1 Go-Kart Assembly` (role created on the site) and
    operator `P1-GKA-01: Muhd Dan` (HR-EMP-00013, SHRDC). `mes_execution.operators` finds an operator by name in any company
    (no duplicates on reseed for the employees moved to SHRDC); `setup/export_badges.py` includes SHRDC employees.
  - Deployed: all mes_* server scripts (`install_server_scripts.py`), roles (`create_sector_roles.py`), Shopfloor page via
    mongosh (published + unpublished DSL, `lastDeployedAt` bumped).
  - Data: `MES-WF-00003.bom` label set to the default `BOM-FG-DRL-800-004` (the workflow resolves the live default BOM
    anyway). The 8 MES recipes are not read by any screen; left as they are.
- **Verified**:
  - Browser pane: `:4010/floor` and the copilot `/floor` page show "SHRDC Warehouse Floor", "Live · ERPNext", 13 workbenches
    incl. P1-GKA-01 (Kart Chassis Assembly) and the Go-Kart parts; breadcrumb "SHRDC Control Centre".
  - Browser pane: scheduler `:3001` title "SHRDC Production Scheduler", P1-GKA-01 row with PO-JOB00420/421/422; container has
    no `autoReplenishStock`; `/api/schedule` timers empty (stale 18 Nov entries gone).
  - REST as appsmith-mes: `mes_sf_dashboard` and `mes_sf_jobs` include P1-GKA-01 (3 job cards); `mes_sf_job PO-JOB00420`
    returns the 3 Go-Kart work-instruction lines and the 4 BOM lines.
  - MES dev harness (same widget code, live ERPNext): badge sign-in as HR-EMP-00013 (SHRDC) at Station P1-GKA-01 works,
    header shows SHRDC, BOM lines listed. `buildSteps` run in Node on live payloads: Go-Kart → operation instructions + Frame,
    Steering Wheel, 4 Wheel, Seat; FG-RH-800 → approved workflow steps with ERPNext images.
  - Mongo: published Shopfloor DSL contains the new step code, no `STEP_RULES`.
- **Not verified / still open**:
  - The real Appsmith app in a browser: the browser pane renders Appsmith blank and is signed out. Check
    `http://localhost:8081` Shopfloor in your own Chrome. The build page itself was not opened (it needs materials issued,
    a stock write); step data was checked in the harness/Node instead.
  - Scheduler work-order creation with a Voltra BOM was not run end to end (it would create a real work order).
  - Go-Kart items (GO-KART, FRM-001, STR-001, WHL-001, SEAT-001) and RM-LABEL/RM-MANUAL/RM-CASE-BMC have no image in
    ERPNext; the station shows "No photo". Setting Item.image must not go through Item.save (Shopify hooks): use raw
    `frappe.db.set_value` once photos exist.
  - No MES Assembly Workflow for GO-KART (the station uses BOM lines + operation instructions, which works).
  - The copilot sider logo renders at 0×0 in this Lowdefy layout (seen before the change too); the SHRDC text is in the
    breadcrumb and floor.
  - Appsmith app name is still "MES TEST" (not Voltra; rename only if the user wants).
  - After the 2026-12-02 reboot the copilot helper (:4010) and Lowdefy dev (:3011) were restarted by hand from this session;
    `start.ps1` is the normal way to start them.
  - Docs that name "Voltra Power Tools Sdn Bhd" (runbook, mes/*.md) describe the ERPNext data company correctly; left as is.

## Phase 4 result — barcode / serial / batch architecture and scan tests (2026-12-02)

- **Backups first**: `F:\ERPNEXT\erpnextcomp_demo\backups\phase4-20261202\20261202_094643-frontend-database.sql.gz` (gzip OK) +
  site config; Appsmith Mongo dump `mes/state/appsmith-db-backup-20261202-095951.gz` (git-ignored).
- **Architecture doc**: `demo-readiness/barcode-architecture.md` (identifiers, where each is made, scan resolution order,
  how scans drive stock, gaps table, tests).
- **User decision in chat (2026-12-02)**: one compact identifier per label, ERPNext looks up the rest. Unit serials become
  item prefix + 5 digits (`WHL-00873`), serial = barcode; new batches `B-YYMM-NNN`; the 6 printed demo batches
  `00000839`–`00000844` keep their numbers; old 8-digit unit labels keep scanning.
- **item_tracking (stack repo, uncommitted, bench restarted)**: `tracked_item.py` — `serial_prefix`, `_next_serial_no(item)`
  (prefix + 5 digits from the shared `MES-NUM-` counter, checked against Tracked Item and Serial No), `next_batch_number`,
  `reserve_batch_number` (`reserve_number` now returns a batch number too), `barcode_value` = serial (legacy `SN-` → 8 digits);
  `events.py` — `number_batch` uses `B-YYMM-NNN`; no tracked units are auto-created for serial-numbered items.
- **MES (this repo)**: `_prelude.py` — resolve order (unit barcode/serial → ERPNext serial of a serial item → tracking ID →
  other serial → legacy 8-digit → batch → Item Barcode → item code), `materials[].serial`, new `mes_attach_units`, batch IDs
  via `reserve_batch_number`; `mes_sf_issue.py` — serial-numbered materials must be scanned before Issue, scanned tracked
  units ride along as `tracked_items`; `mes_work_order_action.py` — finish hands scanned units to item_tracking (Consumed);
  `mes_sf_scan.py` — answer includes `warehouse`, `resolved_as`; `appsmith/widgets/station.js` — Issue page lists batch AND
  serial items ("Scan batch labels and serial numbers"). Deployed: all server scripts (install-mes.ps1 -Only scripts),
  Shopfloor page via mongosh (published + unpublished DSL, `lastDeployedAt` bumped).
- **Data**: `mes/setup/unit_barcodes.py` rewritten (plant company only, idempotent) and run: 150 P1 units renumbered
  (`GBX-00729`…, `HARN-`, `HSG-`, `MOT-`, `STR-00845..852`, `WHL-00853..884`). SHRDC units untouched.
- **Labels/docs**: sheets regenerated for 00235, 00203–00206 (`export_shopfloor_labels.py`, label text = serial + item; it
  created Barcode Printing `BP-2026-12-02-00001`, normal); `demo-barcodes/README.md` (new "How the codes work" table, new
  codes), `DEMO-RUNBOOK.md` (codes, scan frames/seats before Issue, finish effects), docstrings of `demo_reset.py`/`gokart_setup.py`.
- **Tests**: new `mes/setup/test_scan_matrix.py` (in-bench, runs the deployed server scripts as appsmith-mes, every scenario
  rolled back, commits blocked). Before the fixes 89/96 (gaps: colliding spare seat serial refused, Issue auto-picked unscanned
  serials, units stayed In Stock after finish). After: **107/107 pass**, 0 commits, nothing left behind (Tracked Item 223,
  Batch 6, Stock Entry 14, MES-NUM- 914, Error Log 0 — same as before). Full go-kart and drill batch runs incl. Issue,
  3 job cards, Finish, genealogy were exercised inside the rollback.
- **Verified over HTTP as appsmith-mes (read-only)**: `mes_sf_job PO-JOB00420` returns `serial: true` for FRM-001/SEAT-001;
  `mes_sf_issue PO-JOB00420` refuses with `scans_needed` [FRM-001, SEAT-001] and creates no stock entry; drill job lists
  4 unit + 6 batch materials; missing badge → 417, unknown operator → 403. `data_audit.py` re-run: only the known SHRDC
  residuals (serial_ledger_mismatch 1, tracked_ledger_mismatch 4). Label PNG `units/WHL-001/WHL-001-0037.png` shows `WHL-00873`.
- **No real scans/issues were written** to the demo orders (all write tests ran inside rolled-back transactions).
- **Not verified / still open**:
  - The Appsmith Shopfloor in a real browser (the pane is signed out; check `http://localhost:8081` in your Chrome): the
    published DSL contains the new Issue-page code and the JS parses, but the screen itself was not looked at.
  - A physical USB scanner read of the new labels (CODE128 from ERPNext's renderer, same as before).
  - Desk (non-MES) stock moves still leave item_tracking units stale unless `tracked_items` is filled (gap 7 in the doc).
  - SHRDC residuals (gap 6) left as is; `SET-001` serials kept.
  - `demo-barcodes/drill-plan-PP-00009/` (other session) still shows old 8-digit codes; they still scan.
  - A demo reset (`demo_reset.py`) will now create units like `MOT-00915…` and batches `B-2612-…`: regenerate the sheets after it.
  - Memory file shopfloor-mes-state updated to the new numbering.

## Phase 5 result — Metabase automated provisioning (2026-12-02)

- **Backups first**: `F:\ERPNEXT\erpnextcomp_demo\backups\phase5-20261202` — `20261202_100730-frontend-database.sql.gz`
  (bench backup, gzip OK) + site config, `metabase-schema-before.sql.gz` (mariadb-dump of the Metabase app schema, 124 tables
  + 13 views) and `env-before-phase5` (copy of the stack `.env`).
- **Where and why**: stack repo `F:\ERPNEXT\erpnextcomp_demo\metabase` (`provision.py`, `content.py`, `README.md`). That repo
  owns the Metabase service, its `.env` credentials, `seed/metabase-db.sql.gz` and `sandbox/scripts/ensure_metabase.ps1`; the
  queries only need the ERPNext schema, not MES code. Stdlib Python + `docker` CLI only (host Python has no `requests`).
- **What it does** (idempotent, `--dry-run`, `--rotate-password`, `--no-check`):
  - MariaDB user `shrdc_reporting@%` with table-level `SELECT` on 34 whitelisted tables (work orders, job cards, BOM, item,
    warehouse, bin, stock entry/ledger, batch, serial no, serial and batch bundle, item_tracking, all MES tables, production
    plan). Extra grants on that user are revoked. Password generated into the stack `.env` (`METABASE_REPORTING_DB_USER/PASS`,
    git-ignored); `.env.example` has the keys with a blank password.
  - Metabase data source **SHRDC ERPNext (read-only)** (id 5) connecting as that user; Metabase syncs only those 34 tables.
  - Collection **SHRDC Demo** (id 7) with Production (8), Shopfloor Quality (MES) (9), Inventory & Traceability (10); 29 native
    SQL questions; dashboards **SHRDC · Production Overview** (`/dashboard/8`), **SHRDC · Shopfloor Quality (MES)** (`/dashboard/9`),
    **SHRDC · Inventory & Traceability** (`/dashboard/10`), static embedding enabled on all three.
  - Branding: SQL maps company `Voltra Power Tools Sdn Bhd` → "SHRDC P1 Shah Alam" and strips the ` - VPT` warehouse suffix
    (env overrides `METABASE_PLANT_COMPANY/ABBR/LABEL`). Go-Kart/drill card covers GO-KART, FG-DRL-* and the drill production
    plan's sub-assembly orders. Tracked units show `serial_no` (= barcode); batch list flags `B-YYMM-NNN` vs legacy; genealogy
    card joins `MES Batch Genealogy` → `MES Batch Genealogy Input`.
  - Matching is by name inside the SHRDC Demo collections; questions dropped from `content.py` are archived (trash), never
    deleted; manual edits to managed items are overwritten. Older content (ERPNext Monitoring id 2, embedded by ERPNext's
    /metabase page; data sources 3/4; test dashboards) is untouched.
  - `sandbox/scripts/ensure_metabase.ps1` now runs it as step 5/5 (`-SkipProvision` skips). `docs/METABASE-DASHBOARD-GUIDE.md`
    points to `metabase/README.md`.
- **Verified**:
  - Run 1: 39 created, all 29 questions ran through the read-only user. Run 2: `0 created, 0 updated, 0 archived, 40 unchanged`.
    Drift test (changed a card's display and a dashcard size by API) → next run repaired exactly those 2 → following run 0
    changes. Also 0 changes via `ensure_metabase.ps1`. No duplicate names; managed cards = 29; total cards 46 → 75.
  - `shrdc_reporting`: SELECT on `tabWork Order` works; UPDATE, CREATE, and SELECT on `__Auth`, `tabUser`, `tabEmployee` are
    denied (ERROR 1142).
  - Browser pane (via short-lived signed embed URLs; the pane is signed out of Metabase and I did not type the admin password):
    all three dashboards render, 9/9/11 cards, no errors, no "Voltra"/"VPT" text. Live values: 32 open WOs, 51 open job cards,
    212 units to build, 13 Go-Kart/drill orders (incl. MFG-WO-2026-00235 at SHRDC P1 Shah Alam), 223 tracked units (202 in
    stock), 6 batches; `WHL-00873` listed In Stock at P1 Stores.
  - The live site has 0 MES scans, defects, machine issues and genealogy rows (demo reset), so those cards are empty/0 now. Their
    SQL was run against the five tables loaded from the 27 Nov pre-reset backup in a scratch DB (dropped afterwards): 401 scans,
    15 defects, 16 machine issues, 24 genealogy lines returned correctly.
- **Not verified / still open**:
  - The dashboards in a signed-in Metabase session (only the embed view was checked); sign in at http://localhost:3005 as
    `METABASE_ADMIN_EMAIL` and open SHRDC Demo.
  - The MES quality and genealogy cards with live rows: they fill once the demo scans/finishes orders (phase 6 E2E can check).
  - A fresh-volume run (empty Metabase → first-run setup path in `provision.py`) and a Metabase container restart/recreate were
    not run; phase 6 restart/recreate tests should re-run `python metabase\provision.py` and expect 0 changes.
  - Metabase has no `MB_ENCRYPTION_SECRET_KEY`, so data source passwords (old `metabase_user` and the new reporting user) sit in
    plain text in the `metabase` schema. Do NOT refresh `seed/metabase-db.sql.gz` from the live schema (it would carry the
    reporting password into git); the provisioner recreates the content instead. Setting an encryption key is a later decision.
  - The new dashboards are not registered as ERPNext "Metabase Dashboard" records (only ERPNext Monitoring is); embedding is
    enabled so that is a one-record step if wanted.
  - `ensure_metabase.ps1` step 3/4 still reference the missing `metabase-seed.ps1` and the superseded
    `build_metabase_dashboard.ps1` (only reached when the admin or ERPNext Monitoring is missing); pre-existing, left as is.
  - Files (uncommitted, phase 7 commits): stack repo new `metabase/` (provision.py, content.py, README.md), modified
    `.env.example`, `sandbox/scripts/ensure_metabase.ps1`, `docs/METABASE-DASHBOARD-GUIDE.md`; `.env` gained the two
    reporting keys (git-ignored, never commit). No files changed in this repo except this notes file.

## Phase 6 result — validation script, cross-app E2E, Docker restart/recreate, docs (2026-12-02)

- **Backups first**: `F:\ERPNEXT\erpnextcomp_demo\backups\phase6-20261202`:
  - `20261202_102903-frontend-database.sql.gz`: bench backup, gzip OK. A copy is also in the container's
    `sites/frontend/private/backups/`.
  - The site config.
  - `metabase-schema-before-phase6.sql.gz`.
  - Appsmith Mongo dump `mes/state/appsmith-db-backup-20261202-102923.gz` (git-ignored).
  - No ERPNext data was changed in phase 6.
- **Validation script**: new `scripts/validate_demo.py` (this repo).
  - Why here: it reuses `mes/setup/data_audit.py`, `mes/setup/test_scan_matrix.py` and the MES API key in
    `mes/.secrets/appsmith-mes.env`, and it sits next to `DEMO-RUNBOOK.md`. It reaches the stack repo through `--stack-dir`
    (default `F:\ERPNEXT\erpnextcomp_demo`), for `metabase\provision.py` and the Metabase admin login in that repo's `.env`.
  - Host Python, standard library + `docker` CLI only. Everything is read-only or rolled back. It prints PASS/WARN/FAIL per check
    and exits 1 on any FAIL.
  - Options:
    - `--quick`: skip the scan and metabase sections.
    - `--only/--skip <sections>`.
    - `--wait SECONDS`: wait for health after a restart.
    - `--json FILE`.
    - `--gokart-wo/--drill-wo/--drill-plan`: for new order numbers after a reset.
    - `--expect-scan-tests` (107).
  - Sections:
    - **containers**: the 9 containers are running and healthy, with a restart policy; the bench apps (item_tracking,
      barcode_shrdc, metabase_integration, my_invois, dsh_bridge, shopify) are still installed.
    - **endpoints**: ERPNext ping and all 57 desk assets, scheduler, Metabase, Appsmith, Node-RED, helper :4010 (/health, /floor,
      /floor/snapshot), Lowdefy :3011.
    - **data**: `data_audit.py` is copied into `sites/mes_seed/validate/` and run.
      - 18 checks must be 0.
      - The known SHRDC residuals are capped: serial_ledger_mismatch 1, tracked_ledger_mismatch 4, none of them in VPT.
      - P1-GKA-01 exists, and both showcase orders are open.
    - **scan**: `test_scan_matrix.py` must pass 107/107 with 0 commits. Row counts must be the same before and after: Tracked Item,
      Batch, Stock Entry, Serial No, MES scans, genealogy, Error Log and the MES-NUM- counter.
    - **metabase**: `python metabase\provision.py` exits 0 and prints `0 created, 0 updated, 0 archived`.
    - **branding** (no "Voltra" anywhere a viewer sees it):
      - The site yaml has `brand: SHRDC`.
      - Appsmith (via mongosh): the published and unpublished DSL of all 9 pages, and the published actions.
      - MES API answers (mes_sf_dashboard, mes_sf_jobs, mes_work_orders, mes_work_order_detail), outside the `company` field.
      - Copilot floor HTML, and the snapshot labels outside warehouses/debug (also no "- VPT").
      - Lowdefy yaml, pages and logo.
      - Scheduler title, served JS bundle and /api/schedule.
      - Metabase: every card on dashboards 8/9/10 is run (9/9/11 cards) and shows no "Voltra"/"- VPT"; embedding is enabled.
    - **company**: the default company is SHRDC, Global Defaults is SHRDC or blank, no user default is the plant company, and the
      site scheduler is still disabled.
    - **e2e**: below.
- **Cross-app E2E** (read-only, in the script) for Go-Kart `MFG-WO-2026-00235` and drill `MFG-WO-2026-00203`. ERPNext is the
  reference: the WO, its BOM (must be active) and its job cards (Go-Kart: all at P1-GKA-01). Each app below must match it:
  - MES `mes_work_order_detail`: status, qty, produced, BOM, job cards.
  - MES station list `mes_sf_jobs(work_order)` and the MES Work Orders page row.
  - Scheduler `/api/work-orders` and `/api/job-cards` (station, status).
  - Copilot floor snapshot jobs (job card, qty, done).
  - Metabase "Go-Kart and drill orders" row (plant "SHRDC P1 Shah Alam", status, qty, produced, BOM, job-card count,
    workstations) and "Job card queue".
  - Drill plan `MFG-PP-2026-00009`: its 7 WOs (00224–00230) match across ERPNext, the MES (plan filter), the Scheduler and
    Metabase.
  - Every label on the two printed sheets (`demo-barcodes/work-orders/<WO>_*.csv`) is checked against ERPNext: 6 serials Active,
    15 + 20 units In Stock, 6 batches with 60 each, all in P1 Stores.
  - The write side (issue, 3 job cards, finish, genealogy) is covered by the rolled-back scan matrix.
  - Negative test: pointing `--gokart-wo` at a drill order fails as expected (exit 1).
- **Docker restart/recreate**:
  - Compose config hash vs live containers:
    - scheduler, node-red, webhook-sink: match.
    - db, redis-cache, redis-queue, metabase: differ only by the repo's (committed) healthchecks.
    - bench: differs by its bind mounts. The repo compose would drop item_tracking, barcode_shrdc, metabase_integration and
      my_invois, and dsh_bridge was copied in with docker cp. Bench was only restarted, never recreated.
  - Found: without a db healthcheck, a cold `setup\start.ps1` exits with "database did not become healthy (none)". There was also
    no `seed` container.
  - With the user's OK in chat ("Recreate them"):
    - db, redis-cache, redis-queue and metabase were recreated from the repo compose (`up -d --no-deps --no-build --force-recreate`).
    - `seed` was created and run once; it exits 0 because the site exists.
    - Bench was restarted. All containers now report healthy.
  - Tests, each followed by a full validation run that came out ALL GREEN:
    1. `compose restart` + `docker restart appsmith`: 84 pass.
    2. Recreate scheduler, node-red, webhook-sink: 84 pass.
    3. Recreate db/redis/metabase + seed: 85 pass.
    4. Full `compose stop` + `compose start`: 87 pass.
  - Final run at 10:59: **88 pass, 2 warn, 0 fail** (`demo-readiness/validation-2026-12-02.txt`). The two warnings are the Late
    orders below.
- **Browser pane**:
  - Metabase dashboard 8, via a short-lived signed embed URL: 00235 at "SHRDC P1 Shah Alam", 32 open WOs, 51 open job cards.
  - Scheduler :3001: the P1-GKA-01 row shows 00235's PO-JOB00420–422; no "Voltra".
  - Copilot :4010/floor: "SHRDC Warehouse Floor", 13 workbenches, 51 queued job cards (the same as Metabase).
- **Docs**:
  - `DEMO-RUNBOOK.md`:
    - New §0 quick reference: start, validate, present, reset.
    - Links for the scheduler, copilot :3011/floor, :4010/floor and Metabase dashboards 8/9/10. This replaces the old note that
      the Lowdefy app is not part of the demo: the copilot runs on :3011, started with `.\start.ps1 -Port 3011 -NoOpen`.
    - §3 step 1 is now the validator.
    - New §4 E2 "One order, every screen".
    - §5: fixes for each validator failure.
    - §6: the "Late" orders, how to finish a reset (floor_logistics, sheets, test_scan_matrix constants, validator flags), and
      how to restore the phase 6 backup.
    - New §7: start/stop/restart/recreate commands, and "never recreate bench".
  - Stack repo `metabase/README.md`: a short "Validation and restarts" section.
- **Files** (uncommitted; phase 7 commits them):
  - This repo: new `scripts/validate_demo.py` and `demo-readiness/validation-2026-12-02.txt`; modified `DEMO-RUNBOOK.md` and this
    notes file.
  - Stack repo: `metabase/README.md` (already new from phase 5).
  - The bench gained `sites/mes_seed/validate/`: copies of data_audit.py and test_scan_matrix.py, plus their JSON output. Not in git.
- **Not verified / still open**:
  - **Both showcase orders show "Late"** (planned 30 Nov / 1 Dec, today 2 Dec); the validator warns about it. Fixing it means a
    clean build with `DEMO_START` = the demo morning, which gives new order numbers and new sheets. That is the user's decision,
    close to the demo date; not done.
  - The Appsmith app was not checked in a real browser (the pane is signed out); only through the Mongo DSL and the MES API.
    Metabase was only checked through the embed view and the API.
  - No machine reboot or Docker Desktop restart in phase 6. Today's earlier reboot brought every container back through
    `unless-stopped`; the copilot (:4010/:3011) does not start by itself after a reboot.
  - The bench container still cannot be recreated from the repo compose: bind mounts are missing and dsh_bridge was docker-cp'd.
    Making the repo compose match the live bench (or adding an override file) is for the user and colleagues to decide; the risk
    is documented in runbook §7.
  - `setup\start.ps1`'s cold path now gets past the db-health and seed steps, but it then runs `setup.ps1`, which may rotate
    tokens. The runbook recommends `compose start` or `-NoWiring`. Not run end to end.
  - After a demo reset, the order numbers in `test_scan_matrix.py` (GOKART_WO/DRILL_WO/PLAIN_WO) must be updated by hand.
  - No real scans or stock writes were made on the demo orders in phase 6 (none were needed).

## Phase 7 result — commit, push, final report (2026-12-02)

- **User decision in chat (2026-12-02)**: push each repo's own `demo` branch, and include the older uncommitted stack work as
  its own commits.
- **Commits**:
  - erpnext-copilot, branch `demo` (the oldest 3, c457122/ce61515/bd180e1, were already local and unpushed before phase 7):
    - `8a21086` Add the demo validator, scan test matrix and readiness docs
    - `90bd5e3` Regenerate demo label sheets with the compact serial numbers
    - `93219ce` Brand the copilot as SHRDC and keep the 3D floor on live ERPNext data
    - `b6e1ea8` Add data audit, rule-based cleanup and the Go-Kart cell to the demo setup
    - `7196226` Build MES steps from ERPNext and require serial scans before issue
    - `c457122` Show SHRDC in the MES and accept SHRDC employees at the stations
    - `ce61515` Derive 3D floor warehouses from open work orders
    - `bd180e1` Keep SHRDC as the company for the DSH assistant demo
  - Stack repo, new local branch `demo` made from `main` (the working tree was kept, local `main` is unchanged):
    - `65e9675` Never fall back to the original author's Shopify store
    - `fd76c6d` Setup: seed an empty site, install missing apps and pass both env files
    - `b3eb958` item_tracking: compact unit serials and B-YYMM-NNN batch numbers
    - `6c1b435` Scheduler: stop auto-replenishing stock, take company from the BOM, brand as SHRDC
    - `52a5ec7` Provision the SHRDC Metabase dashboards idempotently
- **Secret check**:
  - Every literal value in the stack `.env` and `mes/.secrets/appsmith-mes.env` was grepped across the changed files: no reporting
    password, Shopify or API tokens. The only matches are published demo defaults and user names that were already committed.
  - No `.env`, `.secrets`, Appsmith dump or `backups/` path is in any new commit.
- **Final validation** after the commits: `python scripts\validate_demo.py` → **ALL GREEN: 88 pass, 2 warn, 0 fail**, exit 0
  (`demo-readiness/validation-2026-12-02-phase7.txt`). The 2 WARNs are the known "Late" showcase orders.
- **Final report**: `demo-readiness/FINAL-REPORT.md`. Verdict **READY WITH CAVEATS**: decide on the Late orders, open Appsmith
  and Metabase once in a signed-in browser, and never recreate bench. Publishing it as a page was blocked by the
  permission classifier, so it exists as a file only.
- **Push** (user said yes in chat; normal push, nothing forced):
  - erpnext-copilot `demo` → `muhddan0-wq/Lowdefy-ERPNext-Integrations-Test` `demo` (6838ed4..6dfb294, plus this notes commit).
  - Stack repo `demo` → new branch `msf4-0/erpnext-v16-integrations-demo` `demo` (52a5ec7..65e9675 on main f2d3fa5), tracking set.
    PR link: https://github.com/msf4-0/erpnext-v16-integrations-demo/pull/new/demo (no PR opened).
- **Run complete.** Next decisions for the user: a clean build with `DEMO_START` on the demo morning (fixes "Late"), and whether
  to open a PR from `demo` into `main` in either repo.
