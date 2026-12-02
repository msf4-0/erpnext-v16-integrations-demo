# Barcode, serial and batch architecture (phase 4, 2026-12-02)

## The rule

A label carries **one short identifier and nothing else**: no item description, date, batch or warehouse in the barcode.
The USB scanner reads that identifier, and ERPNext looks up everything else.

| Field | Example | Identifies | Where it lives |
|---|---|---|---|
| Item code | `WHL-001`, `RM-MANUAL` | the product | `Item` |
| Unit serial (item_tracking unit) | `WHL-00873` | one physical part without an ERPNext serial | `Tracked Item.serial_no`, also `Tracked Item.barcode` |
| ERPNext serial number | `FRM-001-0075`, `GO-KART-0001` | one physical unit of a serial-numbered item | `Serial No` (name) |
| Batch number | `B-2612-001` | one production or receipt batch | `Batch` (name) |
| Barcode printed | the serial or batch number itself, CODE128 | | label PNG from ERPNext's renderer |

- **Unit serial format:** item prefix + `-` + 5 digits. The prefix is the first word of the item code after a group
  prefix (`SA`, `FG`, `RM`, `SHR`), at most 4 letters: `WHL-001` → `WHL`, `SA-MOT-S` → `MOT`, `SA-HSG-DRL` → `HSG`,
  `FG-DRL-800` → `DRL`. The 5 digits come from one counter shared by all units (`tabSeries` `MES-NUM-`), so the number
  alone is unique and two items with the same prefix can never get the same serial. Labels are 8–10 characters.
- **Batch format:** `B-YYMM-NNN` (`B-2612-001`), its own counter per month (`tabSeries` `B-2612-`). A batch can never look
  like a unit serial (different shape) and is never combined into one.
- **ERPNext serial-numbered items** (FRM-001, SEAT-001, GO-KART) keep ERPNext's own series (`FRM-001-.####`); the serial
  is the barcode. item_tracking no longer creates a second "tracked unit" identity for them.
- **Legacy codes:** the 6 demo batches keep `00000839`–`00000844` (printed, on posted stock entries). Old 8-digit unit
  labels (`00000873`) still scan and resolve to the renumbered unit (`WHL-00873`). SHRDC units (company SHRDC, history only)
  keep their old 8-digit barcodes; only P1 (Voltra plant) units were renumbered.

## Where each identifier is made

| Event | Code | Result |
|---|---|---|
| Receipt of a non-serial, non-batch item (Material Receipt, Purchase Receipt, Manufacture output) | item_tracking `events._auto_create_tracked_items` → `tracked_item.create_tracked_units` | one Tracked Item per unit, `serial_no` = `barcode` = `WHL-00915` |
| Receipt of a serial-numbered item | ERPNext | Serial Nos from the item's series; no Tracked Item (changed this phase) |
| Batch named by ERPNext (item has "create new batch", no series) | item_tracking `events.number_batch` (Batch before_insert) | `B-YYMM-NNN` |
| Output batch of a finished batch order | MES `mes_work_order_action` finish → `_prelude.mes_new_batch_id` → item_tracking `reserve_batch_number` | `B-YYMM-NNN`, plus `MES Batch Genealogy` listing the input batches |
| Renumbering existing units | `mes/setup/unit_barcodes.py` (install-mes.ps1 -Only barcodes), plant company only, idempotent | `SN-00000873`/`00000873` → `WHL-00873` |

Code: `F:\ERPNEXT\erpnextcomp_demo\repos\item_tracking\item_tracking\item_tracking\doctype\tracked_item\tracked_item.py`
(`serial_prefix`, `_next_serial_no`, `next_batch_number`, `reserve_batch_number`, `barcode_value`) and `.../events.py`.

## How a scan resolves (`mes/server_scripts/_prelude.py` `mes_resolve_scan`)

The scanned text (or the `tracking_id`/`serial_no`/`batch_no`/`barcode`/`item_code` parameter of a QR URL) is looked up
in this order; the first hit wins:

1. Tracked Item by `barcode`, then by `serial_no` → **tracked unit** (`WHL-00873`)
2. ERPNext Serial No of a serial-numbered item → **serial number** (`FRM-001-0075`)
3. Tracked Item by name (tracking ID `WHL-001-0037`, the QR payload) → **tracked unit**
4. Any other Serial No (e.g. inactive serials of items no longer serial-numbered)
5. Legacy 8-digit unit label `000ddddd` → the one tracked unit whose serial ends in `-ddddd`
6. Batch by name → **batch** (`B-2612-001`, `00000839`)
7. `Item Barcode` row (supplier EAN etc.) → **item barcode**
8. Item code → **item code**

Then `mes_sf_scan` adds the live state from ERPNext and answers with item, unit/serial, batch, warehouse and the verdict:

