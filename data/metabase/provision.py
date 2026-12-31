import argparse
import json
import os
import re
import secrets
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))

import content

DB_NAME_LABEL = "SHRDC ERPNext (read-only)"
USER_RE = re.compile(r"^[A-Za-z0-9_]{1,32}$")


class Report:
    def __init__(self):
        self.created = []
        self.updated = []
        self.unchanged = []
        self.archived = []

    def add(self, kind, what):
        getattr(self, kind).append(what)
        print(f"  {kind:<9} {what}")

    def changes(self):
        return len(self.created) + len(self.updated) + len(self.archived)


def read_env(path):
    values = {}
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            m = re.match(r"^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*?)\s*$", line)
            if m and not line.lstrip().startswith("#"):
                values[m.group(1)] = m.group(2)
    return values


def append_env(path, pairs):
    text = path.read_text(encoding="utf-8") if path.exists() else ""
    if text and not text.endswith("\n"):
        text += "\n"
    text += "\n# --- Metabase read-only reporting user (data/metabase/provision.py) ---\n"
    for k, v in pairs.items():
        text += f"{k}={v}\n"
    path.write_text(text, encoding="utf-8")


def docker(container, cmd, stdin=None):
    r = subprocess.run(
        ["docker", "exec", "-i", container, "bash", "-c", cmd],
        input=stdin, capture_output=True, text=True, encoding="utf-8",
    )
    if r.returncode != 0:
        raise SystemExit(f"docker exec {container} failed: {r.stderr.strip()}")
    return r.stdout


def sql(cfg, statements):
    return docker(cfg["db_container"], 'mariadb -uroot -p"$MARIADB_ROOT_PASSWORD" -N -B', statements)


def q(value):
    return "'" + value.replace("\\", "\\\\").replace("'", "''") + "'"


def site_db(cfg):
    if cfg.get("site_db"):
        return cfg["site_db"]
    raw = docker(cfg["bench_container"], f"cat /home/frappe/frappe-bench/sites/{cfg['site']}/site_config.json")
    return json.loads(raw)["db_name"]


def ensure_reporting_user(cfg, rep, dry):
    print("[2] MariaDB reporting user")
    user, pw, db = cfg["rep_user"], cfg["rep_pass"], cfg["site_db"]
    grantee = f"'{user}'@'%'"
    existing = sql(cfg, f"SELECT authentication_string = PASSWORD({q(pw)}) FROM mysql.user WHERE user = {q(user)} AND host = '%';").strip()
    if existing == "":
        if not dry:
            sql(cfg, f"CREATE USER {q(user)}@'%' IDENTIFIED BY {q(pw)};")
        rep.add("created", f"db user {user}@%")
    elif existing != "1":
        if not dry:
            sql(cfg, f"ALTER USER {q(user)}@'%' IDENTIFIED BY {q(pw)};")
        rep.add("updated", f"db user {user}@% password (from .env)")
    else:
        rep.add("unchanged", f"db user {user}@%")

    present = set(sql(cfg, f"SELECT table_name FROM information_schema.tables WHERE table_schema = {q(db)};").split("\n"))
    wanted = []
    for t in content.REPORTING_TABLES:
        if "tab" + t in present:
            wanted.append("tab" + t)
        else:
            print(f"  warning   table tab{t} not found, skipped")
    granted = set()
    if existing != "" or not dry:
        rows = sql(cfg, f"SELECT table_name, privilege_type FROM information_schema.table_privileges WHERE grantee = {q(grantee)} AND table_schema = {q(db)};")
        for line in rows.splitlines():
            if line.strip():
                tname, priv = line.split("\t")
                granted.add((tname, priv))
        schema_privs = sql(cfg, f"SELECT table_schema, privilege_type FROM information_schema.schema_privileges WHERE grantee = {q(grantee)};").strip()
        global_privs = sql(cfg, f"SELECT privilege_type FROM information_schema.user_privileges WHERE grantee = {q(grantee)} AND privilege_type <> 'USAGE';").strip()
        if schema_privs or global_privs:
            if not dry:
                sql(cfg, f"REVOKE ALL PRIVILEGES, GRANT OPTION FROM {q(user)}@'%';")
                granted = set()
            rep.add("updated", f"revoked schema/global privileges of {user} (it must only read whitelisted tables)")
    stmts = []
    for t in wanted:
        if (t, "SELECT") not in granted:
            stmts.append(f"GRANT SELECT ON `{db}`.`{t}` TO {q(user)}@'%';")
    extra = sorted({(t, p) for t, p in granted if t not in wanted or p != "SELECT"})
    for t, p in extra:
        stmts.append(f"REVOKE {p} ON `{db}`.`{t}` FROM {q(user)}@'%';")
    if stmts:
        if not dry:
            sql(cfg, "\n".join(stmts) + "\nFLUSH PRIVILEGES;")
        added = sum(1 for s in stmts if s.startswith("GRANT"))
        rep.add("updated", f"grants: +{added} SELECT, -{len(extra)} other ({len(wanted)} tables whitelisted)")
    else:
        rep.add("unchanged", f"grants: SELECT on {len(wanted)} whitelisted tables")


