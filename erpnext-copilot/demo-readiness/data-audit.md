# ERPNext data audit (phase 2, 2026-12-01)

Site `frontend` on `comp_demo-bench-1`. Companies: **SHRDC** (default, keep as default) and **Voltra Power Tools Sdn Bhd**
(VPT, the MES plant P1 that the MES shows under the SHRDC brand).

Backup taken before any change: `F:\ERPNEXT\erpnextcomp_demo\backups\phase2-20261201\20261201_135739-frontend-database.sql.gz`
(8,063,282 bytes, `gzip -t` OK, 767 `CREATE TABLE`) plus the site config JSON. `backups/` is git-ignored.

Re-run the audit at any time:

```powershell
docker cp mes\setup\data_audit.py comp_demo-bench-1:/home/frappe/frappe-bench/sites/mes_seed/data_audit.py
docker exec -e FRAPPE_SITE=frontend -w /home/frappe/frappe-bench/sites comp_demo-bench-1 ../env/bin/python -W ignore mes_seed/data_audit.py mes_seed/data_audit.json
```

## 1. Counts

| Doctype | Total | SHRDC | Voltra |
|---|---:|---:|---:|
| Customer | 321 | | |
| Supplier | 8 | | |
| Item | 136 | | |
| Item Group | 5 | | |
| BOM | 32 | 8 | 24 |
| Workstation | 16 (12 `P1-*`, 4 `WS-*`) | | |
| Operation | 17 | | |
| Work Order | 45 | 19 | 26 |
| Job Card | 78 | 27 | 51 |
| Material Request | 19 | 19 | 0 |
| Stock Entry | 18 | 12 | 6 |
| Purchase Order | 5 | 5 | 0 |
| Purchase Receipt | 12 | 5 | 7 |
| Sales Order | 6 | 6 | 0 |
| Delivery Note | 6 | 1 | 5 |
| Sales Invoice | 1 | 1 | 0 |
| Production Plan | 1 | 0 | 1 |
| Serial No | 146 | 130 | 16 |
| Batch | 6 | | |
| Item Barcode (child rows) | **0** | | |
| Tracked Item (item_tracking units) | 253 | | |
| Barcode Printing | 10 | 7 | 3 |
| Error Log | 1,570 | | |
| MES Assembly Workflow / Version | 5 / 10 | | |
| MES Recipe | 8 | | |
| MES Material Scan / Defect / Machine Issue / Workflow Binding / Batch Genealogy | 0 / 0 / 0 / 0 / 0 | | |
| Virtual Work Order | 1 | | |

## 2. Classification

### Required (keep, consistent)
- **Power-tool dataset (Voltra/P1, shown as SHRDC in the MES)**: items `FG-DRL-800`, `FG-DRL-800-B`, `FG-RH-800`, `FG-CS-1400`,
  17 `SA-*`, 59 raw materials; 24 Voltra BOMs (defaults: `BOM-FG-DRL-800-004`, `BOM-FG-DRL-800-B-002`, `BOM-FG-RH-800-001`,
  `BOM-FG-CS-1400-001`, one per SA); 12 `P1-*` workstations; 13 power-tool operations; WOs `MFG-WO-2026-00203`..`00220`
  (one per default BOM, from `demo_reset.py`) and the linked drill plan `MFG-PP-2026-00009` → `00224`..`00230`;
  51 open job cards; opening stock `MAT-STE-2026-00114`..`00116`, FG stock `00123`; floor traffic PRs `MAT-PRE-2026-00003`..`09`,
  DNs `MAT-DN-2026-00002`..`06`; 6 batches `00000839`..`00000844`; 110 unit-tracked sub-assemblies (8-digit barcodes
  `00000729`..`00000838`). Stock, bins and ledger agree for Voltra (0 bin/ledger mismatches).
- Suppliers: 7 `Demo Supplier - *` (Voltra) + `Demo Supplier SHRDC`. Customers: `Demo Buyer SHRDC`, 3 `Demo Customer - *`.
- Employees: 13 (`HR-EMP-00009`, `00010`, `00013` are SHRDC).
- SHRDC masters: `FG-BENCH-01`, `FG-CABINET-01`, 3 `SUB-*` items and their 6 BOMs, workstations `WS-ASSEMBLY/CNC/CUTTING/PACKING`.
- MES: workflows `MES-WF-00003`..`00007`, 8 recipes, 3 Voltra Barcode Printing drafts from the 27 Nov label run.

