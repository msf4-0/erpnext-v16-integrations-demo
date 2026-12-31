# -*- coding: utf-8 -*-
# Copyright (c) 2021, lxy and contributors
# For license information, please see license.txt

from __future__ import unicode_literals
import frappe, json, urllib
from frappe.model.document import Document
from frappe.model.mapper import get_mapped_doc
from frappe import _
import qrcode, io, os
from io import BytesIO	
import base64
from frappe.utils import cstr, flt, cint, nowdate, get_url, escape_html
from erpnext.manufacturing.doctype.work_order.work_order import get_item_details
import requests
from PIL import Image




class BarcodePrinting(Document):
	pass




	


# 		pr_list = self.get_pr_se_list("purchase_receipt", "purchase_receipts")
		

# 		if self.item_code:
# 			item_condition = ' and so_item.item_code = {0}'.format(frappe.db.escape(self.item_code))

# 		self.add_items(items)
	
				


	

# 		if not item:
# 			frappe.throw(_("Item {0} is not active or end of life has been reached"))

# 		item = item[0]
		
# 		return item

	@frappe.whitelist()
	def get_item_details(self, args=None, for_update=False):
		item = frappe.db.sql("""select i.name, i.stock_uom, i.description, i.image, i.item_name, i.item_group,
				i.has_batch_no, i.sample_quantity, i.has_serial_no, i.allow_alternative_item,
				id.expense_account, id.buying_cost_center
			from `tabItem` i LEFT JOIN `tabItem Default` id ON i.name=id.parent and id.company=%s
			where i.name=%s
				and i.disabled=0
				and (i.end_of_life is null or i.end_of_life='0000-00-00' or i.end_of_life > %s)""",
			(self.company, args.get('item_code'), nowdate()), as_dict = 1)

		if not item:
			frappe.throw(_("Item {0} is not active or end of life has been reached").format(args.get("item_code")))

		item = item[0]

		ret = frappe._dict({
			'uom'			      	: item.stock_uom,
			'stock_uom'				: item.stock_uom,
			'description'		  	: item.description,
			'image'					: item.image,
			'item_name' 		  	: item.item_name,
			'qty'					: args.get("qty"),
			'conversion_factor'		: 1,
			'batch_no'				: '',
			'actual_qty'			: 0,
			'basic_rate'			: 0,
			'serial_no'				: '',
			'has_serial_no'			: item.has_serial_no,
			'has_batch_no'			: item.has_batch_no,
			'sample_quantity'		: item.sample_quantity
		})

		return ret
	

	


# 	if self.item_code:
# 		item_filter += " and pr_item.item_code = %(item)s"





def _resolve_barcode(item_code):
	"""Return (barcode, barcode_type) for an item: its first `Item Barcode`
	child row, falling back to the item_code itself as a CODE128 value so a
	printed label is never blank."""
	item_code = cstr(item_code or "").strip()
	if not item_code:
		return None, "CODE128"
	bd = frappe.db.get_value("Item Barcode", {"parent": item_code}, ["barcode", "barcode_type"], as_dict=True)
	if bd:
		bt = (bd.get("barcode_type") or "CODE128") or "CODE128"
		if bt == "EAN":
			bt = "EAN13"
		elif bt == "UPC-A":
			bt = "UPC"
		return (bd.get("barcode") or item_code), bt
	return item_code, "CODE128"


def _fill_barcodes(doc):
	"""Populate barcode/barcode_type on every child row so labels never print
	blank (the #1 cause of 'barcode sometimes doesn't print')."""
	# A freshly mapped doc (opened via the "Create" button on a source document)
	# has no naming_series yet, so default it here to keep the new record saveable.
	if not (doc.get("naming_series") or "").strip():
		doc.naming_series = "BP-.YYYY.-.MM.-.DD.-"
	for row in doc.get("items") or []:
		if row.item_code and not (row.get("barcode") or "").strip():
			barcode, btype = _resolve_barcode(row.item_code)
			row.barcode = barcode
			row.barcode_type = btype
	return doc


@frappe.whitelist()
def pr_make_barcode(source_name, target_doc=None):
	doc = get_mapped_doc("Purchase Receipt", source_name, {
		"Purchase Receipt": {
			"doctype": "Barcode Printing",
			"field_map": {
				"company": "company",
			},
			"validation": {
				"docstatus": ["=", 1]
			}
		},
		"Purchase Receipt Item": {
			"doctype": "Barcode Generator Items",
			"field_map": {
				"stock_qty": "qty",
				"batch_no": "batch_no",
				"parent": "ref_pr",
				"price_list_rate":"basic_rate",
				"serial_no":"serial_no",
				"batch_no":"batch_no",
				"set_warehouse":"warehouse"
			},
		}
	}, target_doc)

	return _fill_barcodes(doc)

