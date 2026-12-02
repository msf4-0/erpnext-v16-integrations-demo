"""Read-only data audit of the demo site: counts per doctype and company, Shopify-imported records, old-demo leftovers,
orphaned ledger rows, serial/ledger mismatches and Go-Kart vs power-tool mixing. Every check prints its count and up to
20 names; the full result goes to data_audit.json. Re-run after demo_cleanup.py to verify.

Runs inside the bench: FRAPPE_SITE=frontend ../env/bin/python data_audit.py [out.json]
"""
import json
import os
import sys

import frappe

GOKART_ITEMS = ["GO-KART", "FRM-001", "SEAT-001", "WHL-001", "STR-001"]
POWER_TOOL_OPS = ["Hi-Pot & Function Test", "Motor Run Test", "Injection Moulding", "Grip Overmoulding", "Stator Winding",
                  "Armature Winding", "Varnish Impregnation"]
DOCTYPES = ["Customer", "Supplier", "Item", "Item Group", "BOM", "Workstation", "Operation", "Work Order", "Job Card",
            "Material Request", "Stock Entry", "Purchase Order", "Purchase Receipt", "Sales Order", "Delivery Note",
            "Sales Invoice", "Production Plan", "Serial No", "Batch", "Item Barcode", "Tracked Item",
            "Serial and Batch Bundle", "Barcode Printing", "Error Log", "MES Assembly Workflow", "MES Recipe",
            "MES Material Scan", "MES Defect Report", "MES Machine Issue", "MES Workflow Binding", "MES Batch Genealogy",
            "Virtual Work Order"]
OUT = {"counts": {}, "by_company": {}, "checks": {}}


def q(sql, values=None):
    return frappe.db.sql(sql, values or {}, as_dict=True)


def check(key, label, rows, field="name"):
    names = [r[field] if isinstance(r, dict) else r for r in rows]
    OUT["checks"][key] = {"label": label, "count": len(names), "names": names}
    shown = ", ".join(str(n) for n in names[:20]) + (" ..." if len(names) > 20 else "")
    print(f"{len(names):>5}  {key}: {label}" + (f"\n       {shown}" if names else ""), flush=True)


def counts():
    for dt in DOCTYPES:
        if not frappe.db.exists("DocType", dt):
            continue
        OUT["counts"][dt] = frappe.db.count(dt)
        if frappe.get_meta(dt).has_field("company"):
            OUT["by_company"][dt] = {r.company or "-": r.n for r in q(f"select company, count(*) n from `tab{dt}` group by company")}
    for dt, n in OUT["counts"].items():
        extra = OUT["by_company"].get(dt)
        print(f"{n:>5}  {dt}" + (f"  {extra}" if extra else ""))


def shopify():
    check("shopify_customers", "customers imported from Shopify (shopify_customer_id set)",
          q("select name from tabCustomer where ifnull(shopify_customer_id,'')<>'' order by name"))
    check("shopify_customers_active", "Shopify customers still enabled",
          q("select name from tabCustomer where ifnull(shopify_customer_id,'')<>'' and disabled=0 order by name"))
    check("shopify_placeholder_customers", "placeholder 'Shopify Customer - N' guest records",
          q("select name from tabCustomer where customer_name like 'shopify customer%%' order by name"))
    check("shopify_customers_with_docs", "Shopify customers referenced by any SO/DN/SI/Quotation",
          q("""select c.name from tabCustomer c where ifnull(c.shopify_customer_id,'')<>'' and (
                 exists(select 1 from `tabSales Order` x where x.customer=c.name) or
                 exists(select 1 from `tabDelivery Note` x where x.customer=c.name) or
                 exists(select 1 from `tabSales Invoice` x where x.customer=c.name) or
                 exists(select 1 from `tabQuotation` x where x.party_name=c.name))"""))
    check("shopify_sales_orders", "Sales Orders imported from Shopify", q("select name from `tabSales Order` where ifnull(shopify_order_id,'')<>''"))
    check("shopify_store_items", "store-only items (group Products, no BOM/ledger/SO use, not Go-Kart)",
          q("""select i.name from tabItem i where i.item_group='Products' and i.name not in %(gk)s
                 and not exists(select 1 from `tabStock Ledger Entry` s where s.item_code=i.name)
                 and not exists(select 1 from `tabBOM Item` b where b.item_code=i.name)
                 and not exists(select 1 from tabBOM b where b.item=i.name)
                 and not exists(select 1 from `tabSales Order Item` s where s.item_code=i.name) order by i.name""", {"gk": GOKART_ITEMS}))
    check("shopify_store_items_active", "store-only items still enabled",
          q("""select i.name from tabItem i where i.item_group='Products' and i.disabled=0 and i.name not in %(gk)s
                 and not exists(select 1 from `tabStock Ledger Entry` s where s.item_code=i.name)
                 and not exists(select 1 from `tabBOM Item` b where b.item_code=i.name)
                 and not exists(select 1 from tabBOM b where b.item=i.name)""", {"gk": GOKART_ITEMS}))
    check("shared_shopify_product_id", "items sharing one shopify_product_id with another item",
          q("""select name from tabItem where ifnull(shopify_product_id,'')<>'' and shopify_product_id in
                 (select shopify_product_id from tabItem where ifnull(shopify_product_id,'')<>'' group by shopify_product_id having count(*)>1)
                 order by shopify_product_id, name"""))
    check("shopify_error_logs", "Error Log rows from Shopify sync", q("select name from `tabError Log` where method like '%%hopify%%'"))
    check("error_logs", "Error Log rows (all)", q("select name from `tabError Log`"))


