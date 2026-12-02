"""One-run health check of the whole SHRDC demo stack: containers, web endpoints, ERPNext data health, the rolled-back
scan regression, Metabase provisioning idempotency, SHRDC branding, the default company, and cross-app consistency of
the Go-Kart showcase and the SHRDC drill orders across ERPNext, the MES, the Production Scheduler, the copilot floor and
Metabase. Everything is read-only or rolled back.

Run from the erpnext-copilot repo root with the host Python (standard library only):

    python scripts/validate_demo.py
    python scripts/validate_demo.py --quick
    python scripts/validate_demo.py --only e2e --json validate.json
    python scripts/validate_demo.py --wait 600

Exit code 0 when every check passes (warnings allowed), 1 otherwise.
"""
import argparse
import csv
import json
import re
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
SECTIONS = ["containers", "endpoints", "data", "scan", "metabase", "branding", "company", "e2e"]
QUICK_SKIP = {"scan", "metabase"}
BENCH = "comp_demo-bench-1"
BENCH_SITES = "/home/frappe/frappe-bench/sites"
BENCH_DIR = "mes_seed/validate"
SITE = "frontend"
APPSMITH_APP = "6b052824bf901dfb3528487d"
CONTAINERS = ["comp_demo-db-1", "comp_demo-redis-cache-1", "comp_demo-redis-queue-1", "comp_demo-bench-1",
              "comp_demo-scheduler-1", "comp_demo-metabase-1", "comp_demo-node-red-1", "comp_demo-webhook-sink-1",
              "appsmith"]
BENCH_APPS = ["erpnext", "item_tracking", "barcode_shrdc", "metabase_integration", "my_invois", "dsh_bridge", "shopify"]
ERP = "http://localhost:8000"
SCHED = "http://localhost:3001"
HELPER = "http://localhost:4010"
LOWDEFY = "http://localhost:3011"
METABASE = "http://localhost:3005"
APPSMITH = "http://localhost:8081"
NODE_RED = "http://localhost:1880"
PLANT_COMPANY = "Voltra Power Tools Sdn Bhd"
PLANT_LABEL = "SHRDC P1 Shah Alam"
DASHBOARDS = {"SHRDC · Production Overview": 9, "SHRDC · Shopfloor Quality (MES)": 9, "SHRDC · Inventory & Traceability": 11}
GOKART = {"wo": "MFG-WO-2026-00235", "item": "GO-KART", "cell": "P1-GKA-01"}
DRILL = {"wo": "MFG-WO-2026-00203", "item": "FG-DRL-800-B", "plan": "MFG-PP-2026-00009"}
SHEETS = REPO / "demo-barcodes" / "work-orders"
AUDIT_ZERO = ["shopify_sales_orders", "shopify_customers_active", "shopify_store_items_active", "error_logs",
              "orphan_work_orders", "orphan_job_cards", "orphan_virtual_wo", "orphan_sle", "orphan_tracked_items",
              "orphan_serials", "serials_from_missing_item", "serials_no_warehouse_no_bundle", "bin_ledger_mismatch",
              "old_barcode_printing", "draft_transactions", "gokart_on_power_tool_ops",
              "gokart_job_cards_on_tool_stations", "power_tool_boms_with_gokart_parts"]
AUDIT_KNOWN = {"serial_ledger_mismatch": 1, "tracked_ledger_mismatch": 4}
COUNT_SQL = {
    "Tracked Item": "select count(*) from `tabTracked Item`",
    "Batch": "select count(*) from tabBatch",
    "Stock Entry": "select count(*) from `tabStock Entry`",
    "Serial No": "select count(*) from `tabSerial No`",
    "MES Material Scan": "select count(*) from `tabMES Material Scan`",
    "MES Batch Genealogy": "select count(*) from `tabMES Batch Genealogy`",
    "Error Log": "select count(*) from `tabError Log`",
    "MES-NUM- counter": "select ifnull(max(current),0) from tabSeries where name='MES-NUM-'",
}

RESULTS = []
COLOR = sys.stdout.isatty()


def paint(text, code):
    return f"\033[{code}m{text}\033[0m" if COLOR else text


def record(section, name, ok, detail="", warn=False):
    status = "PASS" if ok else ("WARN" if warn else "FAIL")
    RESULTS.append({"section": section, "check": name, "status": status, "detail": detail})
    code = {"PASS": "32", "WARN": "33", "FAIL": "31"}[status]
    line = f"{paint(status, code)}  {name}"
    if detail:
        line += f"  -  {detail}"
    print(line, flush=True)
    return ok


def header(title):
    print(paint(f"\n== {title}", "36"), flush=True)


def read_env(path):
    values = {}
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            m = re.match(r"^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*?)\s*$", line)
            if m and not line.lstrip().startswith("#"):
                values[m.group(1)] = m.group(2).strip('"').strip("'")
    return values


def http(url, method="GET", data=None, headers=None, timeout=30):
    body = None
    hdrs = dict(headers or {})
    if data is not None:
        if isinstance(data, (dict, list)) and hdrs.get("Content-Type") == "application/json":
            body = json.dumps(data).encode()
        elif isinstance(data, dict):
            body = urllib.parse.urlencode(data).encode()
            hdrs.setdefault("Content-Type", "application/x-www-form-urlencoded")
        else:
            body = data
    req = urllib.request.Request(url, data=body, method=method, headers=hdrs)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()
    except Exception as e:
        return 0, str(e).encode()


def http_json(url, **kw):
    status, raw = http(url, **kw)
    try:
        return status, json.loads(raw.decode("utf-8"))
    except Exception:
        return status, None


