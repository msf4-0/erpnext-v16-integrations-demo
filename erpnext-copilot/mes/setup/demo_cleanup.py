"""Demo data cleanup approved on 2026-12-01 (demo-readiness/data-audit.md, plan rows A-I and K). Rule-based and idempotent,
so a fresh install with the same leftovers is cleaned the same way and a second run changes nothing.

A  archive Shopify-imported customers that no transaction uses (disabled=1)
B  archive store-only Shopify items and known test items (disabled=1)
C  delete Work Orders for missing items, Job Cards on cancelled/missing Work Orders, Virtual Work Orders for missing items
D  delete vouchers whose every line is a missing item, with their ledger, GL, payment-ledger and bundle rows
E  strip zero-valued missing-item lines (and their ledger and bundle rows) from mixed Stock Entries
F  delete Serial Nos and Tracked Items of missing items, serials received under a missing item code that no valid
   bundle uses, and Active serials that never reached a warehouse
G  deactivate Active serials of items that are not serial-tracked
H  mark surplus item_tracking units 'Consumed' where 'In Stock' units exceed the ledger
I  delete Barcode Printing drafts outside the plant company and clear the Error Log
K  delete the named draft documents left by the SHRDC Go-Kart runs

Item, Customer and Sales Order rows are only touched with raw SQL: the shopify app hooks them and calls the live store.

Standalone: FRAPPE_SITE=frontend ../env/bin/python demo_cleanup.py <site.yaml> [--dry-run]
From demo_reset.py: run(company) is called before the Voltra wipe.
"""
import json
import os
import sys

import frappe

GOKART_ITEMS = ["GO-KART", "FRM-001", "SEAT-001", "WHL-001", "STR-001"]
TEST_ITEMS = ["ITM-01"]
DRAFTS = [("Material Request", "MAT-MR-2026-00011"), ("Work Order", "MFG-WO-2026-00233"), ("Stock Entry", "MAT-STE-2026-00126")]
VOUCHERS = [("Stock Entry", "Stock Entry Detail"), ("Delivery Note", "Delivery Note Item"), ("Sales Invoice", "Sales Invoice Item"),
            ("Purchase Receipt", "Purchase Receipt Item"), ("Purchase Order", "Purchase Order Item"),
            ("Material Request", "Material Request Item")]
LEDGERS = [("Stock Ledger Entry", "voucher_no"), ("GL Entry", "voucher_no"), ("Payment Ledger Entry", "voucher_no"),
           ("Serial and Batch Bundle", "voucher_no"), ("Repost Item Valuation", "voucher_no")]
LOG = {}
DRY = False


def phase(msg):
    print(f"[demo-cleanup] {msg}", flush=True)


def note(key, names):
    names = list(names)
    LOG[key] = LOG.get(key, []) + names
    phase(f"{key}: {len(names)}" + (" (dry run)" if DRY and names else ""))
    return names


def sql_list(query, values=None):
    return frappe.db.sql_list(query, values or {})


def delete_docs(dt, names):
    names = list(names)
    if DRY or not names:
        return
    meta = frappe.get_meta(dt)
    for i in range(0, len(names), 500):
        chunk = names[i:i + 500]
        for tf in meta.get_table_fields():
            frappe.db.delete(tf.options, {"parent": ("in", chunk), "parenttype": dt})
        for ref in ("Comment", "Communication"):
            frappe.db.delete(ref, {"reference_doctype": dt, "reference_name": ("in", chunk)})
        frappe.db.delete("Version", {"ref_doctype": dt, "docname": ("in", chunk)})
        frappe.db.delete(dt, {"name": ("in", chunk)})


def delete_bundles(names):
    delete_docs("Serial and Batch Bundle", names)


def archive_customers():
    names = note("A_archived_customers", sql_list("""select c.name from tabCustomer c where ifnull(c.shopify_customer_id,'')<>'' and c.disabled=0
        and not exists(select 1 from `tabSales Order` x where x.customer=c.name)
        and not exists(select 1 from `tabDelivery Note` x where x.customer=c.name)
        and not exists(select 1 from `tabSales Invoice` x where x.customer=c.name)
        and not exists(select 1 from `tabQuotation` x where x.party_name=c.name)"""))
    if names and not DRY:
        frappe.db.sql("update tabCustomer set disabled=1 where name in %(n)s", {"n": names})


