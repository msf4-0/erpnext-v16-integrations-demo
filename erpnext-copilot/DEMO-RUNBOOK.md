# Demo runbook: ERPNext + MES in a box (27 Nov 2026)

Clean build prepared on the morning of 27 Nov 2026. The MES screens show **SHRDC**, plant **P1 Shah Alam**. ERPNext's default company is **SHRDC**; leave it that way.

Behind the scenes the MES orders, stock and BOMs are still filed under the ERPNext company *Voltra Power Tools Sdn Bhd* (the plant company in `mes/sites/p1-shah-alam.yaml`). Only the ERPNext desk shows that name, on work orders and stock entries. The MES, the Production Scheduler, the SHRDC Copilot floor and the Metabase dashboards show SHRDC / "SHRDC P1 Shah Alam". The station operators (HR-EMP-00009, 00010 and 00013) are SHRDC employees, and the stations accept both SHRDC and Voltra badges.

## 0. Quick reference

All commands are PowerShell. The stack repo is `F:\ERPNEXT\erpnextcomp_demo`; this repo is `erpnext-copilot`.

| Step | Command (details in section 7) |
|---|---|
| Start the containers (only if they are not already up after a reboot) | in `F:\ERPNEXT\erpnextcomp_demo`: `docker compose --env-file .env --env-file versions.env start`, then `docker start appsmith` |
| Start the SHRDC Copilot (3D floor) | in `erpnext-copilot`: `.\start.ps1 -Port 3011 -NoOpen` (leave the window open) |
| Validate everything | in `erpnext-copilot`: `python scripts\validate_demo.py --wait 600` (about 2 to 5 minutes; `--quick` skips the scan test and Metabase run) |
| Present | section 4 |
| Reset after a run-through | section 6 |

`validate_demo.py` must end with **ALL GREEN** (warnings are allowed). It checks:

- **Containers and apps:** the 9 containers are running and healthy, the bench apps are installed, and ERPNext, its desk assets, the scheduler, Metabase, Appsmith, Node-RED, the copilot helper (:4010, /floor) and Lowdefy (:3011) answer.
- **ERPNext data:** data health via `mes/setup/data_audit.py`: no orphans, drafts, Bin vs ledger drift, Error Log rows, Shopify leftovers or Go-Kart/power-tool mixing. Only the known SHRDC residuals are allowed.
- **Scan regression:** `mes/setup/test_scan_matrix.py`, 107/107, rolled back. The script checks that nothing is left behind.
- **Metabase:** `metabase\provision.py` makes 0 changes.
- **SHRDC branding:** no "Voltra" in the MES pages, MES API answers, copilot floor, scheduler or the Metabase dashboards.
- **Defaults:** the ERPNext default company is SHRDC, and the site scheduler is still disabled.
- **The two showcase orders:** they must look the same in ERPNext, the MES, the scheduler, the copilot floor and Metabase. Every label on their printed barcode sheets must still be in stock.

Everything it does is read-only or rolled back.

## 1. What the clean build contains

- **Kept unchanged:** roles, users, permissions, MES server scripts, the Appsmith app, Voltra masters (66 items, BOMs, 12 workstations, 13 employees, assembly workflows, recipes), and all SHRDC items and data.
- **Removed:** junk items (TEST-\*, DEMO-SKU-\*, TRACK-DEMO-001, EXAMPLE-T-SHIRT-SMALL), their 2 draft sales orders and 2 customers, and **every Voltra transaction**: 131 old work orders, 264 job cards, 104 stock entries, 401 scans, 15 defects, 16 machine issues, 47 batches and 633 old tracked units.
- **Fresh stock** in P1 Stores, received 27 Nov:
  - MAT-STE-2026-00114: raw materials and quantity-counted sub-assemblies.
  - MAT-STE-2026-00115: per-unit sub-assemblies. Each unit's serial number is also its barcode: item prefix + 5 digits, e.g. MOT-00834, HSG-00794 (renumbered 2 Dec from the old 8-digit codes, which still scan).
  - MAT-STE-2026-00116: one 60-unit batch per drill batch item (00000839–00000844). Batches made from now on are named B-YYMM-NNN (e.g. B-2612-001).
