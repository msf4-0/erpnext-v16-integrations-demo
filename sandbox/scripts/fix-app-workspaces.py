#!/usr/bin/env python3
"""Give the vendor apps somewhere to live in the v16 desk.

WHY THIS EXISTS
---------------
`bench install-app barcode_shrdc` / `item_tracking` create their DocTypes but no
Workspace, and the ERPNext v15/v16 desk sidebar is built from **Workspace** rows
(grouped by the workspace's `app` field). Both apps only ship the Frappe v13
launcher - `config/desktop.py` returning a `module_name` - and frappe 16 never
reads that file (verified: no reference to `config/desktop` anywhere under
apps/frappe). The result is a correctly installed app whose screens exist but
cannot be reached from the UI: no sidebar entry, no app section.

This script creates one public Workspace per app, with one shortcut per user-facing
DocType, so the desk shows them the moment the page is reloaded.

IDEMPOTENT AND SAFE
-------------------
* It never edits a standard (app-shipped) workspace, so nothing that came from
  frappe/erpnext can be damaged.
* Re-running it only appends what is missing; when nothing is missing it just
  reports the current state.
* Every failure is a WARN, never a hard exit: an unreachable workspace must not
  stop the rest of setup.

Output lines are prefixed with MARK/WARN so a PowerShell caller can filter them,
the same convention sandbox/scripts/fix-planner-workspace.py uses.

    ./env/bin/python /tmp/fix-app-workspaces.py --site frontend
"""
from __future__ import annotations

import argparse
import json
import os
import sys

os.chdir("/home/frappe/frappe-bench/sites")
sys.path.insert(0, "/home/frappe/frappe-bench/apps")

import frappe  # noqa: E402

# app name          -> the Module Def, sidebar label, icon and the DocTypes to expose
SPECS = [
    {
        "app": "barcode_shrdc",
        "module": "Barcode Shrdc",
        "label": "Barcode",
        "title": "Barcode & QR Labels",
        "icon": "tag",
        "indicator_color": "grey",
        "sequence_id": 21,
        "doctypes": ["Barcode Printing", "Barcode Configuration", "QR Code Configuration"],
    },
    {
        "app": "item_tracking",
        "module": "Item Tracking",
        "label": "Item Tracking",
        "title": "Item Tracking",
        "icon": "package",
        "indicator_color": "blue",
        "sequence_id": 22,
        "doctypes": ["Tracked Item"],
    },
]


def shortcut_row(doctype: str) -> dict:
    """One sidebar shortcut that opens the DocType's list view."""
    return {
        "type": "DocType",
        "label": doctype,
        "link_to": doctype,
        "doc_view": "List",
        "icon": "list",
    }


def content_blocks(spec: dict) -> list[dict]:
    """The layout the desk renders: a heading, then one block per shortcut."""
    blocks = [
        {
            "id": "%s-header" % spec["app"],
            "type": "header",
            "data": {"text": '<span class="h4"><b>%s</b></span>' % spec["title"], "col": 12},
        }
    ]
    col = 12 // max(1, len(spec["doctypes"]))
    for index, doctype in enumerate(spec["doctypes"]):
        blocks.append(
            {
                "id": "%s-sc%d" % (spec["app"], index),
                "type": "shortcut",
                # shortcut_name must equal the shortcut row's label, or the block
                # renders as an empty card.
                "data": {"shortcut_name": doctype, "col": col},
            }
        )
    return blocks


def has_shortcut_block(blocks: list[dict], doctype: str) -> bool:
    return any(
        isinstance(block, dict)
        and block.get("type") == "shortcut"
        and (block.get("data") or {}).get("shortcut_name") == doctype
        for block in blocks
    )


def ensure(spec: dict) -> None:
    existing = frappe.db.get_value("Workspace", {"label": spec["label"]}, "name")

    if existing:
        ws = frappe.get_doc("Workspace", existing)
        if getattr(ws, "standard", False):
            print("WARN %r is a standard workspace - leaving it alone" % existing)
            return

        changed = False
        have = {row.label for row in (ws.shortcuts or [])}
        for doctype in spec["doctypes"]:
            if doctype not in have:
                ws.append("shortcuts", shortcut_row(doctype))
                changed = True

        blocks = json.loads(ws.content or "[]")
        for doctype in spec["doctypes"]:
            if not has_shortcut_block(blocks, doctype):
                blocks.append(
                    {
                        "id": "%s-%s" % (spec["app"], doctype.lower().replace(" ", "-")),
                        "type": "shortcut",
                        "data": {"shortcut_name": doctype, "col": 12 // max(1, len(spec["doctypes"]))},
                    }
                )
                changed = True

        # The app field is what puts the workspace under the right app in the
        # sidebar; a workspace created before this script may be missing it.
        if ws.get("app") != spec["app"]:
            ws.app = spec["app"]
            changed = True

        if not changed:
            print("MARK workspace %r already exposes %d DocType(s)" % (existing, len(spec["doctypes"])))
            return

        ws.content = json.dumps(blocks)
        ws.save(ignore_permissions=True)
        print("MARK updated workspace %r (app %s)" % (existing, spec["app"]))
        return

    ws = frappe.new_doc("Workspace")
    ws.label = spec["label"]
    ws.title = spec["title"]
    ws.app = spec["app"]
    ws.module = spec["module"]
    ws.public = 1
    ws.is_hidden = 0
    ws.icon = spec["icon"]
    ws.indicator_color = spec["indicator_color"]
    ws.sequence_id = spec["sequence_id"]
    for doctype in spec["doctypes"]:
        ws.append("shortcuts", shortcut_row(doctype))
    ws.content = json.dumps(content_blocks(spec))
    ws.insert(ignore_permissions=True)
    print(
        "MARK created workspace %r (app=%s) with %d shortcut(s): %s"
        % (ws.name, spec["app"], len(spec["doctypes"]), ", ".join(spec["doctypes"]))
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--site", default=os.environ.get("SITE_NAME", "frontend"))
    args = parser.parse_args()

    frappe.init(site=args.site, sites_path=".")
    frappe.connect()
    frappe.set_user("Administrator")

    failures = 0
    for spec in SPECS:
        try:
            ensure(spec)
        except Exception as exc:  # noqa: BLE001 - one bad workspace must not stop the rest
            failures += 1
            print("WARN could not ensure workspace for %s: %r" % (spec["app"], exc))

    if failures == 0:
        # The desk caches the sidebar in bootinfo; without this the new workspace
        # only appears after a browser cache wipe.
        frappe.db.commit()
        frappe.clear_cache()
        frappe.cache.delete_key("bootinfo")
        print("MARK desk cache cleared - reload /desk to see the new sections")
    return 0


if __name__ == "__main__":
    sys.exit(main())