@frappe.whitelist()
def se_make_barcode(source_name, target_doc=None):

	def check_manufacturing(d):
		if frappe.get_doc("Stock Entry",d.parent).stock_entry_type == "Manufacture":
			return  (d.t_warehouse != None)
		return 1

	doclist = get_mapped_doc("Stock Entry", source_name, {
		"Stock Entry": {
			"doctype": "Barcode Printing",
			"validation": {
				"docstatus": ["=", 1],
			},
			"field_map": {
				"get_items_from" :"doctype",
				"company": "company"
			}
		},
		"Stock Entry Detail": {
			"doctype": "Barcode Generator Items",
			"field_map": {
				"valuation_rate":"rate",
				"qty": "qty",
				"uom": "uom",
				"parent": "ref_se",
				"serial_no":"serial_no",
				"batch_no":"batch_no",
				"additional_cost":"additional_cost"	,
				"t_warehouse":"warehouse"
			},
			"condition":check_manufacturing
		}
	}, target_doc)

	return _fill_barcodes(doclist)

SERIAL_ROLES = ("System Manager", "Stock Manager", "Stock User", "Manufacturing Manager")


def _item_info(item_code):
	return frappe.db.get_value(
		"Item",
		item_code,
		["name", "item_name", "has_serial_no", "has_batch_no", "is_stock_item", "serial_no_series"],
		as_dict=True,
	)


def _serial_mode(item):
	"""How an item gets per-unit labels without ever changing the Item.

	serial: ERPNext Serial Nos, made only by real receipts and production.
	unit:   item_tracking unit serials (e.g. CS-00916) for the units in stock.
	batch:  batch items are labelled by batch number.
	"""
	if not item or not item.is_stock_item:
		return "none"
	if item.has_serial_no:
		return "serial"
	if item.has_batch_no:
		return "batch"
	if frappe.db.exists("DocType", "Tracked Item"):
		return "unit"
	return "none"


def _erpnext_serials(item_code, warehouse=None):
	filters = {"item_code": item_code, "status": "Active"}
	if warehouse:
		filters["warehouse"] = warehouse
	return frappe.get_all("Serial No", filters=filters, pluck="name", order_by="creation asc")


def _unit_serials(item_code, warehouse=None):
	filters = {"item_code": item_code, "current_status": "In Stock", "serial_no": ["is", "set"]}
	if warehouse:
		filters["current_warehouse"] = warehouse
	return frappe.get_all("Tracked Item", filters=filters, pluck="serial_no", order_by="serial_no asc")


def _untracked_stock(item_code, warehouse=None):
	"""Units in the ERPNext ledger that have no unit serial yet, per warehouse."""
	bin_filters = {"item_code": item_code, "actual_qty": [">", 0]}
	if warehouse:
		bin_filters["warehouse"] = warehouse
	room = []
	for b in frappe.get_all("Bin", filters=bin_filters, fields=["warehouse", "actual_qty"], order_by="warehouse asc"):
		tracked = frappe.db.count(
			"Tracked Item",
			{"item_code": item_code, "current_status": "In Stock", "current_warehouse": b.warehouse},
		)
		free = int(frappe.utils.flt(b.actual_qty)) - tracked
		if free > 0:
			room.append((b.warehouse, free))
	return room


def _existing_serials(item, warehouse=None):
	mode = _serial_mode(item)
	if mode == "serial":
		return _erpnext_serials(item.name, warehouse)
	if mode == "unit":
		return _unit_serials(item.name, warehouse)
	return []


def _require_serial_role():
	if frappe.session.user == "Administrator":
		return
	if not set(SERIAL_ROLES) & set(frappe.get_roles()):
		frappe.throw(frappe._("Only stock or manufacturing users can create serial numbers."), frappe.PermissionError)


@frappe.whitelist()
def get_serial_no(item_code, warehouse=None, stock_qty=None):
	"""Available serials for an item, newline separated.

	ERPNext Serial Nos for serial-numbered items, item_tracking unit serials for
	the other stock items (ERPNext v16's own get_serial_no is a stub).
	"""
	item = _item_info(item_code) if item_code else None
	if not item:
		return ""
	serials = _existing_serials(item, warehouse or None)
	try:
		limit = int(float(stock_qty)) if stock_qty else 0
	except (TypeError, ValueError):
		limit = 0
	if limit > 0:
		serials = serials[:limit]
	return "\n".join(serials)


