"""Software scan tests for the MES barcode / serial / batch flow. Runs the deployed mes_* API server scripts as the
appsmith-mes API user, exactly as /api/method/<name> would, but every scenario is rolled back: nothing is written.

Runs inside the bench: FRAPPE_SITE=frontend ../env/bin/python test_scan_matrix.py [out.json]
"""
import json
import os
import sys

import frappe

frappe.init(site=os.environ.get("FRAPPE_SITE", "frontend"), sites_path=".")
frappe.connect()

from frappe.core.doctype.server_script.server_script import execute_api_server_script

API_USER = "appsmith-mes@local.test"
OPERATOR = os.environ.get("MES_OPERATOR", "op1@local.test")
SUPERVISOR = os.environ.get("MES_SUPERVISOR", "sup1@local.test")
EMPLOYEE = os.environ.get("MES_EMPLOYEE", "HR-EMP-00010")
GOKART_WO = "MFG-WO-2026-00235"
DRILL_WO = "MFG-WO-2026-00203"
PLAIN_WO = "MFG-WO-2026-00205"
RESULTS = []
STATE = {"commits": 0}

real_rollback = frappe.db.rollback


def guarded_rollback(save_point=None, chain=False):
    if save_point:
        return real_rollback(save_point=save_point)
    return None


def refuse_commit(*args, **kwargs):
    STATE["commits"] += 1
    raise Exception("commit attempted inside the rolled-back test")


def job_cards(wo):
    return frappe.get_all("Job Card", filters={"work_order": wo, "docstatus": 0}, pluck="name", order_by="sequence_id asc, name asc")


def call(method, **args):
    args.setdefault("operator", OPERATOR)
    args.setdefault("employee", EMPLOYEE)
    script = frappe.get_doc("Server Script", {"api_method": method, "disabled": 0})
    frappe.set_user(API_USER)
    frappe.local.form_dict = frappe._dict(args)
    frappe.local.response = frappe._dict({"docs": []})
    frappe.local.message_log = []
    frappe.db.savepoint("mes_call")
    try:
        execute_api_server_script(script)
        return True, frappe.local.response.get("message")
    except Exception as e:
        real_rollback(save_point="mes_call")
        return False, "%s: %s" % (type(e).__name__, frappe.utils.strip_html(str(e))[:400])
    finally:
        frappe.set_user("Administrator")


def check(scenario, step, ok, msg, expect, detail=None):
    passed = bool(expect(ok, msg))
    RESULTS.append({"scenario": scenario, "step": step, "pass": passed, "ok": ok,
                    "result": msg if not isinstance(msg, dict) else {k: msg.get(k) for k in
                                                                     ("result", "reason", "item_code", "unit_id", "serial_no", "batch_no", "qty", "message",
                                                                      "stock_entry", "scans_needed", "batch_scans_needed", "serials", "batches", "output_batch",
                                                                      "genealogy", "status", "blocking", "consumed_units") if k in msg},
                    "detail": detail})
    print("%s  %-10s %s" % ("PASS" if passed else "FAIL", scenario, step))
    return msg


def scan(scenario, step, jc, value, expect, **extra):
    ok, msg = call("mes_sf_scan", job_card=jc, value=value, **extra)
    return check(scenario, step, ok, msg, expect)


def valid(kind=None):
    return lambda ok, m: ok and m.get("result") == "Valid" and (kind is None or kind in (m.get("reason") or ""))


def invalid(text):
    return lambda ok, m: ok and m.get("result") == "Invalid" and text.lower() in (m.get("reason") or "").lower()


def refused(text):
    return lambda ok, m: (not ok and text.lower() in str(m).lower()) or (ok and text.lower() in json.dumps(m, default=str).lower() and not m.get("stock_entry"))


def scenario(fn):
    frappe.db.rollback = guarded_rollback
    frappe.db.commit = refuse_commit
    try:
        fn()
    except Exception as e:
        RESULTS.append({"scenario": fn.__name__, "step": "crashed", "pass": False, "ok": False, "result": "%s: %s" % (type(e).__name__, e)})
        print("FAIL  %s crashed: %s" % (fn.__name__, e))
    finally:
        real_rollback()
        frappe.db.rollback = real_rollback
        del frappe.db.commit