### Shopify imports (one sync on 2026-11-11 11:24–11:25)
- **317 customers** with `shopify_customer_id`, all enabled, **none referenced by any SO/DN/SI/Quotation**.
  - 252 are placeholders named `Shopify Customer` / `Shopify Customer - 1`..`- 251` (guest checkouts, made by an older
    version of the sync code; the current code names guests `Shopify Guest NNNN`).
  - 65 are real store customers (real names, emails, phones: personal data, not listed here), with duplicates
    (3× "SHRDC Selangor", 2× "Diniy Dzakirin", 2× "Anonymous Customer") and test rows ("test 123", "Default shopify customer").
  - 48 Contacts hang off them.
- **49 store-only items** in group `Products` with no BOM, ledger or order use: 47 numeric-coded items (NFC Bot / SHRDC /
  SINERGI keychains, furniture, and hex-named junk such as `12345` "20ed473a7e", `3255464` "its workingg") plus
  `SKU-1234` and `order 001`.
- **0 Shopify Sales Orders.** The order sync ran 1,500 times on 11 Nov and every import failed
  (`WarehouseRequired: Source warehouse required for stock item 1115653472`); each failed insert still used a Sales Order
  number, which is why real SOs start at `SAL-ORD-2026-01509`. 1,503 Error Log rows come from this.
- **Every item has a `shopify_product_id`**, including all Voltra raw materials and sub-assemblies: the Item `after_insert`
  hook created a product in the live store for each one. 35 items share a product id (e.g. `FG-DRL-800` and
  `FG-DRL-800-B`, each `RM-*` and its `-B` twin): mislinked, and saving one would overwrite the other's store product.

#### Why the Shopify customers/orders can't be deleted in the UI, and whether sync recreates them
- The shopify app's `Customer.on_trash` hook (`shopify/delete_customer.py`) sends `DELETE /customers/{id}.json` to the live
  store and calls `raise_for_status()`. Shopify refuses to delete a customer who has orders (HTTP 422) and returns 404 for
  ones already gone; either error is raised inside `on_trash`, so ERPNext rolls the delete back. The same applies to
  `Sales Order.on_trash` (`delete_order.py`) and `Item.on_trash` (`delete_product.py`). When the delete does succeed, it
  deletes the record **in the live store**, which is the bigger risk.
- **Yes, sync recreates them.** `hooks.py` schedules `retrieve_customer.on_submit`, `retrieve_order.scheduled_retrieve_shopify_orders`
  and `retrieve_product.on_submit` on the `all` event (every ~4 min). Each pulls everything from the store and inserts any
  record whose `shopify_customer_id` / `shopify_order_id` / item code is missing. A deleted customer or item comes back on
  the next tick. Today the **scheduler is disabled** for site `frontend`, so nothing is recreated right now, but it will
  be the moment the scheduler is enabled.
- Therefore: **archive (disable) instead of delete**, with a raw `UPDATE` so no hook fires. The sync matches existing rows
  by id and only refreshes name/email/phone, so `disabled = 1` survives a re-sync. The integration itself stays enabled.

### Old-demo leftovers (SHRDC planner/PLN demo of 11 Nov; items deleted 17 Nov)
- **12 cancelled Work Orders** for deleted PLN items: `MFG-WO-2026-00001`..`00012`.
- **24 open Job Cards** on those cancelled WOs: `PO-JOB00001`..`PO-JOB00024`. They still sit in the `WS-CUTTING`,
  `WS-CNC`, `WS-ASSEMBLY` and `WS-PACKING` queues.
- **1 Virtual Work Order** `VWO-0001` (PLN-BRACKET).
- **13 Stock Ledger rows for 5 deleted items** (`PLN-BRACKET`, `GKRT-001`, `SET-001`, `HST-001`, `GKRT-TEST-01`) in
  `MAT-STE-2026-00001`, `00002`, `00003` (PLN only), `00004`, `00005` (mixed with real Go-Kart parts), `00007`
  (`GKRT-TEST-01` rows with no matching line) and `MAT-DN-2026-00001` (PLN-BRACKET only).
- Whole vouchers that only hold deleted items: `MAT-STE-2026-00001`, `00002`, `00003`, `MAT-DN-2026-00001`,
  `ACC-SINV-2026-00001` (PLN-KIT), draft `MAT-PRE-2026-00001` and draft `PUR-ORD-2026-00001` (PLN raw materials).
- **30 Tracked Items** for deleted item codes: `GKRT-001-0001`..`0010`, `HST-001-0001`..`0010`, `SET-001` units.
- **Serial Nos**: 10 for the deleted `HST-001`; 30 received under deleted item codes (the 10 `GKRT-001-*` now say
  `GO-KART` in `Stores - SHRDC` with **0 ledger stock**, the 10 `SET-001-*` say `SEAT-001` with 1 ledger unit for 11 serials).