def archive_items():
    names = sql_list("""select i.name from tabItem i where i.disabled=0 and i.item_group='Products' and i.name not in %(gk)s
        and not exists(select 1 from `tabStock Ledger Entry` s where s.item_code=i.name)
        and not exists(select 1 from `tabBOM Item` b where b.item_code=i.name)
        and not exists(select 1 from tabBOM b where b.item=i.name)
        and not exists(select 1 from `tabSales Order Item` s where s.item_code=i.name)""", {"gk": GOKART_ITEMS})
    names += sql_list("""select i.name from tabItem i where i.disabled=0 and i.name in %(t)s
        and not exists(select 1 from `tabStock Ledger Entry` s where s.item_code=i.name)
        and not exists(select 1 from `tabBOM Item` b where b.item_code=i.name)""", {"t": TEST_ITEMS})
    note("B_archived_items", names)
    if names and not DRY:
        frappe.db.sql("update tabItem set disabled=1 where name in %(n)s", {"n": names})


def orphan_orders():
    wos = sql_list("""select w.name from `tabWork Order` w left join tabItem i on i.name=w.production_item where i.name is null
        and not exists(select 1 from `tabStock Entry` s where s.work_order=w.name)""")
    jcs = sql_list("""select j.name from `tabJob Card` j left join `tabWork Order` w on w.name=j.work_order
        where w.name is null or w.docstatus=2 or w.name in %(w)s""", {"w": wos or [""]})
    delete_docs("Job Card", note("C_deleted_job_cards", jcs))
    delete_docs("Work Order", note("C_deleted_work_orders", wos))
    if frappe.db.exists("DocType", "Virtual Work Order"):
        vwos = sql_list("select v.name from `tabVirtual Work Order` v left join tabItem i on i.name=v.production_item where i.name is null")
        delete_docs("Virtual Work Order", note("C_deleted_virtual_work_orders", vwos))


def missing_item_vouchers():
    whole, mixed = [], []
    for dt, child in VOUCHERS:
        for name, total, missing in frappe.db.sql(f"""select c.parent, count(*), sum(i.name is null) from `tab{child}` c
                left join tabItem i on i.name=c.item_code where c.parenttype=%(dt)s group by c.parent having sum(i.name is null) > 0""", {"dt": dt}):
            (whole if missing == total else mixed).append((dt, child, name))
    return whole, mixed


def drop_vouchers(whole):
    for dt, child, name in whole:
        for ledger, field in LEDGERS:
            if ledger == "Serial and Batch Bundle":
                delete_bundles(sql_list("select name from `tabSerial and Batch Bundle` where voucher_no=%(v)s", {"v": name}))
            elif not DRY:
                frappe.db.delete(ledger, {field: name})
        delete_docs(dt, [name])
    note("D_deleted_vouchers", [f"{dt} {name}" for dt, child, name in whole])


def strip_lines(mixed):
    stripped = []
    for dt, child, name in mixed:
        rows = frappe.db.sql("""select s.name, s.item_code, s.stock_value_difference from `tabStock Ledger Entry` s
            left join tabItem i on i.name=s.item_code where s.voucher_no=%(v)s and i.name is null""", {"v": name}, as_dict=True)
        if dt != "Stock Entry" or any(abs(r.stock_value_difference or 0) > 0.001 for r in rows):
            phase(f"E skipped {dt} {name}: valued or non-stock-entry lines need a manual fix")
            continue
        bundles = sql_list("""select b.name from `tabSerial and Batch Bundle` b left join tabItem i on i.name=b.item_code
            where b.voucher_no=%(v)s and i.name is null""", {"v": name})
        if not DRY:
            frappe.db.delete("Stock Ledger Entry", {"name": ("in", [r.name for r in rows] or [""])})
            frappe.db.sql(f"""delete c from `tab{child}` c left join tabItem i on i.name=c.item_code
                where c.parent=%(v)s and i.name is null""", {"v": name})
        delete_bundles(bundles)
        stripped.append(f"{name} ({len(rows)} ledger rows)")
    orphan_sle = sql_list("""select s.name from `tabStock Ledger Entry` s left join tabItem i on i.name=s.item_code
        where i.name is null and ifnull(s.stock_value_difference,0)=0""")
    if orphan_sle and not DRY:
        frappe.db.delete("Stock Ledger Entry", {"name": ("in", orphan_sle)})
    note("E_stripped_vouchers", stripped + [f"orphan ledger row {n}" for n in orphan_sle])


def serials_from_missing_items():
    return sql_list("""select distinct e.serial_no from `tabSerial and Batch Entry` e join `tabSerial and Batch Bundle` b on b.name=e.parent
        left join tabItem i on i.name=b.item_code where i.name is null and ifnull(e.serial_no,'')<>''
        and not exists(select 1 from `tabSerial and Batch Entry` e2 join `tabSerial and Batch Bundle` b2 on b2.name=e2.parent
                       join tabItem i2 on i2.name=b2.item_code where e2.serial_no=e.serial_no)""")