def unit_rows(wo, item):
    return frappe.db.sql("""select s.unit_id, s.serial_no from `tabMES Material Scan` s where s.work_order=%s and s.item_code=%s
        and s.result='Valid' order by s.creation""", (wo, item), as_dict=True)


def gokart_resolution():
    jc = job_cards(GOKART_WO)[0]
    sc = "G-resolve"
    m = scan(sc, "steering unit serial barcode STR-00850", jc, "STR-00850", valid("tracked unit"))
    check(sc, "scan answer names item, serial and warehouse", True, m, lambda o, r: r.get("item_code") == "STR-001" and r.get("serial_no") == "STR-00850"
          and r.get("warehouse") == "P1 Stores - VPT" and r.get("unit_id") == "STR-001-0017")
    scan(sc, "same unit again -> duplicate", jc, "STR-00850", invalid("Duplicate scan"))
    scan(sc, "same unit by its old 8-digit label 00000850 -> duplicate", jc, "00000850", invalid("Duplicate scan"))
    scan(sc, "steering by tracking ID STR-001-0018", jc, "STR-001-0018", valid("tracked unit"))
    scan(sc, "steering by QR URL with tracking_id", jc, "http://localhost:8000/tracked_item_lookup?tracking_id=STR-001-0019", valid("tracked unit"))
    scan(sc, "4th steering wheel -> over requirement", jc, "STR-00849", invalid("exceeds requirement"))
    scan(sc, "wheel by old 8-digit label 00000873 -> resolves to WHL-00873", jc, "00000873", lambda o, r: valid("tracked unit")(o, r) and r.get("serial_no") == "WHL-00873")
    scan(sc, "SHRDC steering unit 00000044 -> wrong location", jc, "00000044", invalid("Wrong location"))
    scan(sc, "consumed wheel unit 00000021 -> refused", jc, "00000021", lambda ok, m: ok and m.get("result") == "Invalid")
    scan(sc, "frame ERPNext serial FRM-001-0075", jc, "FRM-001-0075", valid("serial number"))
    scan(sc, "seat ERPNext serial SEAT-001-0007", jc, "SEAT-001-0007", valid("serial number"))
    scan(sc, "spare seat serial SEAT-001-0002 (name shared with an SHRDC tracked unit)", jc, "SEAT-001-0002", valid("serial number"))
    scan(sc, "SHRDC frame serial FRM-001-0004 -> wrong location", jc, "FRM-001-0004", invalid("Wrong location"))
    scan(sc, "item code WHL-001 for a per-unit item -> refused", jc, "WHL-001", invalid("tracked per unit"))
    scan(sc, "drill motor unit MOT-00834 -> incorrect item", jc, "MOT-00834", invalid("Incorrect item"))
    scan(sc, "batch label 00000839 -> incorrect item", jc, "00000839", invalid("Incorrect item"))
    scan(sc, "unknown 99999999", jc, "99999999", invalid("Unknown barcode"))
    scan(sc, "item code for a component not on the BOM (GO-KART)", jc, "GO-KART", invalid("Incorrect item"))


def gokart_issue_unscanned():
    jc = job_cards(GOKART_WO)[0]
    ok, msg = call("mes_sf_issue", job_card=jc)
    check("G-issue0", "issue before scanning serial-numbered frame/seat -> refused", ok, msg, refused("scan"),
          detail={"serials_moved": msg.get("serials") if isinstance(msg, dict) else None})


