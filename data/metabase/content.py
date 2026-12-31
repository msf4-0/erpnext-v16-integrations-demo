REPORTING_TABLES = [
    "Work Order",
    "Work Order Operation",
    "Work Order Item",
    "Job Card",
    "Job Card Time Log",
    "Workstation",
    "Workstation Type",
    "Operation",
    "BOM",
    "BOM Item",
    "Item",
    "Item Group",
    "Warehouse",
    "Company",
    "Bin",
    "Stock Entry",
    "Stock Entry Detail",
    "Stock Ledger Entry",
    "Batch",
    "Serial No",
    "Serial and Batch Bundle",
    "Serial and Batch Entry",
    "Tracked Item",
    "Item Tracking History",
    "Stock Entry Tracked Item",
    "MES Material Scan",
    "MES Defect Report",
    "MES Machine Issue",
    "MES Batch Genealogy",
    "MES Batch Genealogy Input",
    "MES Assembly Workflow",
    "MES Assembly Step",
    "Production Plan",
    "Production Plan Item",
]

ROOT_COLLECTION = "SHRDC Demo"
ROOT_DESCRIPTION = "SHRDC demo analytics, live from ERPNext through the read-only reporting user. Managed by data/metabase/provision.py: manual edits here are overwritten on the next run."

SUB_COLLECTIONS = {
    "production": ("Production", "Work orders, job cards, Go-Kart and drill orders."),
    "quality": ("Shopfloor Quality (MES)", "MES material scans, defect reports and machine issues."),
    "inventory": ("Inventory & Traceability", "Stock, tracked units, batches and batch genealogy."),
}


