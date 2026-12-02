"""Dock traffic for the 3D floor: finished goods in P1 Finished Goods, supplier Purchase Receipts into P1 Stores and
customer Delivery Notes out of P1 Finished Goods, posted at times spread over the last few hours so the floor's
supplier and delivery trucks have documents to replay.

No Sales Order is made and no Customer is saved through the ORM: the shopify app hooks both and calls the live store.
Missing demo customers are inserted with raw SQL. item_tracking unit creation is switched off for this run.
Re-running skips if the marker documents already exist; pass --force to add another round.

Runs inside the bench: FRAPPE_SITE=frontend ../env/bin/python floor_logistics.py <products.yaml> <site.yaml> [--force]
"""
import json
import os
import sys

import frappe
import yaml
from frappe.utils import add_to_date, now, now_datetime

MARK = "FLOOR-DEMO"
CUSTOMERS = ["Demo Customer - Hardware Retail", "Demo Customer - Contractor Supply", "Demo Customer - Online Distributor"]
FG_STOCK = [("FG-DRL-800", 40), ("FG-RH-800", 24), ("FG-CS-1400", 30)]
RECEIPTS = [
    ("Demo Supplier - Polymer Resins", 330),
    ("Demo Supplier - Copper & Magnetics", 270),
    ("Demo Supplier - Bearings", 210),
    ("Demo Supplier - Electrical", 150),
    ("Demo Supplier - Motor Components", 95),
    ("Demo Supplier - Packaging & Print", 45),
    ("Demo Supplier - Precision Metal Parts", 15),
]
DELIVERIES = [
    (0, [("FG-DRL-800", 8), ("FG-CS-1400", 4)], 240),
    (1, [("FG-RH-800", 6)], 180),
    (2, [("FG-DRL-800", 5), ("FG-RH-800", 3)], 120),
    (0, [("FG-CS-1400", 6)], 60),
    (1, [("FG-DRL-800", 4), ("FG-RH-800", 2)], 25),
]
WHOLE = {"Nos", "Pair", "Set", "Unit"}


def phase(msg):
    print(f"[floor] {msg}", flush=True)


def quiet_tracking():
    import item_tracking.item_tracking.events as ev
    ev._auto_create_tracked_items = lambda *a, **k: []
    ev._create_finished_good_barcode_printing = lambda *a, **k: None


def stamp(minutes_ago):
    t = add_to_date(now_datetime(), minutes=-minutes_ago)
    return {"set_posting_time": 1, "posting_date": t.strftime("%Y-%m-%d"), "posting_time": t.strftime("%H:%M:%S")}


def buy_rate(code, P):
    rate = frappe.db.get_value("Item Price", {"item_code": code, "price_list": "Standard Buying"}, "price_list_rate")
    if rate:
        return rate
    return next((float(r[3]) for r in P["raw_materials"] if r[0] == code), 1.0)


def fg_cost(code, company):
    bom = frappe.db.get_value("BOM", {"item": code, "company": company, "is_default": 1, "docstatus": 1}, ["total_cost", "quantity"], as_dict=True)
    return round(bom.total_cost / (bom.quantity or 1), 2) if bom and bom.total_cost else 150.0


def ensure_customers():
    group = frappe.db.get_single_value("Selling Settings", "customer_group") or frappe.db.get_value("Customer Group", {"is_group": 0}, "name")
    territory = frappe.db.get_single_value("Selling Settings", "territory") or frappe.db.get_value("Territory", {"is_group": 0}, "name")
    made = []
    for name in CUSTOMERS:
        if frappe.db.exists("Customer", name):
            continue
        ts = now()
        frappe.db.sql(
            """insert into `tabCustomer` (name, customer_name, customer_type, customer_group, territory, disabled, docstatus,
               idx, owner, modified_by, creation, modified) values (%s, %s, 'Company', %s, %s, 0, 0, 0, 'Administrator',
               'Administrator', %s, %s)""",
            (name, name, group, territory, ts, ts),
        )
        made.append(name)
    phase(f"customers inserted without hooks: {made or 'none needed'}")
    return made


