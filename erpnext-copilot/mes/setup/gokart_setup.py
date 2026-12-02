"""Go-Kart showcase line in the Voltra plant: its own cell (workstation type P1 Go-Kart Assembly, workstation P1-GKA-01,
three Go-Kart operations), a Voltra BOM for the existing GO-KART item (Frame, Steering Wheel, 4 Wheels, Seat) routed only
through that cell, stock in P1 Stores and open work orders. Go-Kart never touches the power-tool stations or operations.
Older Voltra Go-Kart BOMs are deactivated and their unstarted work orders replaced by orders on the current BOM.

The go-kart items are shared with SHRDC and linked to live Shopify products, so no Item is saved here (an Item save
syncs to Shopify). The routed BOM is made the item's default the way ERPNext's own "Is Default" tick does it (a direct
write of Item.default_bom, no Item save), so new go-kart work orders, SHRDC's included, get the three job cards.
SHRDC's BOM-GO-KART-001 stays active but has no operations, so go-kart work orders already submitted on it are given
the routed BOM's three operations and their job cards (assembly, wheel & steering fit, final inspection on P1-GKA-01).
Serial-numbered parts (Frame, Seat) get ERPNext serial numbers; Wheels and Steering Wheels get item_tracking units with
serial-number barcodes such as WHL-00873.

Runs inside the bench: FRAPPE_SITE=frontend ../env/bin/python gokart_setup.py <site.yaml> [--orders N,N...] [--stock-sets N] [--seed]
Without --orders it re-creates the replaced orders, or one order of 3 when nothing was replaced; --orders 0 makes none.
--seed makes it safe to run on every boot: stock is received only when no earlier go-kart receipt exists, and orders are
made only when the current BOM has no open work order.
"""
import json
import os
import sys

import frappe
import yaml
from frappe.model.naming import make_autoname
from frappe.utils import get_datetime

FG = "GO-KART"
PARTS = [("FRM-001", 1), ("STR-001", 1), ("WHL-001", 4), ("SEAT-001", 1)]
CELL_TYPE = "P1 Go-Kart Assembly"
CELL = "P1-GKA-01"
CELL_TEMPLATE = "P1-FAL-01"
CELL_COSTS = {"Labour": 30, "Consumables": 4, "Electricity": 2}
OPS = [
    ("Kart Chassis Assembly", 15, "<ol><li>Scan the frame serial label.</li><li>Fix the frame to the assembly stand.</li>"
     "<li>Mount and bolt the seat; scan the seat serial.</li></ol>"),
    ("Kart Wheel & Steering Fit", 12, "<ol><li>Scan and fit the four wheels.</li><li>Scan and fit the steering wheel.</li>"
     "<li>Torque wheel nuts and the steering column bolt.</li></ol>"),
    ("Kart Final Inspection", 6, "<ol><li>Check the steering turns lock to lock.</li><li>Spin each wheel and check the seat is secure.</li>"
     "<li>Apply the finished-kart label.</li></ol>"),
]
REMARK = "Go-Kart showcase"


def phase(msg):
    print(f"[gokart] {msg}", flush=True)


def buy_rate(code):
    return frappe.db.get_value("Item Price", {"item_code": code, "price_list": "Standard Buying"}, "price_list_rate") or 100


def ensure_cell():
    costs = [{"operating_component": k, "operating_cost": v} for k, v in CELL_COSTS.items()]
    if not frappe.db.exists("Workstation Type", CELL_TYPE):
        frappe.get_doc({"doctype": "Workstation Type", "workstation_type": CELL_TYPE, "workstation_costs": costs,
                        "description": "Go-Kart assembly cell at Shah Alam Plant"}).insert(ignore_permissions=True)
        phase(f"workstation type {CELL_TYPE}")
    if not frappe.db.exists("Workstation", CELL):
        t = frappe.get_doc("Workstation", CELL_TEMPLATE)
        frappe.get_doc({
            "doctype": "Workstation", "workstation_name": CELL, "workstation_type": CELL_TYPE, "plant_floor": t.plant_floor,
            "production_capacity": 1, "holiday_list": t.holiday_list, "warehouse": t.warehouse, "workstation_costs": costs,
            "working_hours": [{"start_time": h.start_time, "end_time": h.end_time, "enabled": h.enabled} for h in t.working_hours],
            "description": "Go-Kart assembly cell GKA-01 at Shah Alam Plant",
        }).insert(ignore_permissions=True)
        phase(f"workstation {CELL}")
    for op, mins, desc in OPS:
        if not frappe.db.exists("Operation", op):
            frappe.get_doc({"doctype": "Operation", "name": op, "description": desc}).insert(ignore_permissions=True)
            phase(f"operation {op}")


def bom_on_cell(name):
    ops = frappe.get_all("BOM Operation", filters={"parent": name}, pluck="operation", order_by="idx asc")
    return ops == [o for o, m, d in OPS]