- **52 `FRM-001` serials** (`FRM-001-0017`..`0068`, 19 Nov) with no warehouse and no ledger bundle: generated, never received.
- **22 active serials on non-serial items** (`STR-001-0001`..`0010`, `WHL-001-0001`..`0012`, SHRDC).
- **SHRDC Go-Kart Tracked Items disagree with the ledger** in all 8 item/warehouse pairs (e.g. `WHL-001@Stores - SHRDC`:
  28 units vs 16 ledger; `WHL-001@Work In Progress - SHRDC`: 4 vs 16).
- 7 SHRDC Barcode Printing drafts `BP-2026-11-11-00001`..`BP-2026-11-16-00001`.
- 1,570 Error Log rows (1,503 Shopify, the rest dev tracebacks).

### Test-generated
- `ITM-01` (raw material, 27 Nov, no use).
- SHRDC Go-Kart order-to-manufacture runs: 6 identical submitted SOs to `Demo Buyer SHRDC` (`SAL-ORD-2026-01509`..`01514`,
  1–2 × GO-KART, MYR 4,770 each), 19 MRs `MAT-MR-2026-00009`..`00027`, POs `PUR-ORD-2026-00002`..`00005`,
  PRs `MAT-PRE-2026-00002`, `00010`..`00012`, WOs `MFG-WO-2026-00231`..`00234`, SEs `MAT-STE-2026-00124`..`00126`.
  They are repeated runs of one flow, but they are a coherent SHRDC sales→procurement→manufacture story.
- 5 drafts: `PUR-ORD-2026-00001`, `MAT-PRE-2026-00001` (both PLN, above), `MAT-MR-2026-00011`, `MFG-WO-2026-00233`,
  `MAT-STE-2026-00126`.

### Mixed datasets (Go-Kart vs power tools)
- GO-KART has two BOMs: `BOM-GO-KART-001` (SHRDC, default, no operations) and `BOM-GO-KART-002` (Voltra, made by
  `gokart_setup.py`). **`BOM-GO-KART-002` reuses the power-tool routing** Final Assembly → **Hi-Pot & Function Test** →
  Packing, so Go-Kart WO `MFG-WO-2026-00223` has job cards `PO-JOB00404` (P1-FAL-02), **`PO-JOB00405` (P1-TST-01, the
  power-tool electrical safety tester)** and `PO-JOB00406` (P1-PCK-01). A go-kart does not get a Hi-Pot test; this is
  the visible mix on the MES and the 3D floor.
- Go-Kart parts live in both companies: SHRDC (`Stores - SHRDC`, `Work In Progress - SHRDC`) and Voltra `P1 Stores - VPT`
  (8 FRM + 8 SEAT serials, 8 STR + 32 WHL units from `gokart_setup.py`). The Voltra side is internally consistent.
- No power-tool BOM contains Go-Kart parts, and no Go-Kart BOM contains power-tool parts.
- BOM history kept on purpose: `BOM-FG-DRL-800-001`..`003`, `BOM-FG-DRL-800-B-001`, `BOM-SA-ARM-S-002` (non-default).
  `MES-WF-00003` (Draft) and the 8 recipes point at `BOM-FG-DRL-800-001`; phase 3 should move them to the default BOM.

### Other observations (not changed in phase 2)
- 0 `Item Barcode` rows: no item has an ERPNext barcode; scanning relies on item codes, serials, batches and item_tracking
  8-digit numbers (phase 4).
- SHRDC workstations `WS-*` have no workstation type; SHRDC `FG-BENCH-01`/`FG-CABINET-01` default BOMs have no operations.
- item_tracking units stay "In Stock" after consumption (known gap, phase 4).

## 3. Proposed cleanup plan

Applied by `mes/setup/demo_cleanup.py` (idempotent; raw SQL for Item/Customer/Sales Order so no Shopify hook fires;
the Shopify integration stays enabled). Nothing below touches the Voltra power-tool dataset.