def run(cmd, cwd=None, timeout=600, stdin=None):
    try:
        r = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                           timeout=timeout, input=stdin)
        return r.returncode, r.stdout, r.stderr
    except subprocess.TimeoutExpired:
        return 124, "", f"timed out after {timeout}s"
    except FileNotFoundError as e:
        return 127, "", str(e)


def bench_python(code_or_path, args=(), timeout=600, inline=False):
    cmd = ["docker", "exec", "-e", f"FRAPPE_SITE={SITE}", "-w", BENCH_SITES, BENCH, "../env/bin/python", "-W", "ignore"]
    cmd += ["-c", code_or_path] if inline else [code_or_path]
    return run(cmd + list(args), timeout=timeout)


def bench_copy(local, name):
    run(["docker", "exec", "-w", BENCH_SITES, BENCH, "mkdir", "-p", BENCH_DIR])
    code, _, err = run(["docker", "cp", str(local), f"{BENCH}:{BENCH_SITES}/{BENCH_DIR}/{name}"])
    return code == 0, err


def bench_counts():
    code = ("import frappe, json\nfrappe.init(site='%s', sites_path='.')\nfrappe.connect()\n"
            "print(json.dumps({k: float(frappe.db.sql(v)[0][0]) for k, v in %r.items()}))\nfrappe.destroy()\n") % (SITE, COUNT_SQL)
    rc, out, err = bench_python(code, inline=True, timeout=120)
    if rc != 0:
        return None
    try:
        return json.loads(out.strip().splitlines()[-1])
    except Exception:
        return None


class Erp:
    def __init__(self):
        env = read_env(REPO / "mes" / ".secrets" / "appsmith-mes.env")
        self.ok = bool(env.get("ERP_API_KEY") and env.get("ERP_API_SECRET"))
        self.auth = {"Authorization": f"token {env.get('ERP_API_KEY', '')}:{env.get('ERP_API_SECRET', '')}"}

    def get(self, doctype, name):
        s, d = http_json(f"{ERP}/api/resource/{urllib.parse.quote(doctype)}/{urllib.parse.quote(name)}", headers=self.auth)
        return d.get("data") if s == 200 and d else None

    def list(self, doctype, filters, fields, limit=500):
        q = urllib.parse.urlencode({"filters": json.dumps(filters), "fields": json.dumps(fields), "limit_page_length": limit})
        s, d = http_json(f"{ERP}/api/resource/{urllib.parse.quote(doctype)}?{q}", headers=self.auth)
        return d.get("data") if s == 200 and d else None

    def method(self, name, **args):
        s, d = http_json(f"{ERP}/api/method/{name}", method="POST", data=args, headers=self.auth, timeout=60)
        return (d or {}).get("message") if s == 200 else None


class Metabase:
    def __init__(self, stack_env):
        self.session = None
        self.headers = {"Content-Type": "application/json"}
        email, pw = stack_env.get("METABASE_ADMIN_EMAIL"), stack_env.get("METABASE_ADMIN_PASSWORD")
        if email and pw:
            s, d = http_json(f"{METABASE}/api/session", method="POST", data={"username": email, "password": pw},
                             headers=self.headers)
            if s == 200 and d and d.get("id"):
                self.session = d["id"]
                self.headers["X-Metabase-Session"] = self.session
        self.cache = {}

    def get(self, path):
        s, d = http_json(f"{METABASE}/api{path}", headers=self.headers)
        return d if s == 200 else None

    def dashboards(self):
        found = {}
        for d in self.get("/dashboard/") or []:
            if d.get("name") in DASHBOARDS and not d.get("archived"):
                found[d["name"]] = d["id"]
        return found

    def dashboard(self, did):
        return self.get(f"/dashboard/{did}")

    def card_rows(self, card_id):
        if card_id in self.cache:
            return self.cache[card_id]
        s, d = http_json(f"{METABASE}/api/card/{card_id}/query", method="POST", data={}, headers=self.headers, timeout=120)
        result = None
        if s in (200, 202) and d and d.get("status") == "completed":
            cols = [c.get("display_name") or c.get("name") for c in d["data"]["cols"]]
            result = [dict(zip(cols, row)) for row in d["data"]["rows"]]
        self.cache[card_id] = result
        return result

    def card_by_name(self, name):
        for title, did in self.dashboards().items():
            dash = self.dashboard(did) or {}
            for dc in dash.get("dashcards") or []:
                card = dc.get("card") or {}
                if card.get("name") == name:
                    return card.get("id")
        return None

    def close(self):
        if self.session:
            http(f"{METABASE}/api/session", method="DELETE", headers=self.headers)


def strings_in(obj, skip_keys=(), path=""):
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k in skip_keys:
                continue
            yield from strings_in(v, skip_keys, f"{path}.{k}")
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            yield from strings_in(v, skip_keys, f"{path}[{i}]")
    elif isinstance(obj, str):
        yield path, obj


def find_text(obj, pattern, skip_keys=()):
    rx = re.compile(pattern)
    return [f"{p}={v[:60]}" for p, v in strings_in(obj, skip_keys) if rx.search(v)]


def wait_ready(seconds):
    deadline = time.time() + seconds
    probes = [f"{ERP}/api/method/ping", f"{METABASE}/api/health", f"{APPSMITH}/api/v1/health", f"{SCHED}/api/health",
              f"{HELPER}/health"]
    pending = []
    while time.time() < deadline:
        pending = []
        for name in CONTAINERS:
            rc, out, _ = run(["docker", "inspect", "-f", "{{.State.Status}}|{{if .State.Health}}{{.State.Health.Status}}{{else}}none{{end}}", name], timeout=30)
            if rc != 0 or out.strip().split("|")[0] != "running" or out.strip().split("|")[1] not in ("healthy", "none"):
                pending.append(name)
        for url in probes:
            if http(url, timeout=10)[0] != 200:
                pending.append(url)
        if not pending:
            print(f"stack ready after waiting {seconds - (deadline - time.time()):.0f}s", flush=True)
            return
        time.sleep(10)
    print(f"still not ready after {seconds}s: {', '.join(pending)}", flush=True)


