# -*- coding: utf-8 -*-
from __future__ import unicode_literals

import frappe
from frappe.model.document import Document
from frappe.utils import cstr, get_url


class TrackedItem(Document):
    """One physical unit. Identity is `tracking_id`; barcode and QR both encode it."""

    def before_insert(self):
        # Runs BEFORE frappe sets the name from autoname "field:tracking_id".
        if not self.tracking_id:
            self.tracking_id = _next_tracking_id(self.item_code)
        if frappe.db.exists("Tracked Item", self.tracking_id):
            frappe.throw("Tracking ID {0} already exists".format(self.tracking_id))
        self.barcode = barcode_value(self.serial_no, self.tracking_id)

    def validate(self):
        self.item_name = frappe.db.get_value("Item", self.item_code, "item_name")
        if not self.tracking_id:
            self.tracking_id = _next_tracking_id(self.item_code)
        if not self.serial_no:
            self.serial_no = _next_serial_no(self.item_code)
        self.barcode = barcode_value(self.serial_no, self.tracking_id)
        self.qr_code = _tracked_item_qr_url(self.tracking_id)
        self._sync_item_media()


    def _sync_item_media(self):
        """Copy the Item's barcode and a rendered Item QR onto this unit.

        The desk shows both next to the unit QR ('Item QR' / 'Item Barcode'),
        so a scan of either the unit label or the item label resolves the same
        thing. Values are cached per Item: the QR file is rendered once and all
        units of that Item share it.
        """
        if not self.item_code:
            return
        # ERPNext keeps item barcodes in the `Item Barcode` child table, not as
        # an Item column. Fall back to the item code so the label is never blank.
        barcode = frappe.db.get_value(
            "Item Barcode", {"parent": self.item_code, "parenttype": "Item"}, "barcode"
        )
        self.item_barcode = cstr(barcode or self.item_code)
        if self.item_qr_image and self.get_doc_before_save() and \
                self.get_doc_before_save().item_code == self.item_code:
            return
        try:
            from item_tracking.item_tracking.doctype.tracked_item.raster import render_qr
            self.item_qr_image = render_qr(cstr(self.item_code))
        except Exception:
            frappe.log_error(frappe.get_traceback(), "Tracked Item: item QR render failed")


def _next_tracking_id(item_code):
    base = "%s-" % cstr(item_code).strip()
    idx = 1
    while True:
        candidate = "%s%04d" % (base, idx)
        if not frappe.db.exists("Tracked Item", candidate):
            return candidate
        idx += 1


NUMBER_SERIES = "MES-NUM-"
NUMBER_DIGITS = 8
SERIAL_DIGITS = 5
BATCH_DIGITS = 3
PREFIX_LEN = 4
GROUP_PREFIXES = ("SA", "FG", "RM", "SHR")
NUMBER_ROLES = ("System Manager", "Stock Manager", "Manufacturing Manager")


def _number_floor():
    floor = 0
    row = frappe.db.sql(
        "SELECT serial_no FROM `tabTracked Item` WHERE serial_no REGEXP '^SN-[0-9]+$' "
        "ORDER BY LENGTH(serial_no) DESC, serial_no DESC LIMIT 1"
    )
    if row and row[0][0]:
        floor = int(cstr(row[0][0])[3:])
    row = frappe.db.sql(
        "SELECT name FROM `tabBatch` WHERE name REGEXP '^[0-9]{%d}$' ORDER BY name DESC LIMIT 1" % NUMBER_DIGITS
    )
    if row and row[0][0]:
        floor = max(floor, int(row[0][0]))
    row = frappe.db.sql(
        "SELECT MAX(CAST(SUBSTRING_INDEX(serial_no, '-', -1) AS UNSIGNED)) FROM `tabTracked Item` "
        "WHERE serial_no REGEXP '^[A-Z0-9-]+-[0-9]{%d}$'" % SERIAL_DIGITS
    )
    if row and row[0][0]:
        floor = max(floor, int(row[0][0]))
    return floor