class Metabase:
    def __init__(self, base):
        self.base = base.rstrip("/")
        self.session = None

    def call(self, method, path, body=None, ok_404=False):
        data = None if body is None else json.dumps(body).encode("utf-8")
        req = urllib.request.Request(self.base + path, data=data, method=method)
        req.add_header("Content-Type", "application/json")
        if self.session:
            req.add_header("X-Metabase-Session", self.session)
        try:
            with urllib.request.urlopen(req, timeout=180) as r:
                raw = r.read().decode("utf-8")
        except urllib.error.HTTPError as e:
            if ok_404 and e.code == 404:
                return None
            detail = e.read().decode("utf-8", "replace")[:600]
            raise SystemExit(f"Metabase {method} {path} -> HTTP {e.code}: {detail}")
        return json.loads(raw) if raw.strip() else None

    def wait_healthy(self, seconds=600):
        end = time.time() + seconds
        while time.time() < end:
            try:
                with urllib.request.urlopen(self.base + "/api/health", timeout=5) as r:
                    if json.loads(r.read().decode("utf-8")).get("status") == "ok":
                        return
            except Exception:
                pass
            time.sleep(3)
        raise SystemExit(f"Metabase is not healthy at {self.base}")


def ensure_admin(mb, cfg, rep, dry):
    print("[3] Metabase admin session")
    props = mb.call("GET", "/api/session/properties")
    if not props.get("has-user-setup"):
        if dry:
            rep.add("created", f"admin {cfg['admin_email']} (first-run setup)")
            return False
        mb.call("POST", "/api/setup", {
            "token": props["setup-token"],
            "user": {"email": cfg["admin_email"], "password": cfg["admin_password"],
                     "first_name": "Demo", "last_name": "Admin", "site_name": "SHRDC Analytics"},
            "prefs": {"site_name": "SHRDC Analytics", "site_locale": "en", "allow_tracking": False},
        })
        rep.add("created", f"admin {cfg['admin_email']} (first-run setup)")
    s = mb.call("POST", "/api/session", {"username": cfg["admin_email"], "password": cfg["admin_password"]})
    mb.session = s["id"]
    rep.add("unchanged", f"signed in as {cfg['admin_email']}")
    return True


def ensure_database(mb, cfg, rep, dry):
    print("[4] Metabase data source")
    want = {"host": cfg["db_host"], "port": cfg["db_port"], "dbname": cfg["site_db"], "user": cfg["rep_user"]}
    dbs = mb.call("GET", "/api/database")
    dbs = dbs["data"] if isinstance(dbs, dict) else dbs
    found = next((d for d in dbs if d["name"] == DB_NAME_LABEL), None)
    details = dict(want, password=cfg["rep_pass"], ssl=False, **{"tunnel-enabled": False})
    if not found:
        if dry:
            rep.add("created", f"data source '{DB_NAME_LABEL}'")
            return None
        d = mb.call("POST", "/api/database", {
            "engine": "mysql", "name": DB_NAME_LABEL, "details": details,
            "is_full_sync": True, "auto_run_queries": True, "refingerprint": False,
        })
        rep.add("created", f"data source '{DB_NAME_LABEL}' id={d['id']} as {cfg['rep_user']}")
        mb.call("POST", f"/api/database/{d['id']}/sync_schema")
        return d["id"]
    cur = found.get("details") or {}
    have = {"host": cur.get("host"), "port": cur.get("port"), "dbname": cur.get("dbname") or cur.get("db"), "user": cur.get("user")}
    if have != want or cfg["rotate"]:
        if not dry:
            mb.call("PUT", f"/api/database/{found['id']}", {"engine": "mysql", "name": DB_NAME_LABEL, "details": details})
        rep.add("updated", f"data source '{DB_NAME_LABEL}' id={found['id']} connection")
    else:
        rep.add("unchanged", f"data source '{DB_NAME_LABEL}' id={found['id']}")
    return found["id"]