def leftovers():
    check("orphan_work_orders", "Work Orders whose production item no longer exists",
          q("select w.name from `tabWork Order` w left join tabItem i on i.name=w.production_item where i.name is null order by w.name"))
    check("orphan_job_cards", "Job Cards whose Work Order is cancelled or missing",
          q("""select j.name from `tabJob Card` j left join `tabWork Order` w on w.name=j.work_order
                 where w.name is null or w.docstatus=2 order by j.name"""))
    check("orphan_virtual_wo", "Virtual Work Orders for missing items",
          q("select v.name from `tabVirtual Work Order` v left join tabItem i on i.name=v.production_item where i.name is null"))
    check("orphan_sle", "Stock Ledger rows for items that no longer exist",
          q("""select concat(s.voucher_no,' ',s.item_code) name from `tabStock Ledger Entry` s left join tabItem i on i.name=s.item_code
                 where i.name is null order by s.voucher_no"""))
    for dt, child in (("Stock Entry", "Stock Entry Detail"), ("Delivery Note", "Delivery Note Item"), ("Sales Invoice", "Sales Invoice Item"),
                      ("Purchase Receipt", "Purchase Receipt Item"), ("Purchase Order", "Purchase Order Item"),
                      ("Material Request", "Material Request Item"), ("Sales Order", "Sales Order Item")):
        check(f"orphan_lines_{frappe.scrub(dt)}", f"{dt} documents with lines for missing items",
              q(f"""select distinct c.parent name from `tab{child}` c left join tabItem i on i.name=c.item_code
                     where i.name is null and c.parenttype=%(dt)s order by c.parent""", {"dt": dt}))
    check("orphan_tracked_items", "Tracked Items whose item no longer exists",
          q("select t.name from `tabTracked Item` t left join tabItem i on i.name=t.item_code where i.name is null order by t.name"))
    check("orphan_serials", "Serial Nos whose item no longer exists",
          q("select n.name from `tabSerial No` n left join tabItem i on i.name=n.item_code where i.name is null"))
    check("serials_from_missing_item", "Serial Nos received under an item code that no longer exists",
          q("""select distinct e.serial_no name from `tabSerial and Batch Entry` e join `tabSerial and Batch Bundle` b on b.name=e.parent
                 left join tabItem i on i.name=b.item_code where i.name is null and ifnull(e.serial_no,'')<>'' order by 1"""))
    check("serials_no_warehouse_no_bundle", "Active Serial Nos with no warehouse and no ledger bundle",
          q("""select n.name from `tabSerial No` n where ifnull(n.warehouse,'')='' and n.status='Active'
                 and not exists(select 1 from `tabSerial and Batch Entry` e where e.serial_no=n.name) order by n.name"""))
    check("serials_on_untracked_items", "Active Serial Nos for items without has_serial_no",
          q("""select n.name from `tabSerial No` n join tabItem i on i.name=n.item_code
                 where i.has_serial_no=0 and n.status='Active' and ifnull(n.warehouse,'')<>'' order by n.name"""))
    rows = q("""select n.item_code, n.warehouse, count(*) serials,
                  (select ifnull(sum(s.actual_qty),0) from `tabStock Ledger Entry` s where s.item_code=n.item_code
                     and s.warehouse=n.warehouse and s.is_cancelled=0) ledger
                from `tabSerial No` n join tabItem i on i.name=n.item_code
                where i.has_serial_no=1 and ifnull(n.warehouse,'')<>'' and n.status='Active' group by 1,2""")
    check("serial_ledger_mismatch", "serialised item/warehouse pairs where Active serials != ledger qty",
          [f"{r.item_code}@{r.warehouse}: {r.serials} serials vs {float(r.ledger):g} ledger" for r in rows if abs(r.serials - float(r.ledger)) > 0.001])
    rows = q("""select t.item_code, t.current_warehouse, count(*) units, (select ifnull(sum(s.actual_qty),0) from `tabStock Ledger Entry` s
                  where s.item_code=t.item_code and s.warehouse=t.current_warehouse and s.is_cancelled=0) ledger
                from `tabTracked Item` t join tabItem i on i.name=t.item_code where t.current_status='In Stock' group by 1,2""")
    check("tracked_ledger_mismatch", "Tracked Item 'In Stock' counts that differ from the ledger",
          [f"{r.item_code}@{r.current_warehouse}: {r.units} units vs {float(r.ledger):g} ledger" for r in rows if abs(r.units - float(r.ledger)) > 0.001])
    check("bin_ledger_mismatch", "Bins whose actual_qty differs from the ledger",
          [f"{r.item_code}@{r.warehouse}" for r in q("""select b.item_code, b.warehouse, b.actual_qty,
               (select ifnull(sum(s.actual_qty),0) from `tabStock Ledger Entry` s where s.item_code=b.item_code and s.warehouse=b.warehouse and s.is_cancelled=0) sle
               from tabBin b having abs(actual_qty - sle) > 0.001""")])
    check("old_barcode_printing", "Barcode Printing drafts with no items",
          q("""select b.name from `tabBarcode Printing` b where b.docstatus=0 and not exists
                 (select 1 from `tabBarcode Generator Items` g where g.parent=b.name) order by b.name"""))
    check("unused_test_items", "items with no BOM, ledger, SO, PO or MR use outside Products (test-generated)",
          q("""select i.name from tabItem i where i.item_group<>'Products' and i.disabled=0
                 and not exists(select 1 from `tabStock Ledger Entry` s where s.item_code=i.name)
                 and not exists(select 1 from `tabBOM Item` b where b.item_code=i.name)
                 and not exists(select 1 from tabBOM b where b.item=i.name)
                 and not exists(select 1 from `tabPurchase Order Item` p where p.item_code=i.name)
                 and not exists(select 1 from `tabMaterial Request Item` p where p.item_code=i.name)"""))
    check("draft_transactions", "draft (docstatus 0) transactions",
          [f"{dt}: {n}" for dt in ("Sales Order", "Purchase Order", "Purchase Receipt", "Material Request", "Work Order", "Stock Entry", "Delivery Note")
           for n in frappe.get_all(dt, filters={"docstatus": 0}, pluck="name")])


