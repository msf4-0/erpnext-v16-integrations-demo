# Metabase provisioning (SHRDC demo)

`provision.py` sets up the SHRDC demo analytics in the `comp_demo-metabase-1` container (http://localhost:3005).
It is idempotent: a second run reports `0 created, 0 updated` and changes nothing.

```powershell
python metabase\provision.py --dry-run
python metabase\provision.py
```

Run it from the stack repo root with the stack up (`db`, `bench`, `metabase`). It needs only the Python standard
library and the `docker` CLI. `sandbox\scripts\ensure_metabase.ps1` calls it as its last step (`-SkipProvision` skips it).

## What it does

1. Reads `.env` (`METABASE_ADMIN_EMAIL`, `METABASE_ADMIN_PASSWORD`, `METABASE_REPORTING_DB_USER`, `METABASE_REPORTING_DB_PASS`).
   When the reporting password is missing it generates one and appends it to `.env` (git-ignored).
2. Creates the MariaDB user `shrdc_reporting@%` with `SELECT` on a whitelist of ERPNext tables only
   (`content.REPORTING_TABLES`: manufacturing, stock, batch/serial, item_tracking and MES tables). No access to
   `__Auth`, `tabUser`, `tabEmployee`, customers or accounting. Extra grants on that user are revoked.
3. Signs in to Metabase (does the first-run setup when Metabase has no admin yet).
4. Adds the data source **SHRDC ERPNext (read-only)** that connects as the reporting user. Metabase only syncs the
   whitelisted tables.
5. Creates the collection **SHRDC Demo** with sub-collections Production, Shopfloor Quality (MES) and
   Inventory & Traceability, the 29 native SQL questions, and three dashboards:
   - **SHRDC · Production Overview**: open work orders/job cards, work orders by status and plant, open job cards per
     workstation, Go-Kart and drill orders (incl. the drill production plan's sub-assembly orders), job card queue,
     open work order schedule.
   - **SHRDC · Shopfloor Quality (MES)**: MES material scans (by result, per day, recent), defect reports, machine issues.
   - **SHRDC · Inventory & Traceability**: tracked units (serial = barcode, e.g. `WHL-00873`) by status and warehouse,
     stock on hand, batches (`B-YYMM-NNN` vs legacy numbering), batch genealogy (output batch to input batches).
6. Enables static embedding on the three dashboards (so ERPNext's Metabase Dashboard page can embed them).
7. Runs every question and prints its row count; exits 1 if any question fails.

Matching is by name inside the SHRDC Demo collections. Questions that disappear from `content.py` are archived
(Metabase trash), never deleted. Manual edits to managed questions or dashboards are overwritten on the next run;
anything outside the SHRDC Demo collection (for example the older "ERPNext Monitoring" dashboard) is left alone.

## Branding

MES data is stored in the ERPNext company `Voltra Power Tools Sdn Bhd`. The SQL shows it as **SHRDC P1 Shah Alam**
and strips the ` - VPT` warehouse suffix. Override with `METABASE_PLANT_COMPANY`, `METABASE_PLANT_ABBR` and
`METABASE_PLANT_LABEL`.

## Options

- `--dry-run`: print what would change.
- `--rotate-password`: new reporting password, written to `.env`, MariaDB and the Metabase data source.
- `--no-check`: skip running every question at the end.
- `--env-file PATH`: another env file.

## Restore

Before phase 5 the Metabase app schema was dumped to `backups/phase5-20261202/metabase-schema-before.sql.gz`.
To remove only what this script made, archive the SHRDC Demo collection and remove the data source in the Metabase
admin, then `DROP USER 'shrdc_reporting'@'%'`.

## Validation and restarts

`erpnext-copilot/scripts/validate_demo.py` runs this script as one of its checks: it must print
`0 created, 0 updated, 0 archived`. That validator also runs every card on dashboards 8/9/10, checks that none of them shows
"Voltra" or "- VPT", and compares the Go-Kart and drill orders with ERPNext, the MES, the scheduler and the copilot floor.
A full `compose restart`, a recreate of the `metabase` and `db` containers and a full `compose stop`/`start` were tested
on 2 Dec 2026: the Metabase content lives in the `metabase` schema on the `db_data` volume and needed no changes afterwards.
Operator steps (start, validate, reset, present) are in `erpnext-copilot/DEMO-RUNBOOK.md`.