def orphan_serials(received_under_missing):
    missing_item = sql_list("select n.name from `tabSerial No` n left join tabItem i on i.name=n.item_code where i.name is null")
    never = sql_list("""select n.name from `tabSerial No` n where ifnull(n.warehouse,'')='' and n.status='Active'
        and not exists(select 1 from `tabSerial and Batch Entry` e where e.serial_no=n.name)""")
    serials = sorted(set(missing_item) | set(received_under_missing) | set(never))
    delete_docs("Serial No", note("F_deleted_serials", serials))
    units = sql_list("select t.name from `tabTracked Item` t left join tabItem i on i.name=t.item_code where i.name is null")
    units += sql_list("select t.name from `tabTracked Item` t where ifnull(t.serial_no,'')<>'' and t.serial_no in %(s)s", {"s": serials or [""]})
    delete_docs("Tracked Item", note("F_deleted_tracked_items", sorted(set(units))))


def deactivate_untracked_serials():
    names = note("G_deactivated_serials", sql_list("""select n.name from `tabSerial No` n join tabItem i on i.name=n.item_code
        where i.has_serial_no=0 and n.status='Active'"""))
    if names and not DRY:
        frappe.db.sql("update `tabSerial No` set status='Inactive', warehouse=null where name in %(n)s", {"n": names})


def consume_surplus_units():
    consumed = []
    pairs = frappe.db.sql("""select t.item_code, t.current_warehouse, count(*) units,
            (select ifnull(sum(s.actual_qty),0) from `tabStock Ledger Entry` s where s.item_code=t.item_code
             and s.warehouse=t.current_warehouse and s.is_cancelled=0) ledger
        from `tabTracked Item` t join tabItem i on i.name=t.item_code where t.current_status='In Stock'
        group by t.item_code, t.current_warehouse""", as_dict=True)
    for p in pairs:
        surplus = int(p.units - max(float(p.ledger), 0))
        if surplus <= 0:
            continue
        names = sql_list("""select name from `tabTracked Item` where item_code=%(i)s and current_warehouse=%(w)s and current_status='In Stock'
            order by creation asc, name asc limit %(n)s""", {"i": p.item_code, "w": p.current_warehouse, "n": surplus})
        consumed += names
        if not DRY:
            frappe.db.sql("update `tabTracked Item` set current_status='Consumed' where name in %(n)s", {"n": names})
    note("H_consumed_units", consumed)


def housekeeping(company):
    bps = sql_list("select name from `tabBarcode Printing` where docstatus=0 and ifnull(company,'')<>%(c)s", {"c": company})
    delete_docs("Barcode Printing", note("I_deleted_barcode_printing", bps))
    logs = note("I_cleared_error_logs", sql_list("select name from `tabError Log`"))
    if logs and not DRY:
        frappe.db.delete("Error Log")


def named_drafts():
    names = []
    for dt, name in DRAFTS:
        if frappe.db.get_value(dt, name, "docstatus") == 0:
            if dt == "Work Order":
                delete_docs("Job Card", sql_list("select name from `tabJob Card` where work_order=%(w)s", {"w": name}))
            delete_docs(dt, [name])
            names.append(f"{dt} {name}")
    note("K_deleted_drafts", names)


def run(company, dry=False):
    global DRY
    DRY = dry
    archive_customers()
    archive_items()
    orphan_orders()
    received = serials_from_missing_items()
    whole, mixed = missing_item_vouchers()
    drop_vouchers(whole)
    strip_lines(mixed)
    orphan_serials(received)
    deactivate_untracked_serials()
    consume_surplus_units()
    housekeeping(company)
    named_drafts()
    return LOG


def main():
    import yaml
    S = yaml.safe_load(open(sys.argv[1]))
    frappe.init(site=os.environ.get("FRAPPE_SITE", "frontend"), sites_path=".")
    frappe.connect()
    frappe.set_user("Administrator")
    try:
        run(S["company"]["name"], "--dry-run" in sys.argv)
        if "--dry-run" in sys.argv:
            frappe.db.rollback()
        else:
            frappe.db.commit()
    except Exception:
        frappe.db.rollback()
        raise
    finally:
        open("demo_cleanup_log.json", "w").write(json.dumps(LOG, indent=1, default=str))
        frappe.destroy()


if __name__ == "__main__":
    main()