def ensure_bom(company):
    for bom in frappe.get_all("BOM", filters={"item": FG, "company": company, "docstatus": 1, "is_active": 1}, pluck="name", order_by="creation desc"):
        if bom_on_cell(bom):
            return bom
    doc = frappe.get_doc({
        "doctype": "BOM", "item": FG, "company": company, "quantity": 1, "is_active": 1, "is_default": 0,
        "with_operations": 1, "rm_cost_as_per": "Price List", "buying_price_list": "Standard Buying", "currency": "MYR",
        "transfer_material_against": "Work Order",
        "items": [{"item_code": c, "qty": q, "rate": buy_rate(c)} for c, q in PARTS],
        "operations": [{"operation": o, "workstation_type": CELL_TYPE, "time_in_mins": t, "sequence_id": i + 1} for i, (o, t, d) in enumerate(OPS)],
    })
    doc.insert(ignore_permissions=True)
    doc.submit()
    phase(f"BOM {doc.name}: cost MYR {doc.total_cost:,.2f}")
    return doc.name


def retire_old_boms(company, bom):
    replaced = []
    for old in frappe.get_all("BOM", filters={"item": FG, "company": company, "docstatus": 1, "is_active": 1, "name": ("!=", bom)}, pluck="name"):
        for wo in frappe.get_all("Work Order", filters={"bom_no": old, "docstatus": 1, "status": "Not Started"}, fields=["name", "qty"]):
            if frappe.db.exists("Stock Entry", {"work_order": wo.name}):
                continue
            frappe.get_doc("Work Order", wo.name).cancel()
            for jc in frappe.get_all("Job Card", filters={"work_order": wo.name}, pluck="name"):
                frappe.delete_doc("Job Card", jc, force=True, ignore_permissions=True)
            frappe.delete_doc("Work Order", wo.name, force=True, ignore_permissions=True)
            replaced.append(float(wo.qty))
            phase(f"replaced work order {wo.name} (old BOM {old})")
        if not frappe.db.exists("Work Order", {"bom_no": old, "docstatus": 1, "status": ("not in", ["Completed", "Closed", "Cancelled"])}):
            frappe.db.set_value("BOM", old, {"is_active": 0, "is_default": 0})
            phase(f"BOM {old} deactivated")
    return replaced


def make_default(bom):
    if frappe.db.get_value("BOM", bom, "is_default") and frappe.db.get_value("Item", FG, "default_bom") == bom:
        return
    doc = frappe.get_doc("BOM", bom)
    doc.db_set("is_default", 1)
    doc.manage_default_bom()  # clears is_default on the other GO-KART BOMs and sets Item.default_bom without saving the Item
    phase(f"BOM {bom} is now the {FG} default")


def backfill_job_cards(bom):
    """Submitted, open go-kart work orders with no operations (made from an unrouted BOM such as BOM-GO-KART-001) get
    the routed BOM's operations on cell P1-GKA-01, run back to back from the planned start, and one job card each."""
    from erpnext.manufacturing.doctype.work_order.work_order import create_job_card
    from frappe.utils import add_to_date, flt

    src = frappe.get_doc("BOM", bom)
    done = []
    for name in frappe.get_all("Work Order", filters={"production_item": FG, "docstatus": 1,
                                                       "status": ("not in", ["Completed", "Closed", "Cancelled", "Stopped"])},
                               pluck="name", order_by="name asc"):
        if frappe.db.exists("Work Order Operation", {"parent": name}) or frappe.db.exists("Job Card", {"work_order": name}):
            continue
        wo = frappe.get_doc("Work Order", name)
        t = get_datetime(wo.planned_start_date)
        for op in src.operations:
            mins = flt(op.time_in_mins) * flt(wo.qty) / flt(src.quantity or 1)
            row = wo.append("operations", {
                "operation": op.operation, "workstation_type": op.workstation_type, "workstation": CELL,
                "description": op.description, "sequence_id": op.sequence_id, "hour_rate": op.hour_rate, "bom": bom,
                "time_in_mins": mins, "planned_start_time": t, "planned_end_time": add_to_date(t, minutes=mins),
                "batch_size": wo.qty, "status": "Pending", "completed_qty": 0,
                "planned_operating_cost": flt(op.hour_rate) * mins / 60.0})
            row.docstatus = 1
            row.db_insert()
            t = row.planned_end_time
        wo.calculate_operating_cost()
        wo.db_set({"planned_operating_cost": wo.planned_operating_cost, "total_operating_cost": wo.total_operating_cost,
                   "planned_end_date": t}, update_modified=False)
        wo.add_comment("Comment", f"Added the go-kart routing from {bom} and created its job cards.")
        jcs = []
        for row in wo.operations:
            row.job_card_qty = wo.qty  # set by WorkOrder.prepare_data_for_job_card on a normal submit
            create_job_card(wo, row, auto_create=True)
            jc = frappe.db.get_value("Job Card", {"work_order": name, "operation_id": row.name})
            frappe.db.set_value("Job Card", jc, {"expected_start_date": row.planned_start_time,
                                                 "expected_end_date": row.planned_end_time}, update_modified=False)
            jcs.append(jc)
        phase(f"work order {name}: added {len(jcs)} operations and job cards {', '.join(jcs)}")
        done.append(name)
    return done