def find_collection(mb, name, parent_id):
    for c in mb.call("GET", "/api/collection"):
        if c.get("archived") or c.get("personal_owner_id") or not isinstance(c.get("id"), int):
            continue
        loc = c.get("location") or "/"
        pid = None if loc == "/" else int(loc.strip("/").split("/")[-1])
        if c["name"] == name and pid == parent_id:
            return c
    return None


def ensure_collection(mb, name, description, parent_id, rep, dry):
    c = find_collection(mb, name, parent_id)
    if not c:
        if dry:
            rep.add("created", f"collection '{name}'")
            return None
        body = {"name": name, "description": description}
        if parent_id:
            body["parent_id"] = parent_id
        c = mb.call("POST", "/api/collection", body)
        rep.add("created", f"collection '{name}' id={c['id']}")
        return c["id"]
    if (c.get("description") or "") != description:
        if not dry:
            mb.call("PUT", f"/api/collection/{c['id']}", {"description": description})
        rep.add("updated", f"collection '{name}' id={c['id']} description")
    else:
        rep.add("unchanged", f"collection '{name}' id={c['id']}")
    return c["id"]


def native_sql(card):
    dq = card.get("dataset_query") or {}
    if "stages" in dq:
        return (dq["stages"][0] or {}).get("native")
    return (dq.get("native") or {}).get("query")


def card_db(card):
    return (card.get("dataset_query") or {}).get("database")


def items(mb, coll_id, model):
    r = mb.call("GET", f"/api/collection/{coll_id}/items?models={model}")
    return r["data"] if isinstance(r, dict) else r


def ensure_cards(mb, cards, coll_ids, db_id, rep, dry):
    print("[6] SQL questions")
    ids = {}
    by_coll = {}
    for key, cid in coll_ids.items():
        by_coll[key] = {i["name"]: i for i in items(mb, cid, "card")} if cid else {}
    wanted_names = {k: set() for k in coll_ids}
    for c in cards:
        wanted_names[c["collection"]].add(c["name"])
        cid = coll_ids[c["collection"]]
        viz = c.get("viz", {})
        body = {
            "name": c["name"], "display": c["display"], "collection_id": cid, "type": "question",
            "dataset_query": {"database": db_id, "type": "native", "native": {"query": c["sql"], "template-tags": {}}},
            "visualization_settings": viz,
        }
        hit = by_coll[c["collection"]].get(c["name"])
        if not hit:
            if dry:
                rep.add("created", f"question '{c['name']}'")
                ids[c["key"]] = None
                continue
            made = mb.call("POST", "/api/card", body)
            ids[c["key"]] = made["id"]
            rep.add("created", f"question '{c['name']}' id={made['id']}")
            continue
        cur = mb.call("GET", f"/api/card/{hit['id']}")
        cur_viz = cur.get("visualization_settings") or {}
        same = (
            native_sql(cur) == c["sql"] and card_db(cur) == db_id and cur.get("display") == c["display"]
            and cur.get("collection_id") == cid and all(cur_viz.get(k) == v for k, v in viz.items())
            and not cur.get("archived")
        )
        ids[c["key"]] = cur["id"]
        if same:
            rep.add("unchanged", f"question '{c['name']}' id={cur['id']}")
        else:
            if not dry:
                mb.call("PUT", f"/api/card/{cur['id']}", dict(body, visualization_settings=dict(cur_viz, **viz)))
            rep.add("updated", f"question '{c['name']}' id={cur['id']}")
    for key, existing in by_coll.items():
        for name, it in existing.items():
            if name not in wanted_names[key]:
                if not dry:
                    mb.call("PUT", f"/api/card/{it['id']}", {"archived": True})
                rep.add("archived", f"question '{name}' id={it['id']} (no longer in content.py)")
    return ids


