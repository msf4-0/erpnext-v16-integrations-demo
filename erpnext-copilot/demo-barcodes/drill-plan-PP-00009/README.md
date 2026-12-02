# Drill plan MFG-PP-2026-00009: scan sheets (27 Nov 2026)

Linked work orders for FG-DRL-800 × 5, scheduled from Fri 27 Nov 15:00. Open the sheet in `work-orders/` for an order and print it, or show it on a second screen. Operator badges are in `../badges.html`.

Build order: run the sub-assembly orders first, then the drill order.

| Order | Product | Station(s) | Badge | What to scan |
|---|---|---|---|---|
| MFG-WO-2026-00226 | SA-ARM-S Wound Armature | P1-WND-01, P1-OVN-01 | HR-EMP-00003, HR-EMP-00005 | RM-SHAFT-S, RM-LAM-ARM-S, RM-COMM-24 (scan item, qty 5); confirm RM-CU-WIRE 0.9, RM-INS-PAPER 3, RM-VARNISH 0.1 |
| MFG-WO-2026-00227 | SA-STA-S Wound Stator | P1-WND-02, P1-OVN-01 | HR-EMP-00004, HR-EMP-00005 | RM-LAM-STA-S (qty 5); confirm RM-CU-WIRE 1.1, RM-INS-PAPER 4, RM-VARNISH 0.1 |
| MFG-WO-2026-00228 | SA-HSG-DRL Drill Housing Set | P1-IMM-01 | HR-EMP-00001 | confirm RM-ABS-GRN 2.1, RM-TPE-GRN 0.25 |
| MFG-WO-2026-00229 | SA-HARN-S Harness | P1-SAB-01 | HR-EMP-00006 | RM-SW-TRIG, RM-CABLE, RM-STRAIN (qty 5 each) |
| MFG-WO-2026-00230 | SA-GBX-DRL Gearbox | P1-SAB-02 | HR-EMP-00007 | RM-GEAR-DRL, RM-GEARCASE-AL, RM-BRG-608 (qty 5 each); confirm RM-GREASE 0.15 |
| MFG-WO-2026-00225 | SA-MOT-S Motor Assembly | P1-MAS-01, P1-TST-01 | HR-EMP-00008 | SA-ARM-S, SA-STA-S, RM-BRG-608, RM-BRG-6000, RM-BRUSH-6X8, RM-FAN-S (qty 5 each) |
| MFG-WO-2026-00224 | FG-DRL-800 Drill | P1-FAL-01, P1-TST-01, P1-PCK-01 | HR-EMP-00009 | units and batches below |

## MFG-WO-2026-00224, FG-DRL-800 × 5

| What | Scan mode | Codes |
|---|---|---|
| Motor Assembly 800W (SA-MOT-S) | every unit | 00000819 – 00000823 |
| Drill Housing Set (SA-HSG-DRL) | every unit | 00000784 – 00000788 |
| Switch & Cable Harness 10A (SA-HARN-S) | every unit | 00000759 – 00000763 |
| Drill Gearbox Assembly (SA-GBX-DRL) | every unit | 00000734 – 00000738 |
| Carton Box (RM-BOX-S-B) | batch, then qty 5 | 00000839 |
| Keyless Chuck 13mm (RM-CHUCK-13-B) | batch, then qty 5 | 00000840 |
| Rating Label set (RM-LABEL-B) | batch, then qty 5 | 00000841 |
| User Manual (RM-MANUAL-B) | batch, then qty 5 | 00000842 |
| Screw Kit M4 (RM-SCREW-KIT-B) | batch, then qty 5 | 00000843 |
| Side Handle (RM-SIDE-HDL-B) | batch, then qty 5 | 00000844 |

These units differ from the ones on the 00203–00206 and 00223 sheets, so all the demo orders can run side by side. The batches are shared; each batch holds 60.

`unit-labels.html` and `all-work-orders.csv` here also list the units of the earlier demo orders (the exporter needs them to avoid handing out the same unit twice).

## Stock

No receipt was needed: P1 Stores covers these 7 orders plus every other open Voltra order (checked 27 Nov 14:40).

Regenerate (from the repo root):

```powershell
python mes/setup/export_shopfloor_labels.py demo-barcodes/drill-plan-PP-00009 MFG-WO-2026-00223 MFG-WO-2026-00203 MFG-WO-2026-00204 MFG-WO-2026-00205 MFG-WO-2026-00206 MFG-WO-2026-00226 MFG-WO-2026-00227 MFG-WO-2026-00225 MFG-WO-2026-00228 MFG-WO-2026-00229 MFG-WO-2026-00230 MFG-WO-2026-00224
```