| # | Action | Records | Method |
|---|---|---|---|
| A | Archive Shopify-imported customers | 317 | `UPDATE tabCustomer SET disabled=1` (reversible) |
| B | Archive store-only items + `ITM-01` | 50 | `UPDATE tabItem SET disabled=1` (reversible) |
| C | Delete old-demo WOs, job cards, virtual WO | 12 + 24 + 1 | raw delete |
| D | Delete PLN-only vouchers with their SLE/GL/payment-ledger rows | `MAT-STE-2026-00001`..`00003`, `MAT-DN-2026-00001`, `ACC-SINV-2026-00001`, drafts `MAT-PRE-2026-00001`, `PUR-ORD-2026-00001` | raw delete |
| E | Strip deleted-item lines from `MAT-STE-2026-00004`, `00005`, `00007` (all zero-valued, so no GL change) | 8 SLE rows + their lines/bundles | raw delete |
| F | Delete orphan serials and units | 10 HST + 30 received under deleted codes + 52 never-received FRM serials; 30 Tracked Items | raw delete |
| G | Deactivate serials on non-serial items | 22 (`STR-001-*`, `WHL-001-*`) | `status='Inactive'`, warehouse cleared |
| H | Re-align SHRDC Go-Kart Tracked Items with the ledger | surplus units in 4 pairs (`Stores - SHRDC`) | surplus units → `Consumed` (WIP shortfalls are reported, not invented) |
| I | Delete 7 SHRDC Barcode Printing drafts and clear Error Log | 7 + 1,570 | raw delete |
| J | Separate Go-Kart from the power-tool line | see options | `gokart_setup.py` |
| K | SHRDC Go-Kart sales/procurement runs | see options | — |

**J (Go-Kart separation), recommended:** a dedicated Go-Kart cell in plant P1: workstation type `P1 Go-Kart Assembly`,
workstation `P1-GKA-01`, operations `Kart Chassis Assembly`, `Kart Wheel & Steering Fit`, `Kart Final Inspection`;
new Voltra BOM `BOM-GO-KART-003` with that routing; `BOM-GO-KART-002` deactivated; WO `00223` replaced by a new Go-Kart WO.
Alternative: drop Go-Kart from the MES plant and keep it only in SHRDC.

**K (SHRDC Go-Kart runs), recommended:** keep the submitted SHRDC flow (it was kept on request before), delete only the
3 non-PLN drafts (`MAT-MR-2026-00011`, `MFG-WO-2026-00233`, `MAT-STE-2026-00126`). Alternative: keep everything.

The script is wired as a step of `demo_reset.py` (`--cleanup`) so a fresh install resets the same way, and `data_audit.py`
verifies the result.

## 4. Result (applied 2026-12-01 after the user approved rows A–I, J = own Go-Kart cell, K = keep runs, drop 3 drafts)

`demo_cleanup.py` run: A 317 customers archived, B 50 items archived, C 24 job cards + 12 work orders + 1 virtual WO
deleted, D 7 vouchers deleted, E 2 mixed stock entries stripped + 2 line-less orphan ledger rows, F 79 serials + 30 units
deleted, G 22 serials deactivated, H 21 surplus units marked Consumed, I 7 label drafts + 1,570 Error Log rows deleted,
K 3 drafts deleted. A second run changes nothing (idempotent). No Item, Customer or Sales Order was saved through the ORM
(GO-KART `modified` unchanged, 0 Error Log rows afterwards).

`gokart_setup.py` run: workstation type `P1 Go-Kart Assembly`, workstation `P1-GKA-01`, operations `Kart Chassis Assembly`,
`Kart Wheel & Steering Fit`, `Kart Final Inspection`, BOM `BOM-GO-KART-003` (MYR 2,409.80); `MFG-WO-2026-00223` cancelled and
removed with its job cards; `BOM-GO-KART-002` deactivated; new order **`MFG-WO-2026-00235`** (GO-KART × 3, job cards
`PO-JOB00420`..`00422`, all at `P1-GKA-01`). Barcode sheet regenerated as `demo-barcodes/work-orders/MFG-WO-2026-00235_GO-KART.html`
(same unit codes as before); `DEMO-RUNBOOK.md` and `demo-barcodes/README.md` updated.

Audit after cleanup (`data_audit.py`): every orphan, leftover, draft and mixing check is **0**; Shopify customers/items
active **0**; Error Log **0**; Bin vs ledger mismatches **0**; dedicated Go-Kart cell **1**; active Go-Kart BOMs on
power-tool operations **0**. Counts: Work Order 32 (SHRDC 6, Voltra 26), Job Card 54, Stock Entry 14, Serial No 67,
Tracked Item 223 (21 Consumed), Sales Invoice 0, Workstation 17, Operation 20, BOM 33.

Residuals reported, not invented (SHRDC history only, no effect on the MES plant):
- `SEAT-001@Stores - SHRDC`: 4 Active serials vs 1 ledger unit, because 3 seats moved to WIP were received under the
  old code `SET-001` (`SET-001-0001`..`0003`, still used by `MAT-STE-2026-00124`/`00125`, so kept).
- SHRDC WIP: item_tracking units lag the ledger (FRM/SEAT/STR 1 vs 4, WHL 4 vs 16): the SHRDC transfers for WOs
  `00231`/`00234` never updated item_tracking.
- 35 items still share a `shopify_product_id` (needs a store-side decision; not changed).