def ensure_dashboards(mb, dashboards, root_id, card_ids, rep, dry):
    print("[7] Dashboards")
    existing = {i["name"]: i for i in items(mb, root_id, "dashboard")} if root_id else {}
    out = {}
    for d in dashboards:
        hit = existing.get(d["name"])
        if not hit:
            if dry:
                rep.add("created", f"dashboard '{d['name']}'")
                continue
            hit = mb.call("POST", "/api/dashboard", {"name": d["name"], "description": d["description"], "collection_id": root_id})
            rep.add("created", f"dashboard '{d['name']}' id={hit['id']}")
            cur = mb.call("GET", f"/api/dashboard/{hit['id']}")
            fresh = True
        else:
            cur = mb.call("GET", f"/api/dashboard/{hit['id']}")
            fresh = False
        out[d["key"]] = cur["id"]
        want = sorted((card_ids[k], r, c, w, h) for k, r, c, w, h in d["cards"])
        have = sorted((dc["card_id"], dc["row"], dc["col"], dc["size_x"], dc["size_y"]) for dc in cur.get("dashcards", []))
        meta_same = (
            (cur.get("description") or "") == d["description"] and cur.get("width") == "full"
            and not cur.get("archived") and cur.get("enable_embedding") is True and not cur.get("embedding_params")
        )
        if want == have and meta_same:
            rep.add("unchanged", f"dashboard '{d['name']}' id={cur['id']} ({len(want)} cards)")
            continue
        if dry:
            rep.add("updated", f"dashboard '{d['name']}' id={cur['id']}")
            continue
        reuse = {}
        for dc in cur.get("dashcards", []):
            reuse.setdefault(dc["card_id"], []).append(dc["id"])
        dashcards = []
        new_id = -1
        for k, r, c, w, h in d["cards"]:
            cid = card_ids[k]
            if reuse.get(cid):
                dcid = reuse[cid].pop(0)
            else:
                dcid = new_id
                new_id -= 1
            dashcards.append({"id": dcid, "card_id": cid, "row": r, "col": c, "size_x": w, "size_y": h,
                              "series": [], "parameter_mappings": [], "visualization_settings": {}})
        mb.call("PUT", f"/api/dashboard/{cur['id']}", {
            "description": d["description"], "width": "full", "archived": False,
            "enable_embedding": True, "embedding_params": {},
            "dashcards": dashcards, "tabs": cur.get("tabs") or [],
        })
        if not fresh:
            rep.add("updated", f"dashboard '{d['name']}' id={cur['id']} ({len(dashcards)} cards)")
    return out


def check_cards(mb, cards, card_ids):
    print("[8] Running every question (read-only check)")
    failed = 0
    for c in cards:
        cid = card_ids.get(c["key"])
        if not cid:
            continue
        r = mb.call("POST", f"/api/card/{cid}/query", {})
        if r.get("status") != "completed":
            failed += 1
            print(f"  FAILED    {c['name']}: {str(r.get('error'))[:300]}")
            continue
        rows = r["data"]["rows"]
        sample = rows[0][0] if rows and c["display"] == "scalar" else f"{len(rows)} rows"
        print(f"  ok        {c['name']}: {sample}")
    return failed