def check_containers():
    header("Containers")
    for name in CONTAINERS:
        rc, out, _ = run(["docker", "inspect", "-f",
                          "{{.State.Status}}|{{if .State.Health}}{{.State.Health.Status}}{{else}}none{{end}}|{{.HostConfig.RestartPolicy.Name}}|{{.State.StartedAt}}",
                          name], timeout=30)
        if rc != 0:
            record("containers", name, False, "container not found")
            continue
        state, health, restart, started = out.strip().split("|")
        ok = state == "running" and health in ("healthy", "none")
        detail = f"{state}, health {health}, restart {restart}, started {started[:19]}"
        record("containers", name, ok, detail)
        if restart not in ("unless-stopped", "always"):
            record("containers", f"{name} restart policy", False, f"'{restart}' will not come back after a reboot", warn=True)
    rc, out, err = run(["docker", "exec", "-w", "/home/frappe/frappe-bench", BENCH, "bench", "--site", SITE, "list-apps"], timeout=120)
    apps = {ln.split()[0] for ln in out.splitlines() if ln.strip() and not ln.startswith(" ")}
    missing = [a for a in BENCH_APPS if a not in apps]
    record("containers", "bench apps installed (bind-mounted and docker-cp apps survive)", rc == 0 and not missing,
           f"missing {missing}" if missing else ", ".join(BENCH_APPS))


def check_endpoints():
    header("Web endpoints")
    s, raw = http(f"{ERP}/api/method/ping")
    record("endpoints", "ERPNext :8000 /api/method/ping", s == 200 and b"pong" in raw, f"HTTP {s}")
    s, raw = http(f"{ERP}/login", timeout=60)
    assets = sorted(set(re.findall(r'(/assets/[^"\'?\s]+\.(?:js|css))', raw.decode("utf-8", "replace"))))
    broken = [a for a in assets if http(ERP + a, timeout=60)[0] != 200]
    record("endpoints", "ERPNext desk assets load", s == 200 and bool(assets) and not broken,
           f"{len(assets) - len(broken)}/{len(assets)} files" + (f", missing {broken[:3]}" if broken else ""))
    s, d = http_json(f"{SCHED}/api/health")
    record("endpoints", "Production Scheduler :3001 /api/health", s == 200, f"HTTP {s} {json.dumps(d)[:80] if d else ''}")
    s, d = http_json(f"{METABASE}/api/health")
    record("endpoints", "Metabase :3005 /api/health", s == 200 and (d or {}).get("status") == "ok", f"HTTP {s}")
    s, raw = http(f"{APPSMITH}/api/v1/health")
    record("endpoints", "Appsmith :8081 /api/v1/health", s == 200, f"HTTP {s}")
    s, raw = http(f"{NODE_RED}/")
    record("endpoints", "Node-RED :1880", s == 200, f"HTTP {s}")
    s, d = http_json(f"{HELPER}/health")
    erp_version = ((d or {}).get("erpnext") or {}).get("erpnext_version", "")
    record("endpoints", "Copilot helper :4010 /health", s == 200 and (d or {}).get("ok") is True,
           f"HTTP {s}" + (f", ERPNext {erp_version}" if erp_version else ""))
    s, raw = http(f"{HELPER}/floor")
    record("endpoints", "Copilot helper :4010 /floor", s == 200 and b"<html" in raw.lower(), f"HTTP {s}")
    s, d = http_json(f"{HELPER}/floor/snapshot", timeout=60)
    snap = (d or {}).get("message") or {}
    setup = snap.get("setup") or {}
    record("endpoints", "Copilot floor snapshot (live ERPNext)", s == 200 and setup.get("ok") is True and len(snap.get("ws") or []) > 0,
           f"HTTP {s}, {len(snap.get('ws') or [])} workstations, problems {setup.get('problems')}")
    s, raw = http(f"{LOWDEFY}/", timeout=90)
    record("endpoints", "Lowdefy copilot :3011", s == 200, f"HTTP {s}" + ("" if s else " (start it with .\\start.ps1 -Port 3011)"))


def check_data():
    header("ERPNext data health (mes/setup/data_audit.py, read-only)")
    ok, err = bench_copy(REPO / "mes" / "setup" / "data_audit.py", "data_audit.py")
    if not ok:
        record("data", "copy data_audit.py into the bench", False, err.strip())
        return
    rc, out, err = bench_python(f"{BENCH_DIR}/data_audit.py", [f"{BENCH_DIR}/data_audit.json"], timeout=600)
    if rc != 0:
        record("data", "data_audit.py ran", False, (err or out).strip().splitlines()[-1:] and (err or out).strip().splitlines()[-1])
        return
    rc, raw, err = run(["docker", "exec", "-w", BENCH_SITES, BENCH, "cat", f"{BENCH_DIR}/data_audit.json"])
    audit = json.loads(raw)
    checks = audit["checks"]
    record("data", "data_audit.py ran", True, f"{len(checks)} checks")
    bad = {k: checks[k]["count"] for k in AUDIT_ZERO if k in checks and checks[k]["count"]}
    missing = [k for k in AUDIT_ZERO if k not in checks]
    record("data", "orphans, drafts, Bin vs ledger, Error Log, Shopify leftovers, Go-Kart mixing = 0", not bad and not missing,
           "all 0" if not bad and not missing else f"non-zero {bad} missing {missing}")
    for key, limit in AUDIT_KNOWN.items():
        c = checks.get(key, {"count": 0, "names": []})
        plant = [n for n in c["names"] if "VPT" in str(n)]
        ok = c["count"] <= limit and not plant
        record("data", f"{key} (known SHRDC residual, max {limit})", ok,
               f"{c['count']}: {', '.join(map(str, c['names'][:5]))}" if c["count"] else "0")
    cell = checks.get("gokart_cell", {}).get("names", [])
    record("data", "Go-Kart cell P1-GKA-01 exists", GOKART["cell"] in cell, ", ".join(cell))
    open_wo = checks.get("open_work_orders", {}).get("names", [])
    for wo in (GOKART["wo"], DRILL["wo"]):
        hit = [n for n in open_wo if n.startswith(wo)]
        record("data", f"{wo} is an open work order", bool(hit), hit[0] if hit else "not open")