@frappe.whitelist()
def get_serial_summary(item_code, warehouse=None):
	"""What the serial chooser needs: how the item is serialised, what exists, what can be added."""
	item = _item_info(item_code) if item_code else None
	if not item:
		return {}
	warehouse = warehouse or None
	mode = _serial_mode(item)
	existing = _existing_serials(item, warehouse)
	can_create = sum(n for _, n in _untracked_stock(item_code, warehouse)) if mode == "unit" else 0
	return {
		"item_code": item_code,
		"item_name": item.item_name,
		"mode": mode,
		"has_serial_no": item.has_serial_no,
		"has_batch_no": item.has_batch_no,
		"is_stock_item": item.is_stock_item,
		"serial_no_series": item.serial_no_series,
		"existing": existing,
		"existing_count": len(existing),
		"can_create": can_create,
	}


def _no_create_message(item, mode, warehouse=None):
	scope = warehouse or frappe._("any warehouse")
	if mode == "serial":
		return frappe._(
			"Serial numbers of {0} are made by its Purchase Receipts and production. "
			"Barcode Printing only prints the ones that exist in {1}."
		).format(item.name, scope)
	if mode == "batch":
		return frappe._("{0} is batch-tracked: its label is the batch number, not a serial.").format(item.name)
	if mode == "unit":
		return frappe._(
			"Every unit of {0} in {1} already has a unit serial. New units get theirs when they are received or produced."
		).format(item.name, scope)
	return frappe._("{0} is not a stock item, so it has no serial numbers.").format(item.name)


@frappe.whitelist()
def create_serials(item_code, qty, warehouse=None):
	"""Give `qty` units in stock their own unit serial (item_tracking).

	Never changes the Item and never posts stock: ERPNext refuses to turn on
	Has Serial No once an item has submitted transactions, and labels must not
	add inventory. Serial-numbered items keep ERPNext's serials.
	"""
	_require_serial_role()
	qty = int(frappe.utils.flt(qty))
	if qty < 1:
		frappe.throw(frappe._("Quantity must be at least 1"))
	item = _item_info(item_code) if item_code else None
	if not item:
		frappe.throw(frappe._("Item Code is required"))

	warehouse = warehouse or None
	mode = _serial_mode(item)
	if mode != "unit":
		frappe.throw(_no_create_message(item, mode, warehouse))

	room = _untracked_stock(item_code, warehouse)
	free = sum(n for _, n in room)
	if free < qty:
		if not free:
			frappe.throw(_no_create_message(item, mode, warehouse))
		frappe.throw(
			frappe._("Only {0} unit(s) of {1} in {2} have no unit serial yet, so {3} cannot be created.").format(
				free, item_code, warehouse or frappe._("stock"), qty
			)
		)

	from item_tracking.item_tracking.doctype.tracked_item.tracked_item import create_tracked_units

	names = []
	need = qty
	for wh, n in room:
		take = min(n, need)
		names += create_tracked_units(item_code, take, wh, "In Stock")
		need -= take
		if not need:
			break

	serials = sorted(frappe.get_all("Tracked Item", filters={"name": ["in", names]}, pluck="serial_no"))
	frappe.db.commit()
	return {
		"serials": serials,
		"serials_text": "\n".join(serials),
		"tracked": names,
		"mode": mode,
	}


@frappe.whitelist()
def ensure_serials(item_code, qty, warehouse=None, exclude=None):
	"""Return up to `qty` serials for an item for the "Get Items Barcode" button.

	Existing serials are used first. Only items on unit serials get new ones,
	and only for units actually in stock.
	"""
	qty = int(frappe.utils.flt(qty or 0)) or 1
	exclude = frappe.parse_json(exclude) if isinstance(exclude, str) else (exclude or [])
	excluded = {frappe.utils.cstr(x) for x in exclude if x}
	warehouse = warehouse or None

	item = _item_info(item_code) if item_code else None
	if not item:
		return {"serials": [], "serials_text": "", "created": 0}
	mode = _serial_mode(item)

	def _available():
		return [s for s in _existing_serials(item, warehouse) if s not in excluded]

	available = _available()
	created = 0
	if len(available) < qty and mode == "unit":
		free = sum(n for _, n in _untracked_stock(item_code, warehouse))
		add = min(qty - len(available), free)
		if add > 0:
			create_serials(item_code, add, warehouse)
			created = add
			available = _available()

	serials = available[:qty]
	message = ""
	if len(serials) < qty:
		message = frappe._("{0}: {1} of {2} serial label(s) available. {3}").format(
			item_code, len(serials), qty, _no_create_message(item, mode, warehouse)
		)
	return {
		"serials": serials,
		"serials_text": "\n".join(serials),
		"created": created,
		"mode": mode,
		"message": message,
	}