- **unit / serial:** `mes_unit_state` (Tracked Item `current_warehouse`/`current_status`, or Serial No `warehouse`/`status`);
  refused if already used on an order, not In Stock/Active, in the wrong warehouse (only the order's stores or WIP count),
  under an open defect, over the requirement, or beyond what the ERPNext Bin holds.
- **batch:** `mes_batch_state` (ERPNext batch quantity in the allowed warehouses, minus what valid scans on open orders
  already claim; disabled, expired). Quantity is entered or taken as "remaining".
- **item code / item barcode:** quantity items only; per-unit and batch items refuse their bare item code.
- `-B` vs plain twins get "Wrong version" with the item to scan instead.

The answer now also carries `warehouse` and `resolved_as`, so the station shows where the unit was found.

## How scans drive ERPNext stock (the separation is enforced, not just printed)

1. **Issue** (`mes_sf_issue`): every **batch** material and every **serial-numbered** material must be scanned first
   (refused with `scans_needed` otherwise; the station's Issue page now lists both). The Material Transfer takes exactly
   the scanned batches (`mes_batch_split`) and exactly the scanned serial numbers. Tracked units scanned before Issue are
   added as `tracked_items` rows, so item_tracking moves them to WIP.
2. **Build:** tracked units (wheels, steering wheels, sub-assemblies) can be scanned at Issue or Build; good units can only
   be reported for complete scanned sets (`mes_kits`).
3. **Finish** (`mes_work_order_action` finish): the Manufacture entry consumes the serial numbers that were issued (= the
   scanned ones) and now hands the scanned tracked units to item_tracking as `tracked_items` (`mes_attach_units`): a unit
   item_tracking still showed in stores is first moved to WIP with a history row pointing at the issue, then item_tracking
   marks it **Consumed** on submit (and restores it if the entry is cancelled). Batch output gets a `B-YYMM-NNN` batch and
   genealogy.

## Gaps found and what was done

| # | Gap | Effect | Status |
|---|---|---|---|
| 1 | Serials and batches shared one 8-digit counter and looked identical; units had three IDs (tracking ID, `SN-` serial, 8-digit barcode) | unclear which code is what | **Fixed:** units `WHL-00873` (serial = barcode), batches `B-YYMM-NNN` |
| 2 | Tracked Item names (`SEAT-001-0002`) equal ERPNext Serial No names for FRM-001/SEAT-001 (SHRDC units created before those items got serials) | scanning spare seat `SEAT-001-0002` on the go-kart order was refused as "Consumed" (it resolved to the SHRDC tracked unit) | **Fixed** in the resolve order (ERPNext serial wins for serial-numbered items); item_tracking no longer creates tracked units for serial-numbered items |
| 3 | Issue did not require serial scans: ERPNext auto-picked frames/seats (FIFO), and the scanned ones at Build were different | "scanned serial = consumed serial" was false | **Fixed:** serial items must be scanned before Issue (server + station UI) |
| 4 | item_tracking units stayed "In Stock" in stores after MES consumption | Tracked Item list and any report on it wrong after every run | **Fixed** for MES finish (units Consumed, with history); units scanned before Issue also move to WIP |
| 5 | 0 `Item Barcode` rows | supplier EANs would not scan | Works when added (tested with a temporary EAN); none added: adding rows must not go through `Item.save` (Shopify hooks), use a raw child-row insert |
| 6 | SHRDC item_tracking lags the ledger in `Work In Progress - SHRDC` (FRM/SEAT/STR 1 unit vs 4, WHL 4 vs 16), and 26 SHRDC tracked units of FRM-001/SEAT-001 duplicate ERPNext serials (names like `FRM-001-0004` exist as both); `SET-001-0001..0003` serials of SEAT-001 sit in SHRDC WIP | SHRDC history only; no effect on the MES plant | **Open, reported** (SHRDC data is not changed by the MES) |
| 7 | Stock moved on the ERPNext desk (not via MES) without filling `tracked_items` still leaves units stale | same as 4, outside MES | **Open** (needs the scan popup on the desk, or a ledger-driven sync in item_tracking) |
| 8 | Serial-numbered items are not batch-tracked in this demo, so "serial → batch" has no data to show | | By design for the demo data; the lookup returns a batch when a batch is scanned |

## Tests (`mes/setup/test_scan_matrix.py`)

Runs the deployed `mes_*` API server scripts as `appsmith-mes@local.test` exactly as `/api/method/<name>` does, inside
the bench, with every scenario rolled back (commit is blocked; the run checks that no scan, batch, stock entry or series
number is left behind). 107 checks, 107 pass (2026-12-02, after the fixes; before them 7 failed: gaps 2, 3, 4 and two
test-data mistakes).

Covered: badge/operator refusals; new unit serial = barcode = `WHL-#####`; auto batch `B-YYMM-NNN`; serial item receipt
creates no tracked unit; unit by serial barcode, tracking ID, QR URL and old 8-digit label; scan answer with item, serial
and warehouse; duplicate, over-requirement, wrong location (SHRDC unit), consumed unit, wrong item, batch on the wrong
order, unknown code; ERPNext serials incl. the colliding spare seat; Issue refused before serial scans; full go-kart run
(scan 6 serials → Issue moves exactly them → 15 unit scans → 3 job cards → Finish consumes exactly them, 15 units
Consumed, GO-KART serials created); full drill batch run (6 batch labels, refusals for bare item code, no quantity,
fractions, over-requirement; Issue takes exactly the scanned batches; 20 unit scans; Finish makes a `B-YYMM-NNN` batch
with genealogy of 6 inputs, 20 units Consumed; the new batch number scans as a batch); `-B` vs plain "Wrong version";
supplier EAN via `Item Barcode`.

Run: `docker cp mes/setup/test_scan_matrix.py comp_demo-bench-1:/tmp/ ; docker exec -e FRAPPE_SITE=frontend -w /home/frappe/frappe-bench/sites comp_demo-bench-1 ../env/bin/python -W ignore /tmp/test_scan_matrix.py /tmp/out.json`