def next_number(digits=NUMBER_DIGITS):
    from frappe.model.naming import getseries

    have = frappe.db.sql("SELECT `current` FROM `tabSeries` WHERE `name`=%s", (NUMBER_SERIES,))
    if not have or not have[0][0]:
        frappe.db.sql(
            "INSERT INTO `tabSeries` (`name`, `current`) VALUES (%s, %s) "
            "ON DUPLICATE KEY UPDATE `current` = GREATEST(COALESCE(`current`, 0), VALUES(`current`))",
            (NUMBER_SERIES, _number_floor()),
        )
    return getseries(NUMBER_SERIES, digits)


def serial_prefix(item_code):
    parts = [p for p in cstr(item_code).strip().upper().replace("_", "-").split("-") if p.isalnum()]
    while len(parts) > 1 and parts[0] in GROUP_PREFIXES:
        parts.pop(0)
    word = next((p for p in parts if not p.isdigit()), parts[0] if parts else "SN")
    return word[:PREFIX_LEN]


def next_batch_number():
    from frappe.model.naming import getseries

    key = "B-%s-" % frappe.utils.nowdate()[2:7].replace("-", "")
    number = key + getseries(key, BATCH_DIGITS)
    while frappe.db.exists("Batch", number):
        number = key + getseries(key, BATCH_DIGITS)
    return number


@frappe.whitelist()
def reserve_batch_number():
    if frappe.session.user != "Administrator" and not set(NUMBER_ROLES) & set(frappe.get_roles()):
        frappe.throw("Not permitted to reserve batch numbers", frappe.PermissionError)
    return next_batch_number()


@frappe.whitelist()
def reserve_number():
    return reserve_batch_number()


def _next_serial_no(item_code=None):
    prefix = serial_prefix(item_code) if item_code else "SN"
    while True:
        serial = "%s-%s" % (prefix, next_number(SERIAL_DIGITS))
        if not frappe.db.exists("Tracked Item", {"serial_no": serial}) and not frappe.db.exists("Serial No", serial):
            return serial


def barcode_value(serial_no, tracking_id):
    serial = cstr(serial_no)
    digits = serial[3:] if serial.startswith("SN-") else ""
    if digits.isdigit() and len(digits) == NUMBER_DIGITS:
        return digits
    return serial or cstr(tracking_id)


def _tracked_item_qr_url(tracking_id):
    """Return the raw tracking_id as the QR payload.

    The QR encodes the unique ID itself (the primary identifier), not a URL to a
    web page, so scanning it inside the ERPNext Desk resolves the unit inline via
    `lookup_tracked_item` and shows the popup — no detached /tracked_item_lookup page.
    """
    return cstr(tracking_id)


BULK_ROLES = ("System Manager", "Stock Manager")


def _require_bulk_role():
    if frappe.session.user == "Administrator":
        return
    if not set(BULK_ROLES) & set(frappe.get_roles()):
        frappe.throw("Only a System Manager or Stock Manager can create tracked units in bulk", frappe.PermissionError)


@frappe.whitelist()
def bulk_create_tracked_items(item_code, qty, warehouse=None, status="In Stock"):
    _require_bulk_role()
    return create_tracked_units(item_code, qty, warehouse, status)


def create_tracked_units(item_code, qty, warehouse=None, status="In Stock"):
    item_code = cstr(item_code).strip()
    qty = int(qty)
    if qty < 1:
        frappe.throw("Quantity must be at least 1")
    if not frappe.db.exists("Item", item_code):
        frappe.throw("Item {0} does not exist".format(item_code))
    created = []
    for _ in range(qty):
        doc = frappe.new_doc("Tracked Item")
        doc.item_code = item_code
        doc.current_warehouse = warehouse
        doc.current_status = status
        doc.insert(ignore_permissions=True)
        created.append(doc.name)
    return created