@frappe.whitelist()
def search_item_serial_or_batch_or_barcode_number(search_value,item):
	# search barcode no
	item = json.loads(item)
	item_code = (item or {}).get("item_code")
	barcode_data = frappe.db.get_value('Item Barcode', {'parent': item_code}, ['barcode', 'barcode_type', 'parent as item_code'], as_dict=True)
	if barcode_data:
		if barcode_data.barcode_type == "EAN":
			barcode_data.barcode_type = "EAN13"
		elif barcode_data.barcode_type == "UPC-A":
			barcode_data.barcode_type = "UPC"
		return barcode_data

	if item_code:
		return {"item_code": item_code, "barcode": item_code, "barcode_type": "CODE128"}

	# search serial no
	serial_no_data = frappe.db.get_value('Serial No', search_value, ['name as serial_no', 'item_code'], as_dict=True)
	if serial_no_data:
		return serial_no_data

	# search batch no
	batch_no_data = frappe.db.get_value('Batch', search_value, ['name as batch_no', 'item as item_code'], as_dict=True)
	if batch_no_data:
		return batch_no_data

	return {}

@frappe.whitelist()
def scan_barcode(search_value):
	"""Resolve one scanned value to an ERPNext row payload.

	Replaces `erpnext.selling.page.point_of_sale.point_of_sale.
	search_serial_or_batch_or_barcode_number`, which no longer exists in
	ERPNext v16 -- the Delivery Note / Stock Entry scan fields were calling a
	method that had been removed, so scanning silently failed with
	"Method not found".

	Returns {} when nothing matches, otherwise
	{item_code, barcode, batch_no, serial_no} - exactly the keys the client
	scripts read after `frappe.call`.
	"""
	value = (search_value or "").strip()
	if not value:
		return {}

	# If the camera scanned a QR that encodes the item_qr URL
	# (http://host/item_qr?item_code=...&barcode=...), extract the params so it
	# resolves to the item exactly like a plain barcode scan.
	if "item_code=" in value or "barcode=" in value:
		qs = value.split("?", 1)[-1]
		params = urllib.parse.parse_qs(qs)
		item_code = (params.get("item_code") or [""])[0]
		barcode = (params.get("barcode") or [""])[0]
		if item_code:
			return {
				"item_code": item_code,
				"barcode": barcode or item_code,
				"batch_no": None,
				"serial_no": None,
			}
		if barcode:
			value = barcode

	# 1. Item Barcode row (the normal scan path)
	barcode_row = frappe.db.get_value(
		"Item Barcode", {"barcode": value}, ["parent", "barcode"], as_dict=True
	)
	if barcode_row and barcode_row.parent:
		return {
			"item_code": barcode_row.parent,
			"barcode": barcode_row.barcode,
			"batch_no": None,
			"serial_no": None,
		}

	# 2. Serial No
	if frappe.db.exists("Serial No", value):
		serial = frappe.db.get_value("Serial No", value, ["item_code", "batch_no"], as_dict=True)
		if serial and serial.item_code:
			return {
				"item_code": serial.item_code,
				"barcode": value,
				"batch_no": serial.batch_no,
				"serial_no": value,
			}

	# 3. Batch No
	if frappe.db.exists("Batch", value):
		batch = frappe.db.get_value("Batch", value, ["item", "batch_id"], as_dict=True)
		if batch and batch.item:
			return {
				"item_code": batch.item,
				"barcode": value,
				"batch_no": value,
				"serial_no": None,
			}

	# 4. Typed/pasted item code
	if frappe.db.exists("Item", value):
		return {"item_code": value, "barcode": value, "batch_no": None, "serial_no": None}

	return {}

@frappe.whitelist()
def get_item_details(frm):
	"""Return {barcode, barcode_type} for the first item of a Barcode Printing
	form. Kept for backward compatibility; the form itself uses the whitelisted
	*class* method of the same name via run_doc_method."""
	try:
		frm = frappe.parse_json(frm) if isinstance(frm, str) else frm
	except Exception:
		frm = {}
	frm = frm or {}
	doc = frm.get("doc") or frm
	items = doc.get("items") or []
	item_code = doc.get("item_code") or next(
		(d.get("item_code") for d in items if d.get("item_code")), None
	)
	if not item_code:
		return {}
	item = frappe.db.get_value(
		"Item Barcode", {"parent": item_code}, ["barcode", "barcode_type"], as_dict=True
	)
	return item or {}