def gokart_full_run():
    jcs = job_cards(GOKART_WO)
    jc = jcs[0]
    sc = "G-run"
    for v in ("FRM-001-0075", "FRM-001-0076", "FRM-001-0077", "SEAT-001-0007", "SEAT-001-0008", "SEAT-001-0009"):
        scan(sc, "pre-issue serial %s" % v, jc, v, valid("serial number"))
    ok, msg = call("mes_sf_issue", job_card=jc)
    moved = []
    if ok and msg.get("stock_entry"):
        moved = frappe.db.sql("""select d.item_code, b.serial_no from `tabStock Entry Detail` d
            join `tabSerial and Batch Entry` b on b.parent = d.serial_and_batch_bundle where d.parent=%s and coalesce(b.serial_no,'')!=''
            order by b.serial_no""", msg["stock_entry"], as_dict=True)
    want = ["FRM-001-0075", "FRM-001-0076", "FRM-001-0077", "SEAT-001-0007", "SEAT-001-0008", "SEAT-001-0009"]
    check(sc, "issue moves exactly the scanned serials", ok, msg, lambda o, m: o and bool(m.get("stock_entry")) and sorted(r.serial_no for r in moved) == want,
          detail={"moved": [r.serial_no for r in moved]})
    for v in ("STR-00850", "STR-00851", "STR-00852") + tuple("WHL-%05d" % n for n in range(873, 885)):
        scan(sc, "build scan unit %s" % v, jc, v, valid("tracked unit"))
    for j in jcs:
        ok, msg = call("mes_sf_progress", job_card=j, action="start")
        check(sc, "start %s" % j, ok, msg, lambda o, m: o and m.get("ok"))
        ok, msg = call("mes_sf_progress", job_card=j, action="complete", qty=3)
        check(sc, "complete %s with 3" % j, ok, msg, lambda o, m: o and m.get("ok") and m.get("docstatus") == 1)
    ok, msg = call("mes_work_order_action", operator=SUPERVISOR, work_order=GOKART_WO, action="finish", qty=3)
    se = msg.get("stock_entry") if ok and isinstance(msg, dict) else None
    consumed = []
    if se:
        consumed = frappe.db.sql("""select b.serial_no from `tabStock Entry Detail` d join `tabSerial and Batch Entry` b
            on b.parent = d.serial_and_batch_bundle where d.parent=%s and coalesce(d.s_warehouse,'')!='' and coalesce(b.serial_no,'')!=''
            order by b.serial_no""", se, as_dict=True)
    check(sc, "finish consumes the scanned frame/seat serials", ok, msg, lambda o, m: o and se and sorted(r.serial_no for r in consumed) == want,
          detail={"consumed": [r.serial_no for r in consumed]})
    units = [r.unit_id for r in unit_rows(GOKART_WO, "STR-001") + unit_rows(GOKART_WO, "WHL-001")]
    states = frappe.get_all("Tracked Item", filters={"name": ["in", units]}, fields=["name", "current_status", "current_warehouse"])
    check(sc, "scanned steering/wheel units are Consumed in item_tracking after finish", True, {"result": "states"},
          lambda o, m: len(states) == 15 and all(s.current_status == "Consumed" for s in states),
          detail={"not_consumed": [s for s in states if s.current_status != "Consumed"]})
    fg = frappe.get_all("Serial No", filters={"item_code": "GO-KART", "warehouse": ["like", "%VPT"]}, pluck="name")
    check(sc, "finished GO-KART serials created in a P1 warehouse", True, {"result": "fg"}, lambda o, m: len(fg) >= 3, detail={"serials": fg})


