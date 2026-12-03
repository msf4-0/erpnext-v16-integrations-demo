"""Give every tracked unit of the MES plant one compact serial that is also its barcode, idempotent:
SN-00000873 / barcode 00000873 on WHL-001 becomes serial and barcode WHL-00873 (item prefix + the last 5 digits).

New units get this format from item_tracking itself; this updates units created before the change, only in the
plant company's warehouses (other companies keep their labels). Old 8-digit labels keep working: the MES scan
resolves them to the renumbered unit. Runs inside the bench as Administrator (see install-mes.ps1 -Only barcodes).
Company: env MES_COMPANY, else company.name in site.yaml next to this script.
"""
import os

import frappe
import yaml

frappe.init(site=os.environ["FRAPPE_SITE"], sites_path=".")
frappe.connect()
frappe.set_user("Administrator")
company = os.environ.get("MES_COMPANY")
if not company:
    with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "site.yaml"), encoding="utf-8") as fh:
        company = yaml.safe_load(fh)["company"]["name"]
if not frappe.db.exists("DocType", "Tracked Item"):
    print("no Tracked Item DocType: nothing to do")
else:
    from item_tracking.item_tracking.doctype.tracked_item.tracked_item import serial_prefix

    rows = frappe.db.sql("""select t.name, t.item_code, t.serial_no from `tabTracked Item` t
        join `tabWarehouse` w on w.name = t.current_warehouse
        where w.company = %s and t.serial_no regexp '^SN-000[0-9]{5}$'""", company, as_dict=True)
    done = 0
    for r in rows:
        serial = "%s-%s" % (serial_prefix(r.item_code), r.serial_no[-5:])
        if frappe.db.exists("Tracked Item", {"serial_no": serial}) or frappe.db.exists("Serial No", serial):
            print("skipped %s: %s already exists" % (r.name, serial))
            continue
        frappe.db.set_value("Tracked Item", r.name, {"serial_no": serial, "barcode": serial}, update_modified=False)
        done += 1
    frappe.db.commit()
    left = frappe.db.sql("""select count(*) from `tabTracked Item` t join `tabWarehouse` w on w.name = t.current_warehouse
        where w.company = %s and t.serial_no regexp '^SN-'""", company)[0][0]
    print("units renumbered %s; %s units of %s still carry an SN- serial" % (done, left, company))
frappe.destroy()