@frappe.whitelist()
def create_barcode_printing(throw_if_missing, se_id,pr_id):	
	bp = frappe.new_doc('Barcode Printing')

	if(se_id):
		se = frappe.get_doc("Stock Entry", se_id)
		for item in se.items:
			if 	item.t_warehouse != None:
				row = bp.append('items', {})
				row.item_code = item.item_code
				row.qty = item.qty
				row.basic_rate = item.basic_rate
				row.rate = item.valuation_rate
				row.uom = item.uom
				row.additional_cost = item.additional_cost
				row.conversion_factor = item.conversion_factor
				row.serial_no = item.serial_no
				row.batch_no = item.batch_no
				row.ref_se = se_id
	
	if(pr_id):
		pr = frappe.get_doc("Purchase Receipt",pr_id)
		for item in pr.items:
			row = bp.append('items', {})
			row.item_code = item.item_code
			row.qty = item.qty
			row.basic_rate = item.price_list_rate
			row.rate = item.rate
			row.uom = item.uom
			row.serial_no = item.serial_no
			row.batch_no = item.batch_no
			row.ref_pr = pr_id
			row.warehouse = pr.set_warehouse

	bp.insert(
		ignore_mandatory=True
		)

	if not frappe.db.exists(bp.doctype, bp.name):
		if throw_if_missing:
			frappe.throw('Linked document (Stock Entry / Purchase Receipt) not found')
	return frappe.get_doc(bp.doctype, bp.name)

@frappe.whitelist()
def make_qrcode(doc, route):
	"""Generate ONE QR per physical unit from Tracked Items for the item rows.

	Each QR encodes that unit's tracking_id, so scanning a printed QR opens the
	exact tracked unit (location + status) in the item_tracking popup — the same
	code the auto-created tracked items use. Falls back to a single SKU QR only
	when no tracked units exist yet for an item.
	"""
	docinfo = json.loads(doc) if isinstance(doc, str) else doc
	docinfo = docinfo or {}
	items = docinfo.get("items") or []
	route = route or get_url()

	qr_html = []
	for item in items:
		item_code = (item.get("item_code") or "").strip()
		qty = int(flt(item.get("qty") or 0))
		if not item_code or qty <= 0:
			continue
		item_name = (item.get("item_name") or item_code).strip()
		tracked = frappe.get_all(
			"Tracked Item",
			filters={"item_code": item_code},
			fields=["name", "serial_no", "item_name", "current_status", "current_warehouse"],
			order_by="name asc",
			limit=qty,
		)
		if not tracked:
			# No tracked units yet -> single SKU-level QR as a fallback.
			uri = _item_qr_uri(item_code, item.get("barcode"), item.get("batch_no"), item.get("serial_no"))
			label_html = '<div class="qr-item-label"><b>' + escape_html(item_name) + '</b></div>'
			qr_html.append(label_html + '<img src="' + qr_code_img(uri, route) + '" width="240px"/><br>')
			continue
		for t in tracked:
			tracking_id = t.get("name") or ""
			serial = t.get("serial_no") or tracking_id
			status = t.get("current_status") or ""
			wh = t.get("current_warehouse") or ""
			location = (status + (" · " + wh if wh else "")) if status else (wh or "—")
			label_html = '<div class="qr-item-label"><b>' + escape_html(serial) + '</b></div>'
			qr_html.append(
				label_html
				+ '<div>' + escape_html(item_name) + '</div>'
				+ '<img src="' + _tracked_item_qr(tracking_id) + '" width="240px"/><br>'
				+ '<div class="text-muted" style="font-size:12px;">' + escape_html(location) + '</div>'
			)
	return "".join(qr_html)


def _item_qr_uri(item_code, barcode, batch_no, serial_no):
	"""Build the item_qr query string the QR image encodes (shared helper)."""
	params = []
	if item_code:
		params.append("item_code=" + urllib.parse.quote(item_code))
	if barcode:
		params.append("barcode=" + urllib.parse.quote(barcode))
	if batch_no:
		params.append("batch_no=" + urllib.parse.quote(batch_no))
	if serial_no:
		params.append("serial_no=" + urllib.parse.quote(cstr(serial_no)))
	return "item_qr?" + "&".join(params)