@frappe.whitelist()
def bulk_transfer_tracked_items(rows):
    """Mass-create Tracked Items (one barcode/QR per physical unit) for MANY
    items in a single call.

    `rows` is a JSON list of ``{"item_code": ..., "qty": N, "warehouse": ...}``.
    Unlike the per-item helper above, this resolves every item in one query and
    pre-seeds the tracking-id sequence locally (serials come from the shared
    MES number sequence) so it does NOT
    re-scan the whole table on each row — it stays fast for hundreds of units.
    """
    _require_bulk_role()
    if isinstance(rows, str):
        rows = frappe.parse_json(rows)
    if not rows:
        frappe.throw("No items to transfer")

    rows = [r for r in rows if r and cstr(r.get("item_code") or "").strip()]
    if not rows:
        frappe.throw("No item codes provided")

    item_codes = list({cstr(r.get("item_code")).strip() for r in rows})

    # Resolve every item name in ONE query (no per-row lookup).
    items = frappe.db.get_all(
        "Item",
        filters={"name": ["in", item_codes]},
        fields=["name", "item_name"],
    )
    name_map = {i.get("name"): i.get("item_name") for i in items}
    missing = [c for c in item_codes if c not in name_map]
    if missing:
        frappe.throw("Items do not exist: {0}".format(", ".join(missing)))


    created = []
    for r in rows:
        code = cstr(r.get("item_code")).strip()
        qty = int(r.get("qty") or 1)
        warehouse = r.get("warehouse") or None
        status = r.get("status") or "In Stock"

        # Next tracking-id index for THIS item, from one MAX query.
        base = "%s-" % code
        last = frappe.db.sql(
            "SELECT name FROM `tabTracked Item` "
            "WHERE name LIKE %s ORDER BY name DESC LIMIT 1",
            (base + "%",),
        )
        idx = 1
        if last and last[0][0]:
            try:
                idx = int(cstr(last[0][0])[len(base):]) + 1
            except (ValueError, TypeError):
                idx = 1

        for _ in range(qty):
            tracking_id = "%s%04d" % (base, idx)
            serial_no = _next_serial_no()
            idx += 1

            doc = frappe.new_doc("Tracked Item")
            doc.tracking_id = tracking_id
            doc.serial_no = serial_no
            doc.item_code = code
            doc.item_name = name_map.get(code)
            doc.current_warehouse = warehouse
            doc.current_status = status
            # tracking_id/serial_no are pre-set, so before_insert/validate skip
            # the expensive _next_tracking_id / _next_serial_no table scans.
            doc.insert(ignore_permissions=True)
            created.append(tracking_id)

    return {"created": len(created), "tracking_ids": created}


@frappe.whitelist()
def get_tracking_barcode_image(tracking_id, barcode_type="CODE128", width=None, height=None):
    tracking_id = frappe.db.get_value("Tracked Item", tracking_id, "barcode") or tracking_id
    try:
        from barcode_shrdc.barcode_shrdc.doctype.barcode_printing.barcode_printing import (
            get_barcode_image,
        )
        return get_barcode_image(tracking_id, barcode_type, width, height, display_value=1)
    except Exception:
        from item_tracking.item_tracking.doctype.tracked_item.raster import render_barcode
        return render_barcode(tracking_id, barcode_type)


@frappe.whitelist()
def get_tracking_qr_image(tracking_id):
    """Render a QR PNG that encodes the raw tracking_id (the primary identifier).

    Uses the app-local raster renderer so the payload is the bare ID, never a URL
    to a web page — an in-Desk scan resolves it inline through lookup_tracked_item.
    """
    from item_tracking.item_tracking.doctype.tracked_item.raster import render_qr
    return render_qr(cstr(tracking_id))


@frappe.whitelist()
def bulk_transfer_all_stock_items(warehouse=None):
    """Create a Tracked Item (QR + barcode) for every unit currently in stock,
    grouped by item + warehouse so a full stocktake converts in one click."""
    _require_bulk_role()
    filters = {"actual_qty": [">", 0]}
    if warehouse:
        filters["warehouse"] = warehouse
    bins = frappe.db.get_all("Bin", filters=filters, fields=["item_code", "warehouse", "actual_qty"])

    stock = {}
    for b in bins:
        code = cstr(b.get("item_code") or "").strip()
        wh = cstr(b.get("warehouse") or "").strip()
        if not code:
            continue
        stock[(code, wh)] = stock.get((code, wh), 0) + (b.get("actual_qty") or 0)

    created = 0
    details = []
    for (code, wh), qty in stock.items():
        qty = int(qty)
        if qty <= 0:
            continue
        existing = frappe.db.count("Tracked Item", {"item_code": code, "current_warehouse": wh})
        to_create = qty - existing
        if to_create <= 0:
            continue
        create_tracked_units(code, to_create, wh)
        created += to_create
        details.append({"item_code": code, "warehouse": wh, "created": to_create, "stock_qty": qty})
    return {"created": created, "items": details}