def drill_batch_run():
    jcs = job_cards(DRILL_WO)
    jc = jcs[0]
    sc = "D-batch"
    scan(sc, "item code RM-BOX-S-B for a batch item -> refused", jc, "RM-BOX-S-B", invalid("tracked by batch"))
    scan(sc, "batch label without quantity -> refused", jc, "00000839", invalid("Enter the quantity"))
    ok, msg = call("mes_sf_issue", job_card=jc)
    check(sc, "issue before batch scans -> refused", ok, msg, refused("batch"))
    scan(sc, "batch label 00000839 qty_mode remaining", jc, "00000839", lambda o, m: valid("batch")(o, m) and m.get("qty") == 5, qty_mode="remaining")
    scan(sc, "same batch again -> already fully verified", jc, "00000839", invalid("fully verified"), qty_mode="remaining")
    scan(sc, "batch 00000840 with qty 6 -> over requirement", jc, "00000840", invalid("exceeds requirement"), qty=6)
    scan(sc, "batch 00000840 with qty 2.5 -> whole number", jc, "00000840", invalid("whole"), qty=2.5)
    for b in ("00000840", "00000841", "00000842", "00000843", "00000844"):
        scan(sc, "batch label %s" % b, jc, b, valid("batch"), qty_mode="remaining")
    ok, msg = call("mes_sf_issue", job_card=jc)
    rows = []
    if ok and msg.get("stock_entry"):
        rows = frappe.db.sql("""select d.item_code, coalesce(nullif(d.batch_no,''), b.batch_no) batch_no, d.qty from `tabStock Entry Detail` d
            left join `tabSerial and Batch Entry` b on b.parent = d.serial_and_batch_bundle where d.parent=%s and d.item_code like '%%-B'""",
                             msg["stock_entry"], as_dict=True)
    check(sc, "issue takes exactly the scanned batches", ok, msg, lambda o, m: o and len(rows) == 6 and all(r.batch_no and r.batch_no.startswith("000008") for r in rows),
          detail={"rows": rows})
    for item, prefix, start in (("SA-MOT-S", "MOT", 834), ("SA-HSG-DRL", "HSG", 794), ("SA-HARN-S", "HARN", 774), ("SA-GBX-DRL", "GBX", 744)):
        for n in range(start, start + 5):
            scan(sc, "unit %s-%05d (%s)" % (prefix, n, item), jc, "%s-%05d" % (prefix, n), valid("tracked unit"))
    for j in jcs:
        ok, msg = call("mes_sf_progress", job_card=j, action="start")
        check(sc, "start %s" % j, ok, msg, lambda o, m: o and m.get("ok"))
        ok, msg = call("mes_sf_progress", job_card=j, action="complete", qty=5)
        check(sc, "complete %s with 5" % j, ok, msg, lambda o, m: o and m.get("ok") and m.get("docstatus") == 1)
    ok, msg = call("mes_work_order_action", operator=SUPERVISOR, work_order=DRILL_WO, action="finish", qty=5)
    out = msg.get("output_batch") if ok and isinstance(msg, dict) else None
    check(sc, "finish makes a B-YYMM-NNN output batch with genealogy", ok, msg,
          lambda o, m: o and out and out.startswith("B-" + frappe.utils.nowdate()[2:7].replace("-", "") + "-") and len(out) == 10
          and bool(m.get("genealogy")) and len(m.get("batches") or []) == 6)
    units = [r.unit_id for r in frappe.db.sql("""select unit_id from `tabMES Material Scan` where work_order=%s and result='Valid'
        and coalesce(unit_id,'')!=''""", DRILL_WO, as_dict=True)]
    states = frappe.get_all("Tracked Item", filters={"name": ["in", units]}, fields=["name", "current_status"])
    check(sc, "scanned sub-assembly units are Consumed in item_tracking after finish", True, {"result": "states"},
          lambda o, m: len(states) == 20 and all(s.current_status == "Consumed" for s in states),
          detail={"not_consumed": [s.name for s in states if s.current_status != "Consumed"]})
    if out:
        ok, msg = call("mes_sf_scan", job_card=job_cards(GOKART_WO)[0], value=out)
        check(sc, "new output batch number resolves as a batch", ok, msg, lambda o, m: o and m.get("batch_no") == out)