def qr_code_img(uri, route):
	qr_config = frappe.get_doc("QR Code Configuration")
	qr = qrcode.QRCode(
		border=qr_config.border,
		error_correction=qrcode.constants.ERROR_CORRECT_H,
	)
	url = route + "/" + uri
	qr.add_data(url)
	qr.make(fit=True)
	logo = qr_config.logo

	img = qr.make_image(fill_color = qr_config.fill, back_color = qr_config.background)
	w,h = img.size
	if logo:
		logo = Image.open(requests.get(get_url(logo,None), stream=True).raw).resize((w//4, h//4))
		pos = ((img.size[0] - logo.size[0]) // 2, (img.size[1] - logo.size[1]) // 2)
		img.paste(logo, pos)

	buffered = BytesIO()
	img.save(buffered, format="PNG")
	# Save as a public File and return its URL: frappe's print/PDF pipeline does
	# not reliably render `data:image/...;base64,...` URIs.
	return _save_public_image(buffered.getvalue(), "qr")


@frappe.whitelist()
def get_barcode_image(barcode, barcode_type=None, width=None, height=None, display_value=None, docname=None):
	"""Render a linear barcode server-side to a public PNG so the print/PDF
	pipeline can show it (the old <svg> + CDN JsBarcode approach renders blank)."""
	from reportlab.graphics.barcode import createBarcodeDrawing

	barcode_type = (barcode_type or "CODE128").upper()
	rl_map = {
		"EAN": "EAN13",
		"UPC": "UPCA",
		"UPC-A": "UPCA",
		"CODE39": "Standard39",
		"CODE93": "Standard93",
		"CODE128": "Code128",
		"EAN13": "EAN13",
		"EAN8": "EAN8",
	}
	rl_type = rl_map.get(barcode_type, barcode_type)

	fixed_length = {"EAN13": 13, "EAN8": 8, "UPCA": 12, "UPCE": 8}
	if rl_type in fixed_length:
		value_str = cstr(barcode)
		digits = "".join(ch for ch in value_str if ch.isdigit())
		needed = fixed_length[rl_type]
		if len(digits) not in (needed, needed - 1):
			frappe.throw(
				_("Cannot print {0} barcode for value {1}: {0} needs {2} digits "
				  "(or {3} without the checksum). Use a {2}-digit value or choose CODE128.").format(
					barcode_type, value_str, needed, needed - 1
				),
				title=_("Barcode not printable"),
			)
		if digits != value_str:
			barcode = digits

	bar_kwargs = {
		"value": cstr(barcode),
		"barHeight": flt(height) or 40,
		"barWidth": flt(width) or 2,
		"humanReadable": cint(display_value) == 1,
	}
	try:
		drawing = createBarcodeDrawing(rl_type, **bar_kwargs)
	except Exception as exc:
		# Do not silently print a different symbology: a code that scans as
		# Code128 when CODE39/EAN13 was asked for is worse than an error.
		if rl_type == "Code128":
			raise
		frappe.log_error(
			title="Barcode render failed for %s" % barcode_type,
			message="value=%r symbology=%r error=%s" % (barcode, barcode_type, exc),
		)
		frappe.throw(
			_("Cannot print {0} barcode for value {1}: {2}. Use a value valid for that "
			  "symbology (e.g. 13 digits for EAN13) or choose CODE128.").format(
				barcode_type, cstr(barcode), cstr(exc)
			),
			title=_("Barcode not printable"),
		)

	# Do NOT use drawing.asString("png"): it needs reportlab's optional native
	# renderPM backend (rlPyCairo / _renderPM), which cannot be installed on
	# this image. barcode_render.py rasterises the same bar pattern with Pillow.
	from barcode_shrdc.barcode_render import drawing_to_png

	try:
		png = drawing_to_png(drawing, cint(display_value) == 1)
	except Exception as exc:
		# Encoding succeeded but the symbology rejected part of the value
		# (e.g. lowercase in CODE39, non-ASCII in CODE128). Report it as a
		# printable-value problem instead of a raw 500.
		frappe.log_error(
			title="Barcode rasterise failed for %s" % barcode_type,
			message="value=%r symbology=%r error=%s" % (barcode, barcode_type, exc),
		)
		frappe.throw(
			_("Cannot render {0} barcode for value {1}: {2}. Use a value valid for "
			  "that symbology or choose CODE128.").format(
				barcode_type, cstr(barcode), cstr(exc)
			),
			title=_("Barcode not printable"),
		)

	return _save_public_image(png, "barcode")


def get_qr_image(item, route=None, docname=None, serial_no=None):
	"""Generate a QR image for a single item row and return a public file URL.
	Exposed to print-format Jinja via the `jinja` hook."""
	if not route:
		route = get_url()
	uri = "item_qr?"
	if item.get("item_code"):
		uri += "item_code=" + urllib.parse.quote(item.get_formatted("item_code"))
	if item.get("barcode"):
		uri += "&barcode=" + urllib.parse.quote(item.get_formatted("barcode"))
	if serial_no:
		uri += "&serial_no=" + urllib.parse.quote(str(serial_no))
	if item.get("batch_no"):
		uri += "&batch_no=" + urllib.parse.quote(item.get_formatted("batch_no"))
	return qr_code_img(uri, route)


def _save_public_image(data, prefix):
	"""Write image bytes to the site's public files dir and return its URL.
	Written directly (not via save_file) so the on-disk name always matches the
	returned URL — save_file's content-hash renaming caused a 404 mismatch."""
	from frappe.utils import get_files_path

	import hashlib
	# Name by CONTENT hash so repeated preview/print calls reuse the same file
	# instead of accumulating a new PNG per render.
	file_name = "{0}-{1}.png".format(prefix, hashlib.md5(data).hexdigest()[:12])
	file_path = get_files_path()
	os.makedirs(file_path, exist_ok=True)
	full = os.path.join(file_path, file_name)
	if not os.path.exists(full):
		with open(full, "wb") as f:
			f.write(data)
	return "/files/{0}".format(file_name)


@frappe.whitelist()
def get_preview_html(doc, kind="sku"):
	"""Render the on-form "Preview:" sections server-side so they do not depend
	on the client loading JsBarcode from a CDN. Returns HTML with real
	/files/*.png <img> URLs (same renderer the print formats use). Works on an
	unsaved document because it only reads the item rows."""
	docinfo = json.loads(doc) if isinstance(doc, str) else doc
	docinfo = docinfo or {}
	items = docinfo.get("items") or []
	config = frappe.get_doc("Barcode Configuration")

	def one_barcode(value, barcode_type):
		# Same helper (and therefore the same size) the print formats use.
		from barcode_shrdc.label import barcode_img

		return '<div class="label-item-barcode label-field"><div class="barcode-container">' \
			+ barcode_img(
				value, barcode_type, config.width, config.height, config.display_value
			) + "</div></div>"

	def code_line(item):
		return '<div class="label-item-code label-field">' + \
			escape_html(cstr(item.get("item_code"))) + ": " + \
			escape_html(cstr(item.get("item_name"))) + "</div>"

	html = ['<div class="dashboard-section">']

	if kind == "sku":
		for item in items:
			item_code = (item.get("item_code") or "").strip()
			qty = int(flt(item.get("qty") or 0))
			barcode_type = item.get("barcode_type") or "CODE128"
			if not item_code or qty <= 0:
				continue
			tracked = frappe.get_all(
				"Tracked Item",
				filters={"item_code": item_code},
				fields=["name", "serial_no", "barcode", "item_name", "current_status", "current_warehouse"],
				order_by="name asc",
				limit=qty,
			)
			if not tracked:
				# No tracked units yet -> single SKU barcode as a fallback.
				barcode = item.get("barcode") or item_code
				html.append('<div class="row"><div class="barcode-label-container">'
				            '<div class="barcode-label" id="barcode-label">')
				html.append(one_barcode(barcode, barcode_type))
				html.append(code_line(item))
				html.append('<div class="label-item-price label-field2">RM '
				            + "%.2f" % flt(item.get("rate")) + "</div>")
				html.append('<div style="font-weight:bold;font-family:Sans-serif;">x'
				            + escape_html(cstr(item.get("qty"))) + "</div><hr>")
				html.append("</div></div></div>")
				continue
			for t in tracked:
				tracking_id = t.get("name") or ""
				serial = t.get("serial_no") or tracking_id
				status = t.get("current_status") or ""
				wh = t.get("current_warehouse") or ""
				location = (status + (" · " + wh if wh else "")) if status else (wh or "—")
				html.append('<div class="row"><div class="barcode-label-container">'
				            '<div class="barcode-label" id="barcode-label">')
				html.append(one_barcode(t.get("barcode") or tracking_id, barcode_type))
				html.append('<div class="label-item-code label-field">' + escape_html(tracking_id) + '</div>')
				html.append('<div class="label-item-code label-field">' + escape_html(t.get("item_name") or item_code) + '</div>')
				html.append('<div class="text-muted" style="font-size:12px;">' + escape_html(location) + '</div>')
				html.append("</div></div></div>")

	elif kind == "serial":
		barcode_type = docinfo.get("serial_barcode_type") or "CODE128"
		for item in items:
			serials = item.get("serial_no")
			if not (serials and isinstance(serials, str)):
				continue
			serial_list = serials.split("\n")
			if serial_list and serial_list[-1] == "":
				serial_list.pop()
			html.append('<div class="row"><div class="barcode-label-container">'
			            '<div class="barcode-label" id="barcode-label">')
			for serial in serial_list:
				if not serial:
					continue
				html.append(one_barcode(serial, barcode_type))
				html.append(code_line(item))
				html.append("<hr>")
			html.append("</div></div></div>")

	elif kind == "batch":
		barcode_type = docinfo.get("batch_barcode_type") or "CODE128"
		for item in items:
			batch = item.get("batch_no")
			if not batch:
				continue
			html.append('<div class="row"><div class="barcode-label-container">'
			            '<div class="barcode-label" id="barcode-label">')
			html.append(one_barcode(batch, barcode_type))
			html.append(code_line(item))
			html.append('<div style="font-weight:bold;font-family:Sans-serif;">x'
			            + escape_html(cstr(item.get("qty"))) + "</div><hr>")
			html.append("</div></div></div>")

	else:
		frappe.throw(_("Unknown preview kind: {0}").format(kind))

	html.append("</div>")
	return "".join(html)


# ---------------------------------------------------------------------------
# Tracked Item (item_tracking) integration: print one QR per physical unit,
# linked to the SAME tracking_id the item_tracking scanner resolves.
# ---------------------------------------------------------------------------

@frappe.whitelist()
def get_tracked_items(item_code=None):
	"""Return Tracked Items (optionally filtered by item) with their live serial,
	status and warehouse — the source list for unit-label printing."""
	filters = {}
	if item_code:
		filters["item_code"] = item_code
	return frappe.get_all(
		"Tracked Item",
		filters=filters,
		fields=["name", "serial_no", "item_code", "item_name",
		        "current_status", "current_warehouse"],
		order_by="creation asc",
	)


def _tracked_item_qr(tracking_id):
	"""Render a QR PNG that encodes the RAW tracking_id.

	This is the same stable link the item_tracking app scans (its QR encodes the
	bare id and `lookup_tracked_item` resolves it), so a label printed here scans
	identically in the item_tracking popup and always reflects the unit's LIVE
	status — the QR itself never has to change when a status changes.
	"""
	qr = qrcode.QRCode(border=4, error_correction=qrcode.constants.ERROR_CORRECT_H)
	qr.add_data(cstr(tracking_id))
	qr.make(fit=True)
	img = qr.make_image(fill_color="black", back_color="white")
	buf = BytesIO()
	img.save(buf, format="PNG")
	return _save_public_image(buf.getvalue(), "qr")


@frappe.whitelist()
def make_tracked_item_qrcodes(item_code=None):
	"""Build print-ready HTML: a QR + serial/status/warehouse label for Tracked
	Items (optionally filtered to one item).

	Called by the "Load Tracked Items" button. Status/warehouse is read fresh on
	each call; the QR encodes the stable tracking_id and needs no refresh.
	"""
	items = get_tracked_items(item_code)
	if not items:
		return '<p class="text-muted">' + _("No Tracked Items found.") + '</p>'

	html = ['<div style="display:flex;flex-wrap:wrap;">']
	for it in items:
		tracking_id = it.get("name") or ""
		serial = it.get("serial_no") or tracking_id
		item_name = it.get("item_name") or it.get("item_code") or ""
		status = it.get("current_status") or ""
		warehouse = it.get("current_warehouse") or ""
		qr_url = _tracked_item_qr(tracking_id)
		html.append(
			'<div style="margin:12px;text-align:center;border:1px solid #eee;padding:8px;">'
			'<img src="' + qr_url + '" width="180px"/><br>'
			'<div class="qr-item-label"><b>' + escape_html(serial) + '</b></div>'
			'<div>' + escape_html(item_name) + '</div>'
			'<div class="text-muted" style="font-size:12px;">' + _("Status") + ': ' + escape_html(status or "—") + '</div>'
			'<div class="text-muted" style="font-size:12px;">' + _("Location") + ': ' + escape_html(warehouse or "—") + '</div>'
			'</div>'
		)
	html.append('</div>')
	return "".join(html)


@frappe.whitelist()
def po_make_barcode(source_name, target_doc=None):
	"""Pull a submitted Purchase Order's items into Barcode Printing."""
	doc = get_mapped_doc("Purchase Order", source_name, {
		"Purchase Order": {
			"doctype": "Barcode Printing",
			"field_map": {
				"company": "company",
			},
			"validation": {"docstatus": ["=", 1]},
		},
		"Purchase Order Item": {
			"doctype": "Barcode Generator Items",
			"field_map": {
				"qty": "qty",
				"uom": "uom",
				"rate": "basic_rate",
				"serial_no": "serial_no",
				"batch_no": "batch_no",
				"parent": "ref_po",
				"warehouse": "warehouse",
			},
		},
	}, target_doc)
	return _fill_barcodes(doc)


@frappe.whitelist()
def mr_make_barcode(source_name, target_doc=None):
	"""Pull a submitted Material Request's items into Barcode Printing."""
	doc = get_mapped_doc("Material Request", source_name, {
		"Material Request": {
			"doctype": "Barcode Printing",
			"field_map": {
				"company": "company",
			},
			"validation": {"docstatus": ["=", 1]},
		},
		"Material Request Item": {
			"doctype": "Barcode Generator Items",
			"field_map": {
				"qty": "qty",
				"uom": "uom",
				"parent": "ref_mr",
				"warehouse": "warehouse",
			},
		},
	}, target_doc)
	return _fill_barcodes(doc)