def check_scan(expect):
    header("Scan regression (mes/setup/test_scan_matrix.py, rolled back)")
    ok, err = bench_copy(REPO / "mes" / "setup" / "test_scan_matrix.py", "test_scan_matrix.py")
    if not ok:
        record("scan", "copy test_scan_matrix.py into the bench", False, err.strip())
        return
    before = bench_counts()
    t0 = time.time()
    rc, out, err = bench_python(f"{BENCH_DIR}/test_scan_matrix.py", [f"{BENCH_DIR}/test_scan_matrix.json"], timeout=1200)
    took = time.time() - t0
    summary = None
    for line in reversed(out.strip().splitlines()):
        if line.startswith("{") and "passed" in line:
            summary = json.loads(line)
            break
    if summary is None:
        record("scan", "test_scan_matrix.py ran", False, f"exit {rc}: {(err or out).strip()[-300:]}")
        return
    fails = [ln for ln in out.splitlines() if ln.startswith("FAIL")]
    total = summary["passed"] + summary["failed"]
    record("scan", f"scan matrix {summary['passed']}/{total} pass (expect {expect}/{expect})",
           summary["failed"] == 0 and summary["passed"] == expect, f"{took:.0f}s" + (f"; {fails[:5]}" if fails else ""))
    record("scan", "no commit attempted inside the test", summary["commit_attempts"] == 0, str(summary["commit_attempts"]))
    after = bench_counts()
    if before and after:
        diff = {k: (before[k], after[k]) for k in before if before[k] != after[k]}
        record("scan", "nothing left behind (scans, units, batches, stock entries, serials, counter)", not diff,
               "unchanged" if not diff else f"changed {diff}")
    else:
        record("scan", "nothing left behind", False, "could not read row counts")


def check_metabase(stack_dir):
    header("Metabase provisioning idempotency (metabase/provision.py)")
    script = stack_dir / "metabase" / "provision.py"
    if not script.exists():
        record("metabase", "provision.py present", False, str(script))
        return
    t0 = time.time()
    rc, out, err = run([sys.executable, str(script)], cwd=str(stack_dir), timeout=900)
    summary = next((ln.strip() for ln in reversed(out.splitlines()) if "created," in ln and "updated," in ln), "")
    idem = bool(re.search(r"\b0 created, 0 updated, 0 archived\b", summary))
    record("metabase", "provision.py exits 0", rc == 0, f"exit {rc}, {time.time() - t0:.0f}s" + (f": {err.strip()[-200:]}" if rc else ""))
    record("metabase", "provision.py made no changes", idem, summary or out.strip()[-200:])
    failed_q = [ln.strip() for ln in out.splitlines() if re.search(r"\bFAIL|error\b", ln, re.I)]
    if failed_q:
        record("metabase", "every question ran", False, "; ".join(failed_q[:3]))