def mixing():
    check("gokart_boms", "Go-Kart BOMs (all companies)",
          q("select concat(name,' [',company,']',if(is_active,'',' inactive')) name from tabBOM where item='GO-KART' order by name"))
    check("gokart_on_power_tool_ops", "active Go-Kart BOMs routed through power-tool operations",
          q("""select distinct o.parent name from `tabBOM Operation` o join tabBOM b on b.name=o.parent where b.item='GO-KART'
                 and b.is_active=1 and b.docstatus=1 and o.operation in %(ops)s""",
            {"ops": POWER_TOOL_OPS}))
    check("gokart_job_cards_on_tool_stations", "open Go-Kart Job Cards at power-tool stations (P1-TST/IMM/WND/OVN/MAS)",
          q("""select j.name from `tabJob Card` j join `tabWork Order` w on w.name=j.work_order where w.production_item='GO-KART'
                 and j.docstatus=0 and j.workstation regexp '^P1-(TST|IMM|WND|OVN|MAS)'"""))
    check("gokart_cell", "dedicated Go-Kart workstations (P1-GKA-*)", q("select name from tabWorkstation where name like 'P1-GKA-%%'"))
    check("power_tool_boms_with_gokart_parts", "power-tool BOMs containing Go-Kart parts",
          q("select distinct b.parent name from `tabBOM Item` b join tabBOM m on m.name=b.parent where m.item<>'GO-KART' and b.item_code in %(gk)s",
            {"gk": GOKART_ITEMS}))
    check("open_work_orders", "open Work Orders by product",
          [f"{r.name} {r.production_item} [{r.company}] {r.status}" for r in q("""select name, production_item, company, status from `tabWork Order`
               where docstatus<2 and status not in ('Completed','Closed','Cancelled') order by name""")])


def main():
    frappe.init(site=os.environ.get("FRAPPE_SITE", "frontend"), sites_path=".")
    frappe.connect()
    try:
        print("== counts")
        counts()
        print("== shopify")
        shopify()
        print("== leftovers and consistency")
        leftovers()
        print("== go-kart vs power tools")
        mixing()
    finally:
        open(sys.argv[1] if len(sys.argv) > 1 else "data_audit.json", "w").write(json.dumps(OUT, indent=1, default=str))
        frappe.destroy()


if __name__ == "__main__":
    main()