def fg_receipt(company, fg_wh):
    se = frappe.get_doc({
        "doctype": "Stock Entry", "stock_entry_type": "Material Receipt", "purpose": "Material Receipt", "company": company,
        "remarks": f"{MARK}: finished goods from earlier production runs",
        "items": [{"item_code": c, "qty": q, "t_warehouse": fg_wh, "basic_rate": fg_cost(c, company), "uom": "Nos",
                   "conversion_factor": 1} for c, q in FG_STOCK],
        **stamp(420),
    })
    se.insert(ignore_permissions=True)
    se.submit()
    phase(f"finished goods {se.name}: {', '.join(f'{c} x {q}' for c, q in FG_STOCK)}")
    return se.name


def purchase_receipt(company, stores, supplier, codes, minutes_ago, n, P):
    items = []
    for code in codes:
        if not frappe.db.exists("Item", code) or frappe.db.get_value("Item", code, "has_batch_no"):
            continue
        uom = frappe.db.get_value("Item", code, "stock_uom")
        items.append({"item_code": code, "qty": 40 if uom in WHOLE else 12, "rate": buy_rate(code, P), "uom": uom,
                      "stock_uom": uom, "conversion_factor": 1, "warehouse": stores})
    pr = frappe.get_doc({
        "doctype": "Purchase Receipt", "company": company, "supplier": supplier, "set_warehouse": stores,
        "supplier_delivery_note": f"{MARK}-{n:02d}", "currency": "MYR", "items": items, **stamp(minutes_ago),
    })
    pr.insert(ignore_permissions=True)
    pr.submit()
    phase(f"purchase receipt {pr.name}: {supplier}, {len(items)} lines, qty {pr.total_qty:g}")
    return pr.name


def delivery_note(company, fg_wh, customer, rows, minutes_ago, n, P):
    price = {r[0]: float(r[2]) for r in P["finished_goods"]}
    dn = frappe.get_doc({
        "doctype": "Delivery Note", "company": company, "customer": customer, "set_warehouse": fg_wh,
        "po_no": f"{MARK}-{n:02d}", "currency": "MYR", "selling_price_list": "Standard Selling",
        "items": [{"item_code": c, "qty": q, "rate": price.get(c, 300.0), "uom": "Nos", "stock_uom": "Nos",
                   "conversion_factor": 1, "warehouse": fg_wh} for c, q in rows],
        **stamp(minutes_ago),
    })
    dn.insert(ignore_permissions=True)
    dn.submit()
    phase(f"delivery note {dn.name}: {customer}, {', '.join(f'{c} x {q}' for c, q in rows)}")
    return dn.name


def main():
    P = yaml.safe_load(open(sys.argv[1]))
    S = yaml.safe_load(open(sys.argv[2]))
    company = S["company"]["name"]
    w = S["warehouses"]
    frappe.init(site=os.environ.get("FRAPPE_SITE", "frontend"), sites_path=".")
    frappe.connect()
    frappe.set_user("Administrator")
    out = {"purchase_receipts": [], "delivery_notes": []}
    try:
        if "--force" not in sys.argv and frappe.db.exists("Purchase Receipt", {"company": company, "supplier_delivery_note": ("like", f"{MARK}-%"), "docstatus": 1}):
            phase("floor demo documents already exist; pass --force to add another round")
            return
        quiet_tracking()
        out["customers"] = ensure_customers()
        frappe.db.commit()
        out["fg_receipt"] = fg_receipt(company, w["fg"])
        frappe.db.commit()
        for n, (supplier, ago) in enumerate(RECEIPTS, 1):
            out["purchase_receipts"].append(purchase_receipt(company, w["stores"], supplier, P["suppliers"][supplier], ago, n, P))
            frappe.db.commit()
        for n, (ci, rows, ago) in enumerate(DELIVERIES, 1):
            out["delivery_notes"].append(delivery_note(company, w["fg"], CUSTOMERS[ci], rows, ago, n, P))
            frappe.db.commit()
    except Exception:
        frappe.db.rollback()
        raise
    finally:
        print(json.dumps(out, default=str))
        frappe.destroy()


if __name__ == "__main__":
    main()