def build(plant_company, plant_abbr, plant_label):
    pc = plant_company.replace("'", "''")
    suffix = (" - " + plant_abbr).replace("'", "''")
    label = plant_label.replace("'", "''")

    def plant(col):
        return f"CASE WHEN {col} = '{pc}' THEN '{label}' ELSE {col} END"

    def wh(col):
        return f"REPLACE({col}, '{suffix}', '')"

    open_wo = "wo.docstatus = 1 AND wo.status NOT IN ('Completed', 'Closed', 'Stopped')"
    open_jc = "jc.docstatus < 2 AND jc.status NOT IN ('Completed', 'Cancelled')"
    showcase = (
        "(wo.production_item = 'GO-KART' OR wo.production_item LIKE 'FG-DRL-%' OR wo.production_plan IN "
        "(SELECT p.production_plan FROM `tabWork Order` p WHERE p.production_item LIKE 'FG-DRL-%' "
        "AND IFNULL(p.production_plan, '') <> ''))"
    )

    cards = [
        {
            "key": "prod_open_wo",
            "collection": "production",
            "name": "Open work orders",
            "display": "scalar",
            "sql": f"SELECT COUNT(*) AS `Open work orders` FROM `tabWork Order` wo WHERE {open_wo}",
        },
        {
            "key": "prod_open_jc",
            "collection": "production",
            "name": "Open job cards",
            "display": "scalar",
            "sql": f"SELECT COUNT(*) AS `Open job cards` FROM `tabJob Card` jc WHERE {open_jc}",
        },
        {
            "key": "prod_units_to_build",
            "collection": "production",
            "name": "Units still to build",
            "display": "scalar",
            "sql": f"SELECT COALESCE(SUM(wo.qty - wo.produced_qty), 0) AS `Units still to build` FROM `tabWork Order` wo WHERE {open_wo}",
        },
        {
            "key": "prod_jc_completed",
            "collection": "production",
            "name": "Job cards completed",
            "display": "scalar",
            "sql": "SELECT COUNT(*) AS `Job cards completed` FROM `tabJob Card` jc WHERE jc.docstatus < 2 AND jc.status = 'Completed'",
        },
        {
            "key": "prod_wo_by_status",
            "collection": "production",
            "name": "Work orders by status",
            "display": "bar",
            "sql": (
                f"SELECT wo.status AS `Status`, {plant('wo.company')} AS `Plant`, COUNT(*) AS `Work orders` "
                "FROM `tabWork Order` wo WHERE wo.docstatus = 1 GROUP BY 1, 2 ORDER BY 1, 2"
            ),
            "viz": {
                "graph.dimensions": ["Status", "Plant"],
                "graph.metrics": ["Work orders"],
                "stackable.stack_type": "stacked",
            },
        },
        {
            "key": "prod_jc_by_workstation",
            "collection": "production",
            "name": "Open job cards by workstation",
            "display": "row",
            "sql": (
                "SELECT COALESCE(jc.workstation, '(none)') AS `Workstation`, COUNT(*) AS `Open job cards` "
                f"FROM `tabJob Card` jc WHERE {open_jc} GROUP BY 1 ORDER BY 2 DESC, 1"
            ),
            "viz": {"graph.dimensions": ["Workstation"], "graph.metrics": ["Open job cards"]},
        },
        {
            "key": "prod_showcase_orders",
            "collection": "production",
            "name": "Go-Kart and drill orders",
            "display": "table",
            "sql": (
                "SELECT CASE WHEN wo.production_item = 'GO-KART' THEN 'Go-Kart' ELSE 'Drill' END AS `Product line`, "
                f"wo.name AS `Work order`, {plant('wo.company')} AS `Plant`, wo.production_item AS `Item`, "
                "wo.item_name AS `Item name`, wo.bom_no AS `BOM`, wo.qty AS `Qty`, wo.produced_qty AS `Produced`, "
                "wo.status AS `Status`, wo.planned_start_date AS `Planned start`, "
                "(SELECT COUNT(*) FROM `tabJob Card` j WHERE j.work_order = wo.name AND j.docstatus < 2 AND j.status = 'Completed') AS `Job cards done`, "
                "(SELECT COUNT(*) FROM `tabJob Card` j WHERE j.work_order = wo.name AND j.docstatus < 2) AS `Job cards`, "
                "(SELECT GROUP_CONCAT(DISTINCT j.workstation ORDER BY j.workstation SEPARATOR ', ') FROM `tabJob Card` j WHERE j.work_order = wo.name AND j.docstatus < 2) AS `Workstations`, "
                "wo.production_plan AS `Production plan` "
                f"FROM `tabWork Order` wo WHERE wo.docstatus < 2 AND {showcase} "
                "ORDER BY 1 DESC, wo.planned_start_date, wo.name"
            ),
        },
        {
            "key": "prod_jc_queue",
            "collection": "production",
            "name": "Job card queue",
            "display": "table",
            "sql": (
                "SELECT jc.name AS `Job card`, jc.work_order AS `Work order`, jc.production_item AS `Item`, "
                "jc.operation AS `Operation`, jc.workstation AS `Workstation`, jc.status AS `Status`, "
                "jc.for_quantity AS `Qty`, jc.total_completed_qty AS `Completed`, "
                f"jc.expected_start_date AS `Expected start`, {plant('jc.company')} AS `Plant` "
                f"FROM `tabJob Card` jc WHERE {open_jc} ORDER BY jc.expected_start_date IS NULL, jc.expected_start_date, jc.name"
            ),
        },
        {
            "key": "prod_wo_schedule",
            "collection": "production",
            "name": "Open work order schedule",
            "display": "table",
            "sql": (
                f"SELECT wo.name AS `Work order`, {plant('wo.company')} AS `Plant`, wo.production_item AS `Item`, "
                "wo.item_name AS `Item name`, wo.qty AS `Qty`, wo.produced_qty AS `Produced`, wo.status AS `Status`, "
                "wo.planned_start_date AS `Planned start`, wo.planned_end_date AS `Planned end`, "
                f"wo.expected_delivery_date AS `Due`, {wh('wo.fg_warehouse')} AS `Finished goods to` "
                f"FROM `tabWork Order` wo WHERE {open_wo} ORDER BY wo.planned_start_date, wo.name"
            ),
        },
        {
            "key": "mes_scans_7d",
            "collection": "quality",
            "name": "Material scans (last 7 days)",
            "display": "scalar",
            "sql": "SELECT COUNT(*) AS `Scans` FROM `tabMES Material Scan` s WHERE s.creation >= NOW() - INTERVAL 7 DAY",
        },
        {
            "key": "mes_open_defects",
            "collection": "quality",
            "name": "Open defect reports",
            "display": "scalar",
            "sql": "SELECT COUNT(*) AS `Open defects` FROM `tabMES Defect Report` d WHERE d.docstatus < 2 AND d.status NOT IN ('Resolved', 'Rejected')",
        },
        {
            "key": "mes_open_machine_issues",
            "collection": "quality",
            "name": "Open machine issues",
            "display": "scalar",
            "sql": "SELECT COUNT(*) AS `Open machine issues` FROM `tabMES Machine Issue` m WHERE m.docstatus < 2 AND IFNULL(m.status, '') NOT IN ('Resolved', 'Closed')",
        },
        {
            "key": "mes_scans_by_result",
            "collection": "quality",
            "name": "Material scans by result",
            "display": "pie",
            "sql": "SELECT COALESCE(NULLIF(s.result, ''), '(blank)') AS `Result`, COUNT(*) AS `Scans` FROM `tabMES Material Scan` s GROUP BY 1 ORDER BY 2 DESC",
            "viz": {"pie.dimension": "Result", "pie.metric": "Scans"},
        },
        {
            "key": "mes_scans_per_day",
            "collection": "quality",
            "name": "Material scans per day (30 days)",
            "display": "bar",
            "sql": (
                "SELECT DATE(s.creation) AS `Day`, COALESCE(NULLIF(s.result, ''), '(blank)') AS `Result`, COUNT(*) AS `Scans` "
                "FROM `tabMES Material Scan` s WHERE s.creation >= CURDATE() - INTERVAL 30 DAY GROUP BY 1, 2 ORDER BY 1, 2"
            ),
            "viz": {
                "graph.dimensions": ["Day", "Result"],
                "graph.metrics": ["Scans"],
                "stackable.stack_type": "stacked",
            },
        },
        {
            "key": "mes_recent_scans",
            "collection": "quality",
            "name": "Recent material scans",
            "display": "table",
            "sql": (
                "SELECT s.creation AS `Time`, s.work_order AS `Work order`, s.job_card AS `Job card`, "
                "s.item_code AS `Item`, s.scanned_value AS `Scanned`, s.resolved_as AS `Resolved as`, "
                "s.result AS `Result`, s.reason AS `Reason`, "
                "COALESCE(NULLIF(s.serial_no, ''), NULLIF(s.unit_id, ''), s.batch_no) AS `Serial / unit / batch`, "
                f"s.qty AS `Qty`, {wh('s.warehouse')} AS `Warehouse`, COALESCE(NULLIF(s.employee_name, ''), s.operator_name) AS `Operator` "
                "FROM `tabMES Material Scan` s ORDER BY s.creation DESC LIMIT 200"
            ),
        },
        {
            "key": "mes_defects_by_category",
            "collection": "quality",
            "name": "Defect reports by category",
            "display": "bar",
            "sql": (
                "SELECT COALESCE(NULLIF(d.category, ''), 'Other') AS `Category`, d.status AS `Status`, COUNT(*) AS `Defects` "
                "FROM `tabMES Defect Report` d WHERE d.docstatus < 2 GROUP BY 1, 2 ORDER BY 1, 2"
            ),
            "viz": {
                "graph.dimensions": ["Category", "Status"],
                "graph.metrics": ["Defects"],
                "stackable.stack_type": "stacked",
            },
        },
        {
            "key": "mes_defect_log",
            "collection": "quality",
            "name": "Defect log",
            "display": "table",
            "sql": (
                "SELECT d.name AS `Defect`, d.creation AS `Reported`, d.work_order AS `Work order`, d.job_card AS `Job card`, "
                "d.item_code AS `Item`, d.unit_id AS `Unit`, d.qty_affected AS `Qty`, d.category AS `Category`, "
                "d.status AS `Status`, d.disposition AS `Disposition`, d.reported_by_name AS `Reported by` "
                "FROM `tabMES Defect Report` d WHERE d.docstatus < 2 ORDER BY d.creation DESC"
            ),
        },
        {
            "key": "mes_machine_issues",
            "collection": "quality",
            "name": "Machine issues",
            "display": "table",
            "sql": (
                "SELECT m.name AS `Issue`, m.creation AS `Reported`, m.workstation AS `Workstation`, m.issue_type AS `Type`, "
                "m.severity AS `Severity`, m.machine_status AS `Machine`, m.status AS `Status`, m.reported_by_name AS `Reported by`, "
                "m.resolved_on AS `Resolved` FROM `tabMES Machine Issue` m WHERE m.docstatus < 2 ORDER BY m.creation DESC"
            ),
        },
        {
            "key": "inv_tracked_units",
            "collection": "inventory",
            "name": "Tracked units",
            "display": "scalar",
            "sql": "SELECT COUNT(*) AS `Tracked units` FROM `tabTracked Item` t",
        },
        {
            "key": "inv_units_in_stock",
            "collection": "inventory",
            "name": "Tracked units in stock",
            "display": "scalar",
            "sql": "SELECT COUNT(*) AS `In stock` FROM `tabTracked Item` t WHERE t.current_status = 'In Stock'",
        },
        {
            "key": "inv_batch_count",
            "collection": "inventory",
            "name": "Batches",
            "display": "scalar",
            "sql": "SELECT COUNT(*) AS `Batches` FROM `tabBatch` b WHERE IFNULL(b.disabled, 0) = 0",
        },
        {
            "key": "inv_genealogy_count",
            "collection": "inventory",
            "name": "Genealogy records",
            "display": "scalar",
            "sql": "SELECT COUNT(*) AS `Genealogy records` FROM `tabMES Batch Genealogy` g WHERE g.docstatus < 2",
        },
        {
            "key": "inv_units_by_status",
            "collection": "inventory",
            "name": "Tracked units by status",
            "display": "pie",
            "sql": "SELECT COALESCE(NULLIF(t.current_status, ''), '(none)') AS `Status`, COUNT(*) AS `Units` FROM `tabTracked Item` t GROUP BY 1 ORDER BY 2 DESC",
            "viz": {"pie.dimension": "Status", "pie.metric": "Units"},
        },
        {
            "key": "inv_units_by_warehouse",
            "collection": "inventory",
            "name": "Tracked units by warehouse",
            "display": "bar",
            "sql": (
                f"SELECT COALESCE({wh('t.current_warehouse')}, '(none)') AS `Warehouse`, "
                "COALESCE(NULLIF(t.current_status, ''), '(none)') AS `Status`, COUNT(*) AS `Units` "
                "FROM `tabTracked Item` t GROUP BY 1, 2 ORDER BY 1, 2"
            ),
            "viz": {
                "graph.dimensions": ["Warehouse", "Status"],
                "graph.metrics": ["Units"],
                "stackable.stack_type": "stacked",
            },
        },
        {
            "key": "inv_stock_by_warehouse",
            "collection": "inventory",
            "name": "Stock on hand by warehouse",
            "display": "bar",
            "sql": (
                f"SELECT {wh('b.warehouse')} AS `Warehouse`, {plant('b.company')} AS `Plant`, SUM(b.actual_qty) AS `Qty on hand` "
                "FROM `tabBin` b WHERE b.actual_qty <> 0 GROUP BY 1, 2 ORDER BY 3 DESC"
            ),
            "viz": {
                "graph.dimensions": ["Warehouse", "Plant"],
                "graph.metrics": ["Qty on hand"],
                "stackable.stack_type": "stacked",
            },
        },
        {
            "key": "inv_tracked_unit_list",
            "collection": "inventory",
            "name": "Tracked unit list",
            "display": "table",
            "sql": (
                "SELECT t.serial_no AS `Serial / barcode`, t.item_code AS `Item`, t.item_name AS `Item name`, "
                f"t.current_status AS `Status`, {wh('t.current_warehouse')} AS `Warehouse`, {plant('w.company')} AS `Plant`, "
                "t.last_transaction AS `Last transaction`, t.last_movement_date AS `Last movement` "
                "FROM `tabTracked Item` t LEFT JOIN `tabWarehouse` w ON w.name = t.current_warehouse "
                "ORDER BY t.item_code, t.serial_no"
            ),
        },
        {
            "key": "inv_batch_list",
            "collection": "inventory",
            "name": "Batch list",
            "display": "table",
            "sql": (
                "SELECT b.name AS `Batch`, CASE WHEN b.name REGEXP '^B-[0-9]{4}-[0-9]{3}$' THEN 'B-YYMM-NNN' ELSE 'Legacy' END AS `Numbering`, "
                "b.item AS `Item`, b.item_name AS `Item name`, b.batch_qty AS `Qty`, b.stock_uom AS `UOM`, "
                "b.manufacturing_date AS `Made`, b.expiry_date AS `Expires`, b.reference_doctype AS `Source`, "
                "b.reference_name AS `Source document` FROM `tabBatch` b WHERE IFNULL(b.disabled, 0) = 0 ORDER BY b.creation DESC"
            ),
        },
        {
            "key": "inv_genealogy",
            "collection": "inventory",
            "name": "Batch genealogy (output to inputs)",
            "display": "table",
            "sql": (
                "SELECT g.output_batch AS `Output batch`, g.item_code AS `Output item`, g.qty AS `Output qty`, "
                "g.work_order AS `Work order`, i.item_code AS `Input item`, i.batch_no AS `Input batch`, i.qty AS `Input qty`, "
                "COALESCE(i.stock_entry, g.stock_entry) AS `Stock entry`, g.creation AS `Recorded` "
                "FROM `tabMES Batch Genealogy` g LEFT JOIN `tabMES Batch Genealogy Input` i ON i.parent = g.name "
                "AND i.parenttype = 'MES Batch Genealogy' WHERE g.docstatus < 2 ORDER BY g.creation DESC, g.output_batch, i.idx"
            ),
        },
        {
            "key": "inv_stock_list",
            "collection": "inventory",
            "name": "Stock on hand",
            "display": "table",
            "sql": (
                "SELECT b.item_code AS `Item`, i.item_name AS `Item name`, i.item_group AS `Group`, "
                f"{wh('b.warehouse')} AS `Warehouse`, {plant('b.company')} AS `Plant`, b.actual_qty AS `On hand`, "
                "b.reserved_qty_for_production AS `Reserved for production`, b.projected_qty AS `Projected`, "
                "CASE WHEN i.has_batch_no = 1 THEN 'Batch' WHEN i.has_serial_no = 1 THEN 'Serial' ELSE '' END AS `Tracking` "
                "FROM `tabBin` b JOIN `tabItem` i ON i.name = b.item_code WHERE b.actual_qty <> 0 OR b.projected_qty <> 0 "
                "ORDER BY 5, 4, 1"
            ),
        },
    ]

    dashboards = [
        {
            "key": "production",
            "name": "SHRDC · Production Overview",
            "description": "Work orders and job cards across the SHRDC plants, with the Go-Kart and drill showcase orders. Live from ERPNext.",
            "cards": [
                ("prod_open_wo", 0, 0, 6, 3),
                ("prod_open_jc", 0, 6, 6, 3),
                ("prod_units_to_build", 0, 12, 6, 3),
                ("prod_jc_completed", 0, 18, 6, 3),
                ("prod_wo_by_status", 3, 0, 12, 7),
                ("prod_jc_by_workstation", 3, 12, 12, 7),
                ("prod_showcase_orders", 10, 0, 24, 7),
                ("prod_jc_queue", 17, 0, 24, 8),
                ("prod_wo_schedule", 25, 0, 24, 8),
            ],
        },
        {
            "key": "quality",
            "name": "SHRDC · Shopfloor Quality (MES)",
            "description": "Material scans, defect reports and machine issues recorded at the MES stations. Live from ERPNext.",
            "cards": [
                ("mes_scans_7d", 0, 0, 8, 3),
                ("mes_open_defects", 0, 8, 8, 3),
                ("mes_open_machine_issues", 0, 16, 8, 3),
                ("mes_scans_by_result", 3, 0, 10, 6),
                ("mes_scans_per_day", 3, 10, 14, 6),
                ("mes_defects_by_category", 9, 0, 12, 6),
                ("mes_machine_issues", 9, 12, 12, 6),
                ("mes_recent_scans", 15, 0, 24, 8),
                ("mes_defect_log", 23, 0, 24, 7),
            ],
        },
        {
            "key": "inventory",
            "name": "SHRDC · Inventory & Traceability",
            "description": "Stock on hand, tracked units (serial = barcode), batches (B-YYMM-NNN) and batch genealogy. Live from ERPNext.",
            "cards": [
                ("inv_tracked_units", 0, 0, 6, 3),
                ("inv_units_in_stock", 0, 6, 6, 3),
                ("inv_batch_count", 0, 12, 6, 3),
                ("inv_genealogy_count", 0, 18, 6, 3),
                ("inv_units_by_status", 3, 0, 10, 6),
                ("inv_units_by_warehouse", 3, 10, 14, 6),
                ("inv_stock_by_warehouse", 9, 0, 24, 6),
                ("inv_tracked_unit_list", 15, 0, 12, 8),
                ("inv_batch_list", 15, 12, 12, 8),
                ("inv_genealogy", 23, 0, 24, 7),
                ("inv_stock_list", 30, 0, 24, 8),
            ],
        },
    ]
    return cards, dashboards
