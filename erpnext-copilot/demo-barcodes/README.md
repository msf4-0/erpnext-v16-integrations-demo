# Demo barcodes (clean build, 27 Nov 2026)

Every code here is a real ERPNext record on the sandbox (`http://localhost:8000`, company Voltra Power Tools Sdn Bhd).

## How the codes work

Each label carries one short identifier and nothing else; ERPNext looks up the rest when it is scanned.

| Identifier | Format | Example | Scanning it gives |
|---|---|---|---|
| Unit serial (tracked part) | item prefix + 5 digits | `WHL-00873` | Tracked Item → item WHL-001, current warehouse, status, history |
| ERPNext serial number | item series | `FRM-001-0075` | Serial No → item FRM-001, warehouse, status |
| Batch | `B-YYMM-NNN` (new); the 6 demo batches keep `00000839`–`00000844` | `B-2612-001` | Batch → item, free quantity in the allowed warehouses, expiry |
| Item code | item code | `RM-MANUAL` | Item, then the operator enters the quantity |

Old 8-digit unit labels (e.g. `00000873`) still scan and resolve to the renumbered unit.

## Showcase order: MFG-WO-2026-00235, Go-Kart (assembled), GO-KART × 3

Open `work-orders/MFG-WO-2026-00235_GO-KART.html` and print it. The order runs at **P1-GKA-01**, the Go-Kart assembly cell: chassis, wheels and steering, final inspection.

| What | Scan mode | Codes |
|---|---|---|
| Frame (FRM-001) | every unit, ERPNext serial number | FRM-001-0075, FRM-001-0076, FRM-001-0077 |
| Seat (SEAT-001) | every unit, ERPNext serial number | SEAT-001-0007, SEAT-001-0008, SEAT-001-0009 |
| Steering Wheel (STR-001) | every unit, serial = barcode | STR-00850 – STR-00852 |
| Wheel (WHL-001), 4 per kart | every unit, serial = barcode | WHL-00873 – WHL-00884 |

That is 21 scans. Scan the 3 frames and 3 seats before **Issue**: ERPNext then moves and later consumes exactly those serial numbers. **Operator badge:** `HR-EMP-00010` (Priya Devi, P1-FAL-02).

The scanned frame and seat serial numbers are exactly the ones ERPNext issues and consumes, so a go-kart's parts can be traced from its serial number in ERPNext. Finishing the order creates GO-KART serials (GO-KART-0001 …) in P1 Finished Goods.

Spare go-kart stock in P1 Stores covers one more run of 3 (other frame/seat serials, wheels WHL-00853 – WHL-00872, steering wheels STR-00845 – STR-00849). You can print those from `unit-labels.html`, or regenerate the sheet after the first run.

## Drill test order: MFG-WO-2026-00203, 13mm Electric Drill 800W (batch), FG-DRL-800-B × 5

Open `work-orders/MFG-WO-2026-00203_FG-DRL-800-B.html` and print it, or show it on a second screen and scan it from there.

| What | Scan mode | Codes |
|---|---|---|
| Motor Assembly 800W (SA-MOT-S) | every unit | MOT-00834 – MOT-00838 |
| Drill Housing Set (SA-HSG-DRL) | every unit | HSG-00794 – HSG-00798 |
| Switch & Cable Harness 10A (SA-HARN-S) | every unit | HARN-00774 – HARN-00778 |
| Drill Gearbox Assembly (SA-GBX-DRL) | every unit | GBX-00744 – GBX-00748 |
| Carton Box (RM-BOX-S-B) | batch, once | 00000839 |
| Keyless Chuck 13mm (RM-CHUCK-13-B) | batch, once | 00000840 |
| Rating Label set (RM-LABEL-B) | batch, once | 00000841 |
| User Manual (RM-MANUAL-B) | batch, once | 00000842 |
| Screw Kit M4 (RM-SCREW-KIT-B) | batch, once | 00000843 |
| Side Handle (RM-SIDE-HDL-B) | batch, once | 00000844 |

That is 20 unit scans plus 6 batch scans. Each batch holds 60, but the station counts only the 5 this order needs.

**Operator badge:** scan `HR-EMP-00009` (Hafiz Rahman, Final Assembly P1-FAL-01) from `badges.html`.

**Codes that should be refused (good to show):**
- Scanning the same unit twice gives "Duplicate scan".
- `99999999` gives "Unknown barcode".
- A unit from another order's list, for example `MOT-00829` (an SA-MOT-S unit set aside for MFG-WO-2026-00204), is accepted. Units are interchangeable stock; the lists only stop two orders sharing a unit.

## Other orders with sheets

| Order | Product | Sheet |
|---|---|---|
| MFG-WO-2026-00204 | FG-DRL-800 × 5 | `work-orders/MFG-WO-2026-00204_FG-DRL-800.html` |
| MFG-WO-2026-00205 | FG-RH-800 × 5 | `work-orders/MFG-WO-2026-00205_FG-RH-800.html` |
| MFG-WO-2026-00206 | FG-CS-1400 × 5 | `work-orders/MFG-WO-2026-00206_FG-CS-1400.html` |

## Files

- `work-orders/*.html|csv`: one printable sheet and one CSV per order (`all-work-orders.csv` has all of them).
- `unit-labels.html`, `batch-labels.html`: every label, grouped by item.
- `badges.html`, `badges.csv`: operator ID badges (Employee ID).
- `units/`, `batches/`, `items/`, `badges/`: the individual PNGs.

To regenerate the sheets (from the repo root):

```powershell
python mes/setup/export_shopfloor_labels.py demo-barcodes MFG-WO-2026-00235 MFG-WO-2026-00203 MFG-WO-2026-00204 MFG-WO-2026-00205 MFG-WO-2026-00206
```