- **18 new work orders**, MFG-WO-2026-00203 to 00220, all Not Started, all planned from **Mon 30 Nov 08:00**, so none shows Late today:
  - 4 finished goods × 5 each: FG-DRL-800-B, FG-DRL-800, FG-RH-800, FG-CS-1400.
  - 14 sub-assemblies × 10 each, covering every station (moulding, winding, oven, sub-assembly, motor, test, packing).
- **Go-Kart showcase line:** the existing GO-KART product (shared with SHRDC, linked to Shopify) now has a Voltra BOM, `BOM-GO-KART-003`: Frame, Steering Wheel, 4 Wheels and Seat, routed through its own cell **P1-GKA-01** (Kart Chassis Assembly → Kart Wheel & Steering Fit → Kart Final Inspection), never through the power-tool stations. P1 Stores holds parts for 8 karts. **MFG-WO-2026-00235, GO-KART × 3** is the headline order. SHRDC's go-kart BOM, stock and serials are untouched.
- **Barcodes:** [demo-barcodes/](demo-barcodes/README.md). Showcase order **MFG-WO-2026-00235** (go-kart); drill test order **MFG-WO-2026-00203**.
- **Backup of the state before the reset:** `mes/state/pre-demo-backup-20261127/` (database plus files). Restoring it is in section 6.

## 2. Links

| What | Link | Sign in as |
|---|---|---|
| MES app (Appsmith): Work Orders | http://localhost:8081/app/mes-test/work-orders-6b052d6fbf901dfb3528488b | your Appsmith account (already signed in in Chrome) |
| MES: Shopfloor station | http://localhost:8081/app/mes-test/shopfloor-6b065bcabf901dfb352848ca | same |
| MES: Plant Dashboard | http://localhost:8081/app/mes-test/plant-dashboard-6b065bcdbf901dfb352848cd | same |
| MES: Schedule Board | http://localhost:8081/app/mes-test/schedule-board-6b052d6fbf901dfb3528488e | same |
| ERPNext desk | http://localhost:8000/app | Administrator or your own user |
| ERPNext: the go-kart work order | http://localhost:8000/app/work-order/MFG-WO-2026-00235 | |
| ERPNext: go-kart BOM (Voltra) | http://localhost:8000/app/bom/BOM-GO-KART-003 | |
| ERPNext: serial numbers | http://localhost:8000/app/serial-no | |
| ERPNext: the drill work order | http://localhost:8000/app/work-order/MFG-WO-2026-00203 | |
| ERPNext: drill BOM | http://localhost:8000/app/bom/BOM-FG-DRL-800-B-002 | |
| ERPNext: tracked units | http://localhost:8000/app/tracked-item | |
| ERPNext: batches | http://localhost:8000/app/batch | |
| ERPNext: MES scans (audit trail) | http://localhost:8000/app/mes-material-scan | |
| ERPNext: Stock Balance report | http://localhost:8000/app/query-report/Stock%20Balance | |
| SHRDC Production Scheduler | http://localhost:3001 | none |
| SHRDC Copilot (Lowdefy): 3D warehouse floor | http://localhost:3011/floor | none |
| 3D floor on its own (copilot helper) | http://localhost:4010/floor | none |
| Metabase: SHRDC · Production Overview | http://localhost:3005/dashboard/8 | `METABASE_ADMIN_EMAIL` from the stack `.env` |
| Metabase: SHRDC · Shopfloor Quality (MES) | http://localhost:3005/dashboard/9 | same |
| Metabase: SHRDC · Inventory & Traceability | http://localhost:3005/dashboard/10 | same |
| Node-RED (optional, machine data later) | http://localhost:1880 | |

The SHRDC Copilot runs on port **3011** (Lowdefy dev server) with its helper on **4010**; both run on the host, not in Docker, so start them with `.\start.ps1 -Port 3011 -NoOpen` after a reboot. `start.ps1` without `-Port` uses 3010, which is not the demo port.

## 3. Before the visitors arrive (5 minutes)