def receipt(company, stores, rows, remark, tracked):
    import item_tracking.item_tracking.events as ev
    orig = ev._auto_create_tracked_items
    if not tracked:
        ev._auto_create_tracked_items = lambda *a, **k: []
    try:
        items = []
        for code, qty in rows:
            row = {"item_code": code, "qty": qty, "t_warehouse": stores, "basic_rate": buy_rate(code), "uom": "Nos",
                   "conversion_factor": 1}
            series = frappe.db.get_value("Item", code, ["has_serial_no", "serial_no_series"], as_dict=True)
            if series.has_serial_no:
                row["serial_no"] = "\n".join(make_autoname(series.serial_no_series or (code + "-.####")) for _ in range(int(qty)))
                row["use_serial_batch_fields"] = 1
            items.append(row)
        se = frappe.get_doc({"doctype": "Stock Entry", "stock_entry_type": "Material Receipt", "purpose": "Material Receipt",
                             "company": company, "remarks": f"{REMARK}: {remark}", "items": items})
        se.insert(ignore_permissions=True)
        se.submit()
    finally:
        ev._auto_create_tracked_items = orig
    phase(f"receipt {se.name}: {remark}, MYR {se.total_incoming_value:,.2f}")
    return se.name


def work_order(company, w, bom, qty, start):
    wo = frappe.get_doc({
        "doctype": "Work Order", "company": company, "production_item": FG, "bom_no": bom, "qty": qty,
        "use_multi_level_bom": 0, "source_warehouse": w["stores"], "wip_warehouse": w["wip"], "fg_warehouse": w["fg"],
        "planned_start_date": start,
    })
    wo.set_work_order_operations()
    wo.insert(ignore_permissions=True)
    wo.submit()
    jcs = frappe.get_all("Job Card", filters={"work_order": wo.name}, fields=["name", "workstation"], order_by="sequence_id asc")
    phase(f"work order {wo.name}: {FG} x {qty}, job cards {', '.join(j.name + ' ' + j.workstation for j in jcs)}")
    return {"name": wo.name, "qty": qty, "job_cards": [(j.name, j.workstation) for j in jcs]}


def main():
    S = yaml.safe_load(open(sys.argv[1]))
    args = sys.argv[2:]
    orders = [float(x) for x in args[args.index("--orders") + 1].split(",")] if "--orders" in args else None
    sets = int(args[args.index("--stock-sets") + 1]) if "--stock-sets" in args else 0
    company = S["company"]["name"]
    w = S["warehouses"]
    frappe.init(site=os.environ.get("FRAPPE_SITE", "frontend"), sites_path=".")
    frappe.connect()
    frappe.set_user("Administrator")
    out = {}
    try:
        ensure_cell()
        out["bom"] = ensure_bom(company)
        replaced = retire_old_boms(company, out["bom"])
        make_default(out["bom"])
        out["backfilled"] = backfill_job_cards(out["bom"])
        orders = orders if orders is not None else (replaced or [3])
        if "--seed" in args:
            if frappe.db.exists("Stock Entry", {"docstatus": 1, "purpose": "Material Receipt", "remarks": ("like", f"{REMARK}:%")}):
                sets = 0
                phase("go-kart stock already received, skipping receipts")
            if frappe.db.exists("Work Order", {"bom_no": out["bom"], "docstatus": 1,
                                               "status": ("not in", ["Completed", "Closed", "Cancelled"])}):
                orders = []
                phase(f"open work orders already on {out['bom']}, skipping new orders")
        frappe.db.commit()
        if sets:
            out["serial_receipt"] = receipt(company, w["stores"], [(c, q * sets) for c, q in PARTS if c in ("FRM-001", "SEAT-001")],
                                            "serial-numbered frames and seats", False)
            frappe.db.commit()
            out["unit_receipt"] = receipt(company, w["stores"], [(c, q * sets) for c, q in PARTS if c in ("WHL-001", "STR-001")],
                                          "wheels and steering wheels (serial-number barcodes)", True)
            frappe.db.commit()
        start = get_datetime(os.environ.get("DEMO_START") or frappe.utils.now_datetime().strftime("%Y-%m-%d 08:00:00"))
        out["work_orders"] = [work_order(company, w, out["bom"], q, start) for q in orders if q > 0]
        frappe.db.commit()
    except Exception:
        frappe.db.rollback()
        raise
    finally:
        print(json.dumps(out, default=str))
        frappe.destroy()


if __name__ == "__main__":
    main()