def check_branding(erp, mb):
    header("SHRDC branding (no 'Voltra' visible)")
    yaml_text = (REPO / "mes" / "sites" / "p1-shah-alam.yaml").read_text(encoding="utf-8")
    record("branding", "MES site config brand: SHRDC", bool(re.search(r"^brand:\s*SHRDC\s*$", yaml_text, re.M)))
    js = ("const out={pages:[],actions:[]};"
          f"db.newPage.find({{applicationId:'{APPSMITH_APP}',deletedAt:null}}).forEach(p=>{{"
          "const a=JSON.stringify(p.publishedPage||{}),b=JSON.stringify(p.unpublishedPage||{});"
          "out.pages.push({name:(p.publishedPage||p.unpublishedPage||{}).name,hidden:!!(p.publishedPage||{}).isHidden,"
          "voltra:(a.match(/Voltra/g)||[]).length+(b.match(/Voltra/g)||[]).length,shrdc:(a.match(/SHRDC/g)||[]).length})});"
          f"db.newAction.find({{applicationId:'{APPSMITH_APP}',deletedAt:null}}).forEach(x=>{{"
          "const a=JSON.stringify(x.publishedAction||{});const n=(a.match(/Voltra/g)||[]).length;"
          "if(n)out.actions.push({name:(x.publishedAction||{}).name,voltra:n})});"
          "const app=db.application.findOne({_id:ObjectId('" + APPSMITH_APP + "')});"
          "out.app=app?app.name:null;out.deployed=app?String(app.lastDeployedAt):null;print(JSON.stringify(out));")
    sh = ('U=$(grep "^APPSMITH_DB_URL=" /appsmith-stacks/configuration/docker.env | cut -d= -f2-); '
          'mongosh "$U" --quiet --eval "$0"')
    rc, out, err = run(["docker", "exec", "appsmith", "sh", "-c", sh, js], timeout=120)
    try:
        info = json.loads(out.strip().splitlines()[-1])
        voltra_pages = {p["name"]: p["voltra"] for p in info["pages"] if p["voltra"]}
        record("branding", f"Appsmith MES pages ({len(info['pages'])}) contain no 'Voltra'", not voltra_pages,
               f"app '{info['app']}', deployed {info['deployed'][:24]}" if not voltra_pages else str(voltra_pages))
        shop = next((p for p in info["pages"] if p["name"] == "Shopfloor"), None)
        record("branding", "Appsmith Shopfloor shows SHRDC", bool(shop and shop["shrdc"]), f"{shop['shrdc'] if shop else 0} occurrences")
        record("branding", "Appsmith queries/JS contain no 'Voltra'", not info["actions"],
               "none" if not info["actions"] else str(info["actions"][:5]), warn=True)
    except Exception:
        record("branding", "Appsmith MES pages readable", False, (err or out).strip()[-200:])
    if erp.ok:
        payloads = {
            "mes_sf_dashboard": erp.method("mes_sf_dashboard", operator="sup1@local.test"),
            "mes_sf_jobs": erp.method("mes_sf_jobs", operator="op1@local.test"),
            "mes_work_orders": erp.method("mes_work_orders"),
            "mes_work_order_detail": erp.method("mes_work_order_detail", work_order=GOKART["wo"]),
        }
        for name, payload in payloads.items():
            if payload is None:
                record("branding", f"MES API {name} answers", False, "no answer")
                continue
            hits = find_text(payload, r"Voltra", skip_keys=("company",))
            record("branding", f"MES API {name}: no 'Voltra' in shown fields", not hits, "; ".join(hits[:3]))
    s, raw = http(f"{HELPER}/floor")
    page = raw.decode("utf-8", "replace")
    record("branding", "Copilot 3D floor page: no 'Voltra'", s == 200 and "Voltra" not in page)
    s, d = http_json(f"{HELPER}/floor/snapshot", timeout=60)
    snap = (d or {}).get("message") or {}
    hits = find_text(snap, r"Voltra|- VPT\b", skip_keys=("warehouses", "debug"))
    record("branding", "Copilot floor labels: no 'Voltra' / '- VPT'", s == 200 and not hits, "; ".join(hits[:3]))
    files = [REPO / "lowdefy.yaml", REPO / "public" / "logo.svg"] + sorted((REPO / "pages").glob("*.yaml"))
    bad = [f.name for f in files if "Voltra" in f.read_text(encoding="utf-8", errors="replace")]
    ld = (REPO / "lowdefy.yaml").read_text(encoding="utf-8")
    record("branding", "Lowdefy copilot config/pages/logo: no 'Voltra', name has SHRDC", not bad and "SHRDC" in ld,
           ", ".join(bad))
    s, raw = http(f"{SCHED}/")
    html = raw.decode("utf-8", "replace")
    title = re.search(r"<title>(.*?)</title>", html, re.S)
    record("branding", "Scheduler tab title SHRDC", bool(title and "SHRDC" in title.group(1)), title.group(1) if title else f"HTTP {s}")
    bundles = re.findall(r'src="([^"]+\.js)"', html)
    leaked = []
    for b in bundles:
        bs, braw = http(urllib.parse.urljoin(SCHED + "/", b), timeout=60)
        if b"Voltra" in braw:
            leaked.append(b)
    record("branding", "Scheduler UI bundle: no 'Voltra'", bool(bundles) and not leaked, ", ".join(bundles + leaked)[:120])
    s, d = http_json(f"{SCHED}/api/schedule", timeout=60)
    hits = find_text(d or {}, r"Voltra", skip_keys=("company", "owner", "modified_by"))
    record("branding", "Scheduler board data: no 'Voltra' in shown fields", s == 200 and not hits, "; ".join(hits[:3]))
    if mb.session:
        found = mb.dashboards()
        for title, cards in DASHBOARDS.items():
            did = found.get(title)
            if not did:
                record("branding", f"Metabase dashboard '{title}'", False, "not found")
                continue
            dash = mb.dashboard(did) or {}
            dcs = [dc for dc in dash.get("dashcards") or [] if dc.get("card_id")]
            leaks, errors = [], []
            for dc in dcs:
                rows = mb.card_rows(dc["card_id"])
                if rows is None:
                    errors.append(dc["card"]["name"])
                    continue
                hits = find_text(rows, r"Voltra|- VPT\b")
                if hits or "Voltra" in dc["card"]["name"]:
                    leaks.append(f"{dc['card']['name']}: {hits[:1]}")
            problems = leaks + [f"error {e}" for e in errors] + ([f"expected {cards} cards"] if len(dcs) != cards else [])
            record("branding", f"Metabase /dashboard/{did} '{title}': {len(dcs)} cards run, no 'Voltra'/'- VPT'",
                   not problems, "; ".join(problems)[:200])
            record("branding", f"Metabase /dashboard/{did} static embedding enabled", bool(dash.get("enable_embedding")))
    else:
        record("branding", "Metabase admin sign-in (stack .env)", False, "METABASE_ADMIN_EMAIL/PASSWORD missing or refused")


def check_company():
    header("Default company and site scheduler")
    code = ("import frappe, json\nfrappe.init(site='%s', sites_path='.')\nfrappe.connect()\n"
            "print(json.dumps({'default': frappe.db.get_default('company'),"
            "'global': frappe.db.get_single_value('Global Defaults', 'default_company'),"
            "'rows': frappe.db.sql(\"select parent, defvalue from tabDefaultValue where defkey in ('company','default_company')\"),"
            "'scheduler_disabled': __import__('frappe.utils.scheduler', fromlist=['x']).is_scheduler_disabled(verbose=False)}))\n"
            "frappe.destroy()\n") % SITE
    rc, out, err = bench_python(code, inline=True, timeout=120)
    try:
        d = json.loads(out.strip().splitlines()[-1])
    except Exception:
        record("company", "read ERPNext defaults", False, (err or out).strip()[-200:])
        return
    record("company", "ERPNext default company is SHRDC", d["default"] == "SHRDC", str(d["default"]))
    record("company", "Global Defaults company is SHRDC or blank", d["global"] in (None, "", "SHRDC"), repr(d["global"]))
    plant = [r for r in d["rows"] if r[1] == PLANT_COMPANY]
    record("company", "no user/session default points at the plant company", not plant, str(plant) if plant else f"{len(d['rows'])} default rows")
    record("company", "site scheduler stays disabled (Shopify jobs would re-import archived records)", d["scheduler_disabled"] is True,
           "disabled" if d["scheduler_disabled"] else "ENABLED")