1. Validate the whole stack from the `erpnext-copilot` folder:

   ```powershell
   python scripts\validate_demo.py --wait 600
   ```

   It must end with **ALL GREEN**. Any FAIL line names the check and the reason; section 5 has the fixes. Expected warnings: "order is not late on the demo day", when the orders' planned start has already passed (section 6).
2. Print `demo-barcodes/work-orders/MFG-WO-2026-00235_GO-KART.html` (showcase), `demo-barcodes/work-orders/MFG-WO-2026-00203_FG-DRL-800-B.html` (batch demo) and `demo-barcodes/badges.html`. Alternatively, open them on a phone or second screen and scan from there.
3. Plug in the USB scanner. Click into the search box on the Shopfloor page, scan `WHL-00873` from the go-kart sheet, and check the code appears as text. Clear it afterwards.
4. Open the Work Orders and Shopfloor tabs in Chrome, plus the Production Scheduler, the copilot floor (http://localhost:3011/floor) and Metabase dashboard 8 (signed in) for section 4 E2. Zoom to 100%.

## 4. Demo script (about 20 minutes)

### A. The plan (3 min): Work Orders page

- "ERPNext is the system of record. MES is the screen the planner and the shopfloor use on top of it."
- Show the 18 open orders, the status tiles, and the progress and planned-end columns.
- Filter by item, for example FG-DRL-800-B. Point out that every row is a real ERPNext Work Order.

### B. Finite scheduling (3 min): Schedule Board and Capacity

- **Schedule Board:** the job cards are laid out on the real P1 workstations, against the shift calendar (08:00–12:00 and 13:00–17:00, weekends off).
- **Capacity:** the load per station. Final Assembly carries the four finished-good orders.
- Optional: drag or reschedule one job. The server checks for conflicts before it accepts the move.

### C. The shopfloor station (10 min): Go-Kart order MFG-WO-2026-00235 (showcase)

1. **Work Orders**, click **MFG-WO-2026-00235 GO-KART**. The app jumps to the Shopfloor at **P1-GKA-01**, the Go-Kart assembly cell.
2. **Badge sign-in:** scan `HR-EMP-00010` (Priya Devi, SHRDC employee).
3. **Issue materials:** scan the go-kart sheet. Each barcode is just the part's serial number; ERPNext looks up the item, serial and warehouse.
   - 3 frames (FRM-001-0075 to 0077) and 3 seats (SEAT-001-0007 to 0009). These are ERPNext serial numbers and must be scanned before **Issue** (the button stays off until they are).
   - 3 steering wheels (STR-00850 to STR-00852) and 12 wheels (WHL-00873 to WHL-00884). Scan them now or on the Build page.
   - Show a guard rail: scan a wheel twice ("Duplicate scan"), or a drill motor `MOT-00834` ("not required for this order").
   - Press **Issue**. "ERPNext moved exactly the frames and seats we scanned. Open Serial No FRM-001-0075 and you see it went to this order."
4. **Build:** start Kart Chassis Assembly, record 3 good, complete. Then Kart Wheel & Steering Fit and Kart Final Inspection at the same cell, the same way.
5. **Finish** the order. ERPNext consumes exactly the scanned frames and seats and creates 3 go-karts with serials GO-KART-0001 to 0003 in P1 Finished Goods; the scanned wheels and steering wheels show Consumed in Tracked Item.

### C2. Batch traceability (optional, 5 min): drill order MFG-WO-2026-00203

1. **Work Orders**, click **MFG-WO-2026-00203**. The app jumps to the Shopfloor at the order's first station, P1-FAL-01 Final Assembly Line.
2. **Badge sign-in:** scan `HR-EMP-00009` (Hafiz Rahman). "Every scan, issue and time log is now recorded against this person."
3. **Issue materials:** the screen lists the 10 materials and what each needs:
   - Scan the 6 batch labels, 00000839 to 00000844. Each shows "Verified from batch …, 5". Point out that the batch holds 60, but only the 5 this order needs are counted.
   - Scan the 20 unit labels (MOT-00834…, HSG-00794…, HARN-00774…, GBX-00744…, 5 each). Each turns green as it is verified.
   - **Show the guard rails:**
     - Scan one unit again: "Duplicate scan".
     - Scan `99999999`: "Unknown barcode".
     - Scan a wrong part: "not required for this order".
   - Press **Issue**. ERPNext creates the stock entry, moving exactly the scanned batches and units from P1 Stores to WIP. Issue stays refused until everything has been scanned.
4. **Build:** start the job, record good quantity (build by scanned sets), then complete. The time log lands on the ERPNext job card.
5. **Defect ticket (optional):** raise one defect on a unit by scanning its barcode, pick a category, add a photo or note, and show it in ERPNext (MES Defect Report).
6. **Andon (optional):** raise a machine issue on P1-FAL-01. The station shows as down on the Plant Dashboard.

### D. Plant Dashboard (2 min)

- Today's completed quantity, target, defects, availability per station, and machines down.
- Today's work updates it live. The figures start at zero because this is a clean build.

### E. Proof in ERPNext (2 min)

- Open http://localhost:8000/app/work-order/MFG-WO-2026-00235: status, transferred quantity, linked stock entries and job cards.
- Open **Serial No** FRM-001-0075: Consumed, with the go-kart order's stock entries in its history.
- Open **MES Material Scan**: every scan, valid and invalid, with who, when and why. This is the audit trail.
- Open **Tracked Item** and search `WHL-00873` (a wheel): serial number = barcode, item, current warehouse and history.
- After **Finish** on the drill batch order, the output batch is named B-YYMM-NNN and MES Batch Genealogy lists the 6 input batches.

### E2. One order, every screen (2 min)

"There is no copy of the data anywhere: every screen reads ERPNext live." Show **MFG-WO-2026-00235** in each:

- **Production Scheduler** (http://localhost:3001): the P1-GKA-01 row holds its three job cards PO-JOB00420 to 00422.
- **SHRDC Copilot floor** (http://localhost:3011/floor): workbench P1-GKA-01 (Kart Chassis Assembly) with the same job cards, and the Go-Kart parts in the Stores silos.
- **Metabase · SHRDC · Production Overview** (http://localhost:3005/dashboard/8): the "Go-Kart and drill orders" table lists the order at SHRDC P1 Shah Alam, its status and P1-GKA-01. The "Open job cards" tile equals the floor's "Queued job cards".

After you finish the order in section C, refresh each screen: the status and produced quantity change everywhere.

### F. DSH AI Assistant on the ERPNext desk (3 min, optional)

Your colleague's `dsh_bridge` app (msf4-0/erpnext-v16-integrations-demo PR #15) is installed on the sandbox.

1. Leave the company as **SHRDC** (the ERPNext default). Do not switch it to Voltra. The assistant works on the active company, so stock answers and draft orders are for SHRDC.
2. Open http://localhost:8000/app/dsh-assistant.
3. Prompts that work today:
   - `show inventory` (or `stock levels`): a live stock table card for the active company.
   - `create order 2 x FG-DRL-800 for <customer name>`: a **confirmation card** first. Nothing is written until you press Confirm. It then creates a **draft** Sales Order, links to it, and records the action in **DSH Action Log**.
   - Anything else gets an echo with hints. That is expected.
4. The yellow **fallback** tag means the built-in rule-based router answered. The LLM "sidecar" (`dsh_deepseek-harness`, which needs a model API key) is not set up on this machine.

Shopify safety: an assistant-created draft order has no Shopify ID, so the Shopify app's order hook does nothing and the live store is not touched.

## 5. If something goes wrong

| Symptom | Fix |
|---|---|
| A station screen shows an error or a 401 | ERPNext is down. Run `docker restart comp_demo-bench-1`, wait 30 s, then reload. |
| Issue says "scans needed" | Some materials are not scanned yet. The list shows which. |
| A scan says "Wrong version" | A non -B copy of a batch item was scanned. Use the -B batch labels from the sheet. |
| A station says it overlaps another job | Stop the other running job at that station first. |
| You want to run the same order again | Use MFG-WO-2026-00204, which has its own sheet. To start over completely, see the next section. |
| `validate_demo.py`: a container is not running or not healthy | Start it with `docker start <name>`, then run the validator with `--wait 600`. Never use `docker compose up` for this (section 7). |
| `validate_demo.py`: Lowdefy :3011 or the copilot helper :4010 fails | They run on the host and do not restart with Docker. In `erpnext-copilot`, run `.\start.ps1 -Port 3011 -NoOpen`. |
| `validate_demo.py`: "provision.py made no changes" fails | Someone edited a SHRDC Demo question or dashboard in Metabase. That run has already put it back; run the validator again and it should pass. |
| `validate_demo.py`: data or scan checks fail after a real run-through | Expected: a finished demo order is no longer open and its labels are consumed. Reset (section 6), or validate the next order with `--gokart-wo` / `--drill-wo`. |
| `validate_demo.py`: "site scheduler stays disabled" fails | Run `docker exec -w /home/frappe/frappe-bench comp_demo-bench-1 bench --site frontend disable-scheduler`. With the scheduler on, the Shopify jobs re-import the archived customers and items. |
| ERPNext desk reloads in a loop, or apps such as item_tracking are missing | The bench container was recreated from the repo compose, which lacks the live app mounts (section 7). Restore the previous container or ask before changing anything. |

## 6. Reset or restore

**"Late" orders.** The demo orders were planned from Mon 30 Nov (go-kart from 1 Dec). Once that date has passed, the MES Work Orders page shows them as **Late**, and `validate_demo.py` warns about it. Nothing is broken. To present them on time, re-run the clean build below with `DEMO_START` set to the demo morning. Afterwards, regenerate the sheets, update the order numbers in this runbook, and validate with the new numbers.

Re-run the clean build. This wipes Voltra transactions again and makes new orders with new numbers, so regenerate the barcode sheets afterwards:

```powershell
docker cp mes\setup\demo_reset.py comp_demo-bench-1:/home/frappe/frappe-bench/sites/mes_seed/demo_reset.py
```

```powershell
docker exec -e FRAPPE_SITE=frontend -e DEMO_START="2026-11-30 08:00:00" -w /home/frappe/frappe-bench/sites comp_demo-bench-1 ../env/bin/python -W ignore mes_seed/demo_reset.py mes_seed/products.yaml mes_seed/site.yaml
```

To get back to the exact state before today's reset, restore the backup taken at 09:10 on 27 Nov:

```powershell
docker exec -w /home/frappe/frappe-bench comp_demo-bench-1 bench --site frontend restore sites/frontend/private/backups/20261127_091010-frontend-database.sql.gz --with-public-files sites/frontend/private/backups/20261127_091010-frontend-files.tar --with-private-files sites/frontend/private/backups/20261127_091010-frontend-private-files.tar
```

A copy of those backup files is also in `mes/state/pre-demo-backup-20261127/`.

After a full reset, re-create the go-kart line (BOM is reused, stock for 8 karts, one order of 3), then regenerate the barcode sheets:

```powershell
docker cp mes\setup\gokart_setup.py comp_demo-bench-1:/home/frappe/frappe-bench/sites/mes_seed/gokart_setup.py
```

```powershell
docker exec -e FRAPPE_SITE=frontend -e DEMO_START="2026-11-30 08:00:00" -w /home/frappe/frappe-bench/sites comp_demo-bench-1 ../env/bin/python -W ignore mes_seed/gokart_setup.py mes_seed/site.yaml --stock-sets 8 --orders 3
```

`demo_reset.py --orders-only` also drops the open go-kart order, so run the second command (without `--stock-sets`) after it.

Then finish the reset:

1. Re-post the dock traffic for the 3D floor (the reset wipes Voltra receipts and deliveries):

   ```powershell
   docker cp mes\setup\floor_logistics.py comp_demo-bench-1:/home/frappe/frappe-bench/sites/mes_seed/floor_logistics.py
   ```

   ```powershell
   docker exec -e FRAPPE_SITE=frontend -w /home/frappe/frappe-bench/sites comp_demo-bench-1 ../env/bin/python -W ignore mes_seed/floor_logistics.py mes_seed/products.yaml mes_seed/site.yaml
   ```

2. Regenerate the barcode sheets for the new order numbers (see [demo-barcodes/README.md](demo-barcodes/README.md)), for example:

   ```powershell
   python mes/setup/export_shopfloor_labels.py demo-barcodes <new go-kart WO> <new drill WO>
   ```

3. Update the order numbers in this runbook and in `mes/setup/test_scan_matrix.py` (`GOKART_WO`, `DRILL_WO`, `PLAIN_WO`).
4. Validate with the new numbers:

   ```powershell
   python scripts\validate_demo.py --gokart-wo <new go-kart WO> --drill-wo <new drill WO>
   ```

**Restore the validated state of 2 Dec 2026** (phase 6, all checks green, before any demo run-through):

```powershell
docker exec -w /home/frappe/frappe-bench comp_demo-bench-1 bench --site frontend restore sites/frontend/private/backups/20261202_102903-frontend-database.sql.gz
```

Copies are in `F:\ERPNEXT\erpnextcomp_demo\backups\phase6-20261202\`, together with a dump of the Metabase app schema. After any restore:

1. Run `docker restart comp_demo-bench-1`.
2. Run `python metabase\provision.py` in the stack repo.
3. Run `python scripts\validate_demo.py --wait 600`.

## 7. Starting, stopping and restarting the stack

What runs where:

- **Docker, compose project `comp_demo`** (`F:\ERPNEXT\erpnextcomp_demo\docker-compose.yml`): db, redis-cache, redis-queue, bench (ERPNext :8000), scheduler (:3001), metabase (:3005), node-red (:1880), webhook-sink (:8088), and the one-shot `seed`. `seed` exits 0 when the site already exists.
- **Docker, standalone:** `appsmith` (:8081), not in any compose file. Its app lives in the `appsmith-stacks` volume.
- **Host processes:** the copilot helper (:4010) and Lowdefy (:3011), started by `.\start.ps1 -Port 3011 -NoOpen`.

Every container has `restart: unless-stopped`, so after a reboot the containers come back by themselves once Docker Desktop is running; only the copilot needs starting. Then validate.

| Task | Command |
|---|---|
| Start a stopped stack | `docker compose --env-file .env --env-file versions.env start`, then `docker start appsmith` |
| Stop the stack (keeps all data) | `docker compose --env-file .env --env-file versions.env stop`, then `docker stop appsmith` |
| Restart everything | `docker compose --env-file .env --env-file versions.env restart`, then `docker restart appsmith` |
| Restart ERPNext only | `docker restart comp_demo-bench-1` |
| Recreate a stateless service | `docker compose --env-file .env --env-file versions.env up -d --no-deps --no-build --force-recreate scheduler` (also fine for node-red, webhook-sink, metabase, db, redis-cache, redis-queue) |

Run the compose commands in `F:\ERPNEXT\erpnextcomp_demo`, always with both env files.

**Never recreate the bench container from the repo compose** (that rules out a plain `docker compose up -d`, `up` without `--no-deps`, `down`, and `setup\start.ps1 -Recreate`). The live bench has bind mounts the repo compose does not have: item_tracking, barcode_shrdc, metabase_integration and my_invois. `dsh_bridge` was also copied into the container by `docker cp`. A recreate would drop all of them, and the site would break. Restarting bench is safe. `docker compose ps` / `config --hash` show which containers still match the repo; only bench differs (checked 2 Dec 2026).

`setup\start.ps1` also works on this machine for a cold start (db now has its healthcheck and `seed` has run once), but it then runs `setup.ps1`, which may rotate API tokens. Use the `start` command above, or add `-NoWiring`. `docker compose down` keeps the named volumes (`db_data`, `bench_sites`) but removes the bench container, so don't use it either.

Restart and recreate were tested on 2 Dec 2026, each followed by a full `validate_demo.py` run that came out ALL GREEN:

- `compose restart` of the whole stack plus `docker restart appsmith`;
- recreating scheduler, node-red, webhook-sink, db, redis-cache, redis-queue and metabase;
- a full `compose stop` / `compose start`.