def numbering():
    sc = "N-format"
    from item_tracking.item_tracking.doctype.tracked_item.tracked_item import next_batch_number, serial_prefix
    unit = frappe.get_doc({"doctype": "Tracked Item", "item_code": "WHL-001", "current_warehouse": "P1 Stores - VPT", "current_status": "In Stock"}).insert(ignore_permissions=True)
    check(sc, "new tracked unit gets serial = barcode = WHL-#####", True, {"result": unit.serial_no}, lambda o, m: unit.serial_no == unit.barcode
          and unit.serial_no.startswith("WHL-") and len(unit.serial_no) == 9 and unit.serial_no[4:].isdigit(), detail={"serial": unit.serial_no, "barcode": unit.barcode})
    b = frappe.get_doc({"doctype": "Batch", "item": "RM-BOX-S-B"}).insert(ignore_permissions=True)
    check(sc, "auto-named batch is B-YYMM-NNN, never a serial shape", True, {"result": b.name}, lambda o, m: b.name.startswith("B-") and len(b.name) == 10,
          detail={"batch": b.name})
    check(sc, "serial prefixes", True, {"result": "prefix"}, lambda o, m: [serial_prefix(c) for c in ("SA-MOT-S", "FG-DRL-800", "SHR-DRL")] == ["MOT", "DRL", "DRL"])
    rec = frappe.get_doc({"doctype": "Stock Entry", "stock_entry_type": "Material Receipt", "company": "Voltra Power Tools Sdn Bhd",
                          "items": [{"item_code": "FRM-001", "qty": 1, "t_warehouse": "P1 Stores - VPT", "basic_rate": 100, "allow_zero_valuation_rate": 1}]})
    before = frappe.db.count("Tracked Item", {"item_code": "FRM-001"})
    rec.insert(ignore_permissions=True)
    rec.submit()
    check(sc, "receipt of an ERPNext-serial item creates no duplicate tracked unit", True, {"result": "frm"},
          lambda o, m: frappe.db.count("Tracked Item", {"item_code": "FRM-001"}) == before)
    jc = job_cards(GOKART_WO)[0]
    scan(sc, "new unit scanned by its serial resolves", jc, unit.serial_no, lambda o, r: valid("tracked unit")(o, r) and r.get("unit_id") == unit.name)


def wrong_version():
    jc = job_cards(PLAIN_WO)[0]
    scan("W-version", "batch label of RM-MANUAL-B on a plain FG-RH-800 order", jc, "00000842", invalid("Wrong version"))
    scan("W-version", "plain item code RM-MANUAL accepted with quantity", jc, "RM-MANUAL", valid("item code"), qty=1)
    scan("W-version", "plain item code with a fraction -> whole number", jc, "RM-MANUAL", invalid("whole"), qty=1.5)
    scan("W-version", "plain item code without quantity -> refused", jc, "RM-MANUAL", invalid("Enter the quantity"))
    scan("W-version", "drill-only batch item RM-CHUCK-13-B -> incorrect item", jc, "00000840", invalid("Incorrect item"))


def item_barcode():
    jc = job_cards(PLAIN_WO)[0]
    code = "9555000000017"
    frappe.get_doc({"doctype": "Item Barcode", "parent": "RM-MANUAL", "parenttype": "Item", "parentfield": "barcodes",
                    "barcode": code, "barcode_type": "EAN", "idx": 99}).db_insert()
    scan("B-barcode", "supplier EAN %s from Item Barcode" % code, jc, code, lambda o, m: valid("item barcode")(o, m) and m.get("item_code") == "RM-MANUAL", qty=1)


def auth_checks():
    jc = job_cards(GOKART_WO)[0]
    ok, msg = call("mes_sf_scan", job_card=jc, value="STR-00850", employee="")
    check("A-auth", "scan without ID badge -> refused", ok, msg, lambda o, m: not o and "badge" in str(m))
    ok, msg = call("mes_sf_scan", job_card=jc, value="STR-00850", operator="nobody@nowhere.test")
    check("A-auth", "unknown operator -> refused", ok, msg, lambda o, m: not o and "not an active" in str(m))
    ok, msg = call("mes_sf_scan", job_card=jc, value="STR-00850", employee="HR-EMP-99999")
    check("A-auth", "unknown badge -> refused", ok, msg, lambda o, m: not o and "not an employee" in str(m))


for fn in (auth_checks, numbering, gokart_resolution, gokart_issue_unscanned, gokart_full_run, drill_batch_run, wrong_version, item_barcode):
    scenario(fn)

leaks = frappe.db.sql("select count(*) from `tabMES Material Scan`")[0][0]
summary = {"passed": sum(1 for r in RESULTS if r["pass"]), "failed": sum(1 for r in RESULTS if not r["pass"]),
           "commit_attempts": STATE["commits"], "mes_scans_left_in_db": leaks}
print(json.dumps(summary))
if len(sys.argv) > 1:
    with open(sys.argv[1], "w") as fh:
        json.dump({"summary": summary, "results": RESULTS}, fh, indent=1, default=str)
frappe.destroy()