def num(v):
    try:
        return float(v)
    except Exception:
        return None


def e2e_order(erp, mb, spec, label, sched_wos, sched_jcs, floor_jobs, showcase_rows, queue_rows):
    sec = "e2e"
    wo = erp.get("Work Order", spec["wo"])
    if not wo:
        record(sec, f"{label}: ERPNext {spec['wo']} readable", False)
        return
    want = {"status": wo["status"], "qty": num(wo["qty"]), "produced": num(wo["produced_qty"]), "bom": wo["bom_no"]}
    bom = erp.get("BOM", wo["bom_no"]) or {}
    record(sec, f"{label}: ERPNext {spec['wo']} {wo['production_item']} x{want['qty']:g} {wo['status']}",
           wo["docstatus"] == 1 and wo["production_item"] == spec["item"] and bom.get("is_active") == 1 and bom.get("docstatus") == 1,
           f"BOM {wo['bom_no']} ({'active' if bom.get('is_active') else 'INACTIVE'}), produced {want['produced']:g}, "
           f"transferred {num(wo['material_transferred_for_manufacturing']):g}")
    jcs = erp.list("Job Card", [["work_order", "=", spec["wo"]], ["docstatus", "<", 2]],
                   ["name", "workstation", "status", "operation", "for_quantity", "total_completed_qty", "docstatus"]) or []
    jc_map = {j["name"]: j for j in jcs}
    open_jc = {j["name"] for j in jcs if j["docstatus"] == 0 and j["status"] not in ("Completed", "Cancelled")}
    record(sec, f"{label}: ERPNext job cards", bool(jcs), ", ".join(f"{j['name']}@{j['workstation']}:{j['status']}" for j in jcs))
    if spec is GOKART:
        off = [j["name"] for j in jcs if j["workstation"] != spec["cell"]]
        record(sec, f"{label}: every job card at {spec['cell']}", not off, ", ".join(off))

    detail = erp.method("mes_work_order_detail", work_order=spec["wo"])
    if detail:
        h = detail["header"]
        got = {"status": h["status"], "qty": num(h["qty"]), "produced": num(h["produced_qty"]), "bom": h["bom_no"]}
        ops = {o.get("job_card"): o.get("workstation") for o in detail.get("operations") or [] if o.get("job_card")}
        same_jc = ops == {k: v["workstation"] for k, v in jc_map.items()}
        record(sec, f"{label}: MES work order detail matches ERPNext", got == want and same_jc,
               f"{got}" + ("" if same_jc else f"; MES job cards {ops}"))
    else:
        record(sec, f"{label}: MES mes_work_order_detail answers", False)
    jobs = erp.method("mes_sf_jobs", operator="op1@local.test", work_order=spec["wo"])
    if jobs is not None:
        mes_jc = {j.get("job_card") or j.get("name"): j.get("workstation") for j in (jobs.get("wo_jobs") or [])}
        record(sec, f"{label}: MES station list shows the open job cards", set(mes_jc) == open_jc,
               f"MES {sorted(mes_jc)} vs ERPNext open {sorted(open_jc)}")
    else:
        record(sec, f"{label}: MES mes_sf_jobs answers", False)
    rows = (erp.method("mes_work_orders") or {}).get("rows") or []
    row = next((r for r in rows if r.get("name") == spec["wo"]), None)
    record(sec, f"{label}: MES Work Orders page lists it with the same status/qty",
           bool(row) and row["status"] == want["status"] and num(row["qty"]) == want["qty"] and num(row["produced_qty"]) == want["produced"],
           f"{row['status']} x{num(row['qty']):g}, late {row.get('late')}" if row else "not listed")
    if row and row.get("late"):
        record(sec, f"{label}: order is not late on the demo day", False,
               f"planned start {row.get('planned_start_date')} has passed, so the MES shows it as Late (DEMO-RUNBOOK.md section 6)", warn=True)

    swo = next((w for w in sched_wos if w.get("name") == spec["wo"]), None)
    record(sec, f"{label}: Scheduler shows the order with the same status/qty/BOM",
           bool(swo) and swo["status"] == want["status"] and num(swo["qty"]) == want["qty"]
           and num(swo["produced_qty"]) == want["produced"] and swo["bom_no"] == want["bom"],
           f"{swo['status']} x{num(swo['qty']):g}" if swo else "not in /api/work-orders")
    sjc = {j["name"]: (j.get("workstation"), j.get("status")) for j in sched_jcs if j.get("work_order") == spec["wo"]}
    want_sjc = {k: (v["workstation"], v["status"]) for k, v in jc_map.items() if k in open_jc}
    record(sec, f"{label}: Scheduler job cards match (station, status)", sjc == want_sjc, f"{sjc}" if sjc != want_sjc else f"{len(sjc)} job cards")

    fj = {j["jc"]: j for j in floor_jobs if j.get("wo") == spec["wo"]}
    fl_ok = set(fj) == open_jc and all(num(fj[k]["qty"]) == num(jc_map[k]["for_quantity"])
                                       and num(fj[k]["done"]) == num(jc_map[k]["total_completed_qty"]) for k in fj)
    record(sec, f"{label}: Copilot 3D floor shows the same job cards and quantities", fl_ok,
           f"floor {sorted(fj)} at {sorted({j['ws'] for j in fj.values()})}")

    if showcase_rows is None:
        record(sec, f"{label}: Metabase 'Go-Kart and drill orders' card", False, "card not found or failed")
    else:
        mrow = next((r for r in showcase_rows if r.get("Work order") == spec["wo"]), None)
        ok = bool(mrow) and mrow["Status"] == want["status"] and num(mrow["Qty"]) == want["qty"] \
            and num(mrow["Produced"]) == want["produced"] and mrow["BOM"] == want["bom"] \
            and mrow["Plant"] == PLANT_LABEL and int(mrow["Job cards"]) == len(jcs) \
            and set((mrow["Workstations"] or "").split(", ")) == {j["workstation"] for j in jcs}
        record(sec, f"{label}: Metabase Production Overview row matches", ok,
               f"{mrow['Plant']} | {mrow['Status']} | x{num(mrow['Qty']):g} | {mrow['Workstations']}" if mrow else "not in card")
    if queue_rows is not None:
        mq = {r["Job card"]: r["Workstation"] for r in queue_rows if r.get("Work order") == spec["wo"]}
        record(sec, f"{label}: Metabase job card queue matches", set(mq) == open_jc, f"{sorted(mq)}")