def main():
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    ap =argparse.ArgumentParser(description="Provision the SHRDC demo content in Metabase (idempotent).")
    ap.add_argument("--dry-run", action="store_true", help="show what would change, change nothing")
    ap.add_argument("--rotate-password", action="store_true", help="generate a new reporting password, store it in .env and push it to MariaDB and Metabase")
    ap.add_argument("--no-check", action="store_true", help="skip running every question at the end")
    ap.add_argument("--env-file", default=str(ROOT / ".env"))
    args = ap.parse_args()

    env_path = Path(args.env_file)
    env = read_env(env_path)
    get = lambda k, d=None: os.environ.get(k) or env.get(k) or d
    cfg = {
        "base": get("METABASE_URL", f"http://localhost:{get('METABASE_PORT', '3005')}"),
        "db_container": get("METABASE_DB_CONTAINER", "comp_demo-db-1"),
        "bench_container": get("METABASE_BENCH_CONTAINER", "comp_demo-bench-1"),
        "site": get("SITE_NAME", "frontend"),
        "site_db": get("METABASE_ERPNEXT_DB_OVERRIDE"),
        "db_host": get("METABASE_REPORTING_DB_HOST", "db"),
        "db_port": int(get("METABASE_REPORTING_DB_PORT", "3306")),
        "rep_user": get("METABASE_REPORTING_DB_USER", "shrdc_reporting"),
        "rep_pass": get("METABASE_REPORTING_DB_PASS"),
        "admin_email": get("METABASE_ADMIN_EMAIL", "admin@demo.local"),
        "admin_password": get("METABASE_ADMIN_PASSWORD"),
        "plant_company": get("METABASE_PLANT_COMPANY", "Voltra Power Tools Sdn Bhd"),
        "plant_abbr": get("METABASE_PLANT_ABBR", "VPT"),
        "plant_label": get("METABASE_PLANT_LABEL", "SHRDC P1 Shah Alam"),
        "rotate": args.rotate_password,
    }
    if not USER_RE.match(cfg["rep_user"]):
        raise SystemExit("METABASE_REPORTING_DB_USER may only contain letters, digits and _")
    if not cfg["admin_password"]:
        raise SystemExit(f"METABASE_ADMIN_PASSWORD is not set in {env_path}")

    rep = Report()
    dry = args.dry_run
    print(f"[1] Config: Metabase {cfg['base']}, env {env_path}{'  (dry run)' if dry else ''}")
    if not cfg["rep_pass"] or args.rotate_password:
        cfg["rep_pass"] = secrets.token_urlsafe(24)
        if dry:
            rep.add("created", f"METABASE_REPORTING_DB_PASS in {env_path.name}")
        else:
            if args.rotate_password and "METABASE_REPORTING_DB_PASS" in env:
                text = env_path.read_text(encoding="utf-8")
                text = re.sub(r"(?m)^(\s*METABASE_REPORTING_DB_PASS\s*=).*$", lambda m: m.group(1) + cfg["rep_pass"], text)
                env_path.write_text(text, encoding="utf-8")
                rep.add("updated", f"METABASE_REPORTING_DB_PASS in {env_path.name}")
            else:
                pairs = {"METABASE_REPORTING_DB_PASS": cfg["rep_pass"]}
                if "METABASE_REPORTING_DB_USER" not in env:
                    pairs = {"METABASE_REPORTING_DB_USER": cfg["rep_user"], **pairs}
                append_env(env_path, pairs)
                rep.add("created", f"METABASE_REPORTING_DB_PASS in {env_path.name} (git-ignored)")
    cfg["site_db"] = site_db(cfg)
    print(f"  site DB   {cfg['site_db']}")

    ensure_reporting_user(cfg, rep, dry)

    mb = Metabase(cfg["base"])
    mb.wait_healthy()
    if not ensure_admin(mb, cfg, rep, dry):
        print("Dry run stops here: Metabase has no admin yet.")
        return
    db_id = ensure_database(mb, cfg, rep, dry)

    print("[5] Collections")
    root_id = ensure_collection(mb, content.ROOT_COLLECTION, content.ROOT_DESCRIPTION, None, rep, dry)
    coll_ids = {}
    for key, (name, desc) in content.SUB_COLLECTIONS.items():
        coll_ids[key] = ensure_collection(mb, name, desc, root_id, rep, dry) if root_id else None
        if root_id is None:
            rep.add("created", f"collection '{name}'")

    cards, dashboards = content.build(cfg["plant_company"], cfg["plant_abbr"], cfg["plant_label"])
    card_ids = ensure_cards(mb, cards, coll_ids, db_id, rep, dry)
    dash_ids = ensure_dashboards(mb, dashboards, root_id, card_ids, rep, dry)

    failed = 0 if (dry or args.no_check) else check_cards(mb, cards, card_ids)

    print()
    print(f"Summary: {len(rep.created)} created, {len(rep.updated)} updated, {len(rep.archived)} archived, {len(rep.unchanged)} unchanged"
          + (f", {failed} questions FAILED" if failed else ""))
    for key, did in dash_ids.items():
        print(f"  {cfg['base']}/dashboard/{did}")
    if failed:
        sys.exit(1)


if __name__ == "__main__":
    main()