def sheet_ready(erp, spec, label):
    sec = "e2e"
    sheets = sorted(SHEETS.glob(f"{spec['wo']}_*.csv"))
    if not sheets:
        record(sec, f"{label}: barcode sheet demo-barcodes/work-orders/{spec['wo']}_*.csv", False,
               "missing; run mes/setup/export_shopfloor_labels.py for this order")
        return
    with open(sheets[0], newline="", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    wo = erp.get("Work Order", spec["wo"]) or {}
    src = wo.get("source_warehouse")
    record(sec, f"{label}: barcode sheet {sheets[0].name} is for this order", bool(rows) and
           all(r["work_order"] == spec["wo"] and num(r["wo_qty"]) == num(wo.get("qty")) for r in rows), f"{len(rows)} labels")
    batches = [r for r in rows if r["batch_no"]]
    serials = [r for r in rows if not r["batch_no"] and "ERPNext serial" in r["note"]]
    units = [r for r in rows if not r["batch_no"] and r not in serials]
    if serials:
        found = {s["name"]: s for s in erp.list("Serial No", [["name", "in", [r["barcode"] for r in serials]]],
                                                ["name", "item_code", "status", "warehouse"]) or []}
        bad = [r["barcode"] for r in serials if r["barcode"] not in found or found[r["barcode"]]["status"] != "Active"
               or found[r["barcode"]]["warehouse"] != src or found[r["barcode"]]["item_code"] != r["item_code"]]
        record(sec, f"{label}: {len(serials)} ERPNext serial labels Active in {src}", not bad, f"not ready {bad[:6]}" if bad else
               f"{serials[0]['barcode']} .. {serials[-1]['barcode']}")
    if units:
        found = {u["serial_no"]: u for u in erp.list("Tracked Item", [["serial_no", "in", [r["barcode"] for r in units]]],
                                                     ["serial_no", "item_code", "current_status", "current_warehouse"]) or []}
        bad = [r["barcode"] for r in units if r["barcode"] not in found or found[r["barcode"]]["current_status"] != "In Stock"
               or found[r["barcode"]]["current_warehouse"] != src or found[r["barcode"]]["item_code"] != r["item_code"]]
        record(sec, f"{label}: {len(units)} unit labels (serial = barcode) In Stock in {src}", not bad,
               f"not ready {bad[:6]}" if bad else f"{units[0]['barcode']} .. {units[-1]['barcode']}")
    if batches:
        found = {b["name"]: b for b in erp.list("Batch", [["name", "in", [r["batch_no"] for r in batches]]],
                                                ["name", "item", "batch_qty", "disabled"]) or []}
        bad = [r["batch_no"] for r in batches if r["batch_no"] not in found or found[r["batch_no"]]["disabled"]
               or found[r["batch_no"]]["item"] != r["item_code"] or num(found[r["batch_no"]]["batch_qty"]) < num(r["qty"])]
        record(sec, f"{label}: {len(batches)} batch labels hold enough stock", not bad,
               f"not ready {bad}" if bad else ", ".join(f"{b} {num(found[b]['batch_qty']):g}" for b in sorted(found)))


def e2e_plan(erp, sched_wos, showcase_rows):
    sec = "e2e"
    plan = erp.get("Production Plan", DRILL["plan"])
    if not plan:
        record(sec, f"Drill plan {DRILL['plan']} readable", False)
        return
    wos = erp.list("Work Order", [["production_plan", "=", DRILL["plan"]], ["docstatus", "<", 2]], ["name", "production_item", "status", "qty"]) or []
    want = {w["name"]: w["status"] for w in wos}
    record(sec, f"Drill plan {DRILL['plan']}: ERPNext {plan['status']}, {len(wos)} work orders", plan["docstatus"] == 1 and bool(wos),
           ", ".join(f"{w['name'][-5:]} {w['production_item']}" for w in wos))
    mes = (erp.method("mes_work_orders", plan=DRILL["plan"]) or {}).get("rows") or []
    got = {r["name"]: r["status"] for r in mes}
    record(sec, "Drill plan: MES Work Orders (plan filter) lists the same orders and statuses", got == want, "" if got == want else f"MES {got}")
    sw = {w["name"]: w["status"] for w in sched_wos if w.get("production_plan") == DRILL["plan"]}
    open_want = {k: v for k, v in want.items() if v not in ("Completed", "Closed", "Cancelled")}
    record(sec, "Drill plan: Scheduler shows the same open orders", sw == open_want, "" if sw == open_want else f"scheduler {sw}")
    if showcase_rows is not None:
        mb = {r["Work order"]: r["Status"] for r in showcase_rows if r.get("Production plan") == DRILL["plan"]}
        record(sec, "Drill plan: Metabase Production Overview lists the same orders", mb == want, "" if mb == want else f"metabase {mb}")


def check_e2e(erp, mb):
    header("Cross-app E2E: Go-Kart showcase and SHRDC drill (read-only)")
    if not erp.ok:
        record("e2e", "MES API key (mes/.secrets/appsmith-mes.env)", False, "missing")
        return
    s, sched_wos = http_json(f"{SCHED}/api/work-orders", timeout=60)
    s2, sched_jcs = http_json(f"{SCHED}/api/job-cards", timeout=60)
    record("e2e", "Scheduler work orders and job cards readable", s == 200 and s2 == 200 and isinstance(sched_wos, list),
           f"{len(sched_wos or [])} work orders, {len(sched_jcs or [])} job cards")
    s3, d = http_json(f"{HELPER}/floor/snapshot", timeout=60)
    floor_jobs = [dict(j, ws=w["name"]) for w in ((d or {}).get("message") or {}).get("ws") or [] for j in w.get("jobs") or []]
    showcase_rows = queue_rows = None
    if mb.session:
        cid = mb.card_by_name("Go-Kart and drill orders")
        showcase_rows = mb.card_rows(cid) if cid else None
        qid = mb.card_by_name("Job card queue")
        queue_rows = mb.card_rows(qid) if qid else None
    else:
        record("e2e", "Metabase admin sign-in (stack .env)", False, "cannot compare Metabase")
    e2e_order(erp, mb, GOKART, "Go-Kart", sched_wos or [], sched_jcs or [], floor_jobs, showcase_rows, queue_rows)
    e2e_order(erp, mb, DRILL, "Drill", sched_wos or [], sched_jcs or [], floor_jobs, showcase_rows, queue_rows)
    e2e_plan(erp, sched_wos or [], showcase_rows)
    sheet_ready(erp, GOKART, "Go-Kart")
    sheet_ready(erp, DRILL, "Drill")


def main():
    ap = argparse.ArgumentParser(description="Validate the SHRDC demo stack.")
    ap.add_argument("--stack-dir", default=r"F:\ERPNEXT\erpnextcomp_demo", help="erpnextcomp_demo repo (for metabase/provision.py and .env)")
    ap.add_argument("--only", help="comma list of sections: " + ",".join(SECTIONS))
    ap.add_argument("--skip", help="comma list of sections to skip")
    ap.add_argument("--quick", action="store_true", help="skip the slow sections (scan, metabase)")
    ap.add_argument("--expect-scan-tests", type=int, default=107)
    ap.add_argument("--json", help="write all results to this file")
    ap.add_argument("--wait", type=int, default=0, metavar="SECONDS",
                    help="first wait up to SECONDS for containers to be healthy and the apps to answer (after a restart)")
    ap.add_argument("--gokart-wo", default=GOKART["wo"], help="Go-Kart showcase work order (after a demo reset)")
    ap.add_argument("--drill-wo", default=DRILL["wo"], help="drill batch work order (after a demo reset)")
    ap.add_argument("--drill-plan", default=DRILL["plan"], help="drill production plan")
    args = ap.parse_args()
    GOKART["wo"], DRILL["wo"], DRILL["plan"] = args.gokart_wo, args.drill_wo, args.drill_plan
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    chosen = SECTIONS if not args.only else [s.strip() for s in args.only.split(",")]
    skip = set(s.strip() for s in (args.skip or "").split(",") if s.strip()) | (QUICK_SKIP if args.quick else set())
    chosen = [s for s in chosen if s not in skip]
    unknown = [s for s in chosen if s not in SECTIONS]
    if unknown:
        ap.error(f"unknown section(s): {unknown}")
    stack_dir = Path(args.stack_dir)
    stack_env = read_env(stack_dir / ".env")
    started = time.time()
    print(f"SHRDC demo validation  {time.strftime('%Y-%m-%d %H:%M:%S')}  sections: {', '.join(chosen)}")
    if args.wait:
        wait_ready(args.wait)
    erp = Erp()
    mb = Metabase(stack_env) if {"branding", "e2e"} & set(chosen) else None
    try:
        for section in chosen:
            try:
                if section == "containers":
                    check_containers()
                elif section == "endpoints":
                    check_endpoints()
                elif section == "data":
                    check_data()
                elif section == "scan":
                    check_scan(args.expect_scan_tests)
                elif section == "metabase":
                    check_metabase(stack_dir)
                elif section == "branding":
                    check_branding(erp, mb)
                elif section == "company":
                    check_company()
                elif section == "e2e":
                    check_e2e(erp, mb)
            except Exception as e:
                record(section, f"{section} section crashed", False, f"{type(e).__name__}: {e}")
    finally:
        if mb:
            mb.close()
    counts = {k: sum(1 for r in RESULTS if r["status"] == k) for k in ("PASS", "WARN", "FAIL")}
    verdict = "ALL GREEN" if counts["FAIL"] == 0 else "FAILED"
    print(paint(f"\n{verdict}: {counts['PASS']} pass, {counts['WARN']} warn, {counts['FAIL']} fail  ({time.time() - started:.0f}s)",
                "32" if counts["FAIL"] == 0 else "31"))
    for r in RESULTS:
        if r["status"] == "FAIL":
            print(f"  FAIL  [{r['section']}] {r['check']}  {r['detail']}")
    if args.json:
        Path(args.json).write_text(json.dumps({"summary": counts, "results": RESULTS}, indent=1), encoding="utf-8")
    sys.exit(0 if counts["FAIL"] == 0 else 1)


if __name__ == "__main__":
    main()
