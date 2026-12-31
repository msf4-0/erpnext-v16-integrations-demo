#!/usr/bin/env python3
"""Install/verify comp_demo apps on the bench site. Python only, stdlib only.

Host (Windows/Linux):
    python ops/scripts/install_apps.py --container comp_demo-bench-1 --site frontend
    python ops/scripts/install_apps.py --container comp_demo-bench-1 --site frontend --verify-only
    python ops/scripts/install_apps.py --container comp_demo-bench-1 --site frontend --skip-optional-apps
    python ops/scripts/install_apps.py --container comp_demo-bench-1 --site frontend --include mes_oee

Optional apps (mes_oee by default) never fail the run:
  - source missing or install failed -> WARN + deferred, exit code stays 0
  - --skip-optional-apps skips them even if present
  - after adding apps/mes_oee to the bench, rerun with --include mes_oee
"""
from __future__ import annotations

import argparse
import json
import os
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

DEFAULT_APPS = ("frappe", "erpnext", "barcode_shrdc", "shopify",
                "item_tracking", "metabase_integration", "my_invois")
DEFAULT_OPTIONAL = ("mes_oee",)
DEFAULT_BENCH_DIR = "/home/frappe/frappe-bench"
DEFAULT_LIST_FILE = "/usr/local/bin/comp-demo-apps.list"
SCRIPT_IN_CONTAINER = "/tmp/install_apps.py"

INSTALLED_SNIPPET = r'''
import json, os, sys
import frappe
site = sys.argv[1]
os.chdir("sites")
frappe.init(site=site, sites_path=".")
frappe.connect()
try:
    apps = frappe.get_installed_apps()
finally:
    frappe.destroy()
print(json.dumps(list(apps)))
'''

PRUNE_INSTALLED_SNIPPET = r'''
import json, os, sys
import frappe
site = sys.argv[1]
remove = set(sys.argv[2:])
os.chdir("sites")
frappe.init(site=site, sites_path=".")
frappe.connect()
try:
    installed = list(frappe.get_installed_apps())
    kept = [a for a in installed if a not in remove]
    if kept != installed:
        frappe.db.set_global("installed_apps", json.dumps(kept))
        for app in remove:
            frappe.db.delete("Installed Application", {"app_name": app})
        frappe.db.commit()
    print(json.dumps(kept))
finally:
    frappe.destroy()
'''

DOCTYPE_SNIPPET = r'''
import glob, json, os, sys
import frappe
site = sys.argv[1]
os.chdir("sites")
frappe.init(site=site, sites_path=".")
frappe.connect()
missing = []
try:
    for app in sys.argv[2:]:
        for path in sorted(glob.glob(f"../apps/{app}/{app}/*/doctype/*/*.json")):
            stem = os.path.splitext(os.path.basename(path))[0]
            if os.path.basename(os.path.dirname(path)) != stem:
                continue
            try:
                with open(path) as handle:
                    meta = json.load(handle)
            except Exception:
                continue
            if meta.get("doctype") != "DocType" or not meta.get("name"):
                continue
            if not frappe.db.exists("DocType", meta["name"]):
                missing.append(f"{app}:{meta['name']}")
finally:
    frappe.destroy()
print("\n".join(missing))
'''

IMPORT_SNIPPET = r'''
import importlib, sys
bad = []
for app in sys.argv[1:]:
    try:
        importlib.import_module(app)
    except Exception as exc:
        bad.append(f"{app}: {exc!r}")
if bad:
    print("IMPORT FAILED: " + "; ".join(bad), file=sys.stderr)
    sys.exit(1)
print("import ok: " + ", ".join(sys.argv[1:]))
'''


def names(value):
    out = []
    for tok in (value or "").replace(",", " ").split():
        if tok not in out:
            out.append(tok)
    return out


def say(msg):
    print(msg, flush=True)


def warn(msg):
    print("WARN " + msg, flush=True)


def err(msg):
    print("ERROR " + msg, flush=True)


def run(argv, cwd=None, capture=False):
    try:
        return subprocess.run(argv, cwd=str(cwd) if cwd else None,
                              text=True, capture_output=capture)
    except OSError as exc:
        return subprocess.CompletedProcess(argv, 127, "", str(exc))


def resolve_apps():
    if os.environ.get("INSTALL_APPS", "").strip():
        return names(os.environ["INSTALL_APPS"])
    list_file = Path(os.environ.get("APPS_LIST_FILE") or DEFAULT_LIST_FILE)
    if list_file.is_file():
        apps = names(list_file.read_text(encoding="utf-8", errors="replace"))
        if not apps:
            raise RuntimeError(
                f"{list_file} exists but is empty - the image build did not "
                "resolve a valid app selection.")
        return apps
    return list(DEFAULT_APPS)


def bench_exe(bench_dir):
    for path in (shutil.which("bench"),
                 str(Path(bench_dir) / "env/bin/bench"),
                 "/usr/local/bin/bench", "/usr/bin/bench",
                 "/home/frappe/.local/bin/bench"):
        if path and Path(path).is_file() and os.access(path, os.X_OK):
            return path
    return "bench"


def db_apps(bench_dir, site):
    proc = run([sys.executable, "-c", INSTALLED_SNIPPET, site],
               cwd=bench_dir, capture=True)
    raw = (proc.stdout or "").strip()
    if proc.returncode != 0:
        detail = ((proc.stderr or "") + "\n" + raw).strip().splitlines()
        err("could not read installed apps from the site database: " +
            (detail[-1] if detail else f"rc={proc.returncode}"))
        return []
    try:
        value = json.loads(raw.splitlines()[-1] if raw else "[]")
        if isinstance(value, list):
            return [str(a) for a in value]
    except json.JSONDecodeError:
        pass
    err("unexpected frappe.get_installed_apps output: " +
        (raw[-300:] or "<empty>"))
    return []


def run_bench(bench, bench_dir, bench_args, capture=False):
    proc = run([bench, *bench_args], cwd=bench_dir, capture=capture)
    if proc.returncode in (126, 127) and os.path.exists("/bin/bash"):
        command = ("cd " + shlex.quote(str(bench_dir)) + " && bench " +
                   " ".join(shlex.quote(a) for a in bench_args) + " < /dev/null")
        proc = run(["bash", "-lc", command], capture=capture)
    return proc


def pth_dir(bench_dir):
    env_dir = Path(bench_dir) / "env"
    if not env_dir.is_dir():
        return None
    for path in env_dir.rglob("frappe.pth"):
        return path.parent
    return None


def register_app(bench_dir, app):
    changed = False
    for rel in ("apps.txt", "sites/apps.txt"):
        path = Path(bench_dir) / rel
        text = path.read_text(encoding="utf-8") if path.is_file() else ""
        entries = [ln.strip() for ln in text.splitlines()]
        if app in entries:
            continue
        if text and not text.endswith(("\n", "\r")):
            text += "\n"
        text += app + "\n"
        path.write_text(text, encoding="utf-8")
        if rel == "sites/apps.txt":
            changed = True
    return changed


def remove_from_apps_txt(bench_dir, app):
    changed = False
    for rel in ("apps.txt", "sites/apps.txt"):
        path = Path(bench_dir) / rel
        if not path.is_file():
            continue
        lines = path.read_text(encoding="utf-8").splitlines()
        kept = [ln for ln in lines if ln.strip() != app]
        if len(kept) == len(lines):
            continue
        path.write_text("\n".join(kept) + ("\n" if kept else ""),
                        encoding="utf-8")
        if rel == "sites/apps.txt":
            changed = True
    return changed


def prune_missing_sources(bench_dir, site):
    """Drop apps.txt entries whose apps/<app> directory is missing.

    Must run before any frappe.init()/bench call: frappe scans these files and
    imports every listed app, so a stale entry crashes with ModuleNotFoundError
    before the optional-app skip logic can run.
    """
    removed = []
    rels = ("apps.txt", "sites/apps.txt", f"sites/{site}/apps.txt")
    for rel in rels:
        path = Path(bench_dir) / rel
        if not path.is_file():
            continue
        lines = path.read_text(encoding="utf-8").splitlines()
        keep = []
        for line in lines:
            app = line.strip()
            if (app and app not in ("frappe", "erpnext")
                    and not (Path(bench_dir) / "apps" / app).is_dir()):
                if app not in removed:
                    removed.append(app)
                    warn(f"app '{app}' is listed in {rel} but apps/{app} is "
                         "missing - removed the stale entry")
                continue
            keep.append(line)
        if len(keep) != len(lines):
            path.write_text("\n".join(keep) + ("\n" if keep else ""),
                            encoding="utf-8")
    return removed


def prune_installed_apps(bench_dir, site, apps):
    if not apps:
        return None
    proc = run([sys.executable, "-c", PRUNE_INSTALLED_SNIPPET, site, *apps],
               cwd=bench_dir, capture=True)
    if proc.returncode != 0:
        detail = ((proc.stderr or "") + "\n" + (proc.stdout or "")).strip().splitlines()
        err("could not remove stale installed app record(s): " +
            (detail[-1] if detail else f"rc={proc.returncode}"))
        return None
    try:
        return json.loads((proc.stdout or "").strip().splitlines()[-1])
    except (json.JSONDecodeError, IndexError):
        return None


def missing_doctypes(bench_dir, site, apps):
    if not apps:
        return [], True
    proc = run([sys.executable, "-c", DOCTYPE_SNIPPET, site, *apps],
               cwd=bench_dir, capture=True)
    if proc.returncode != 0:
        return [], False
    missing = [ln.strip() for ln in (proc.stdout or "").splitlines()
               if ln.strip() and ":" in ln]
    return missing, True


def run_inside(args):
    bench_dir = Path(args.bench_dir)
    site = str(args.site).strip()
    bench = bench_exe(bench_dir)
    optional = set(names(" ".join(args.optional))
                   or names(os.environ.get("OPTIONAL_APPS", ""))
                   or DEFAULT_OPTIONAL)
    skip_optional = args.skip_optional_apps or \
        os.environ.get("SKIP_OPTIONAL_APPS", "0") == "1"
    skip_names = set(names(os.environ.get("SKIP_APPS", "")))

    if not (bench_dir / "sites" / site / "site_config.json").is_file():
        err(f"site '{site}' does not exist (no sites/{site}/site_config.json).")
        return 1
    try:
        apps = resolve_apps()
    except RuntimeError as exc:
        err(str(exc))
        return 1
    for extra in names(" ".join(args.include)):
        if extra not in apps:
            apps.append(extra)

    active, deferred, failed, missing_optional = [], [], [], []
    stale_listed = prune_missing_sources(bench_dir, site)
    for app in stale_listed:
        if app in optional:
            warn(f"optional app '{app}' removed from apps.txt (source missing) "
                 "- install it later")
            if not any(a == app for a, _ in deferred):
                deferred.append((app, "source not available (removed stale apps.txt entry)"))
    for app in apps:
        is_optional = app in optional
        if app in skip_names:
            say(f"-- skip: {app} (in SKIP_APPS)")
            if is_optional:
                deferred.append((app, "skipped by SKIP_APPS"))
            continue
        if is_optional and skip_optional:
            warn(f"optional app '{app}' skipped by request (--skip-optional-apps)")
            deferred.append((app, "skipped by request"))
            continue
        if not (bench_dir / "apps" / app).is_dir():
            if is_optional:
                warn(f"optional app '{app}' is not available at apps/{app} "
                     "- skipping; install it later")
                deferred.append((app, "source not available"))
                missing_optional.append(app)
                continue
            err(f"source for '{app}' is missing at apps/{app} - the bench "
                "image is incomplete.")
            failed.append(app)
            continue
        active.append(app)

    db_list = db_apps(bench_dir, site)
    if not db_list:
        err(f"could not determine installed apps for site '{site}' - "
            "see the error above.")
        return 1
    say("-- installed before this run: " + " ".join(db_list))

    db_missing = [a for a in db_list
                  if a not in ("frappe", "erpnext")
                  and not (bench_dir / "apps" / a).is_dir()]
    for app in db_missing:
        if app in optional:
            warn(f"optional app '{app}' is recorded as installed on {site} "
                 f"but apps/{app} is missing")
            if not any(a == app for a, _ in deferred):
                deferred.append((app, "source not available (stale DB entry)"))
        else:
            warn(f"app '{app}' is recorded as installed on {site} but "
                 f"apps/{app} is missing")
    if not args.verify_only:
        removable = [a for a in db_missing if a in optional]
        if removable:
            pruned = prune_installed_apps(bench_dir, site, removable)
            if pruned is None:
                failed.append("installed-apps-cleanup")
            else:
                db_list = pruned
                say("-- removed missing optional app(s) from installed_apps: " +
                    " ".join(removable))

    apps_txt_changed = False
    for app in active:
        if register_app(bench_dir, app):
            apps_txt_changed = True
    for app in missing_optional:
        if remove_from_apps_txt(bench_dir, app):
            apps_txt_changed = True
    if apps_txt_changed:
        say("-- sites/apps.txt was missing apps - a migrate will re-sync them")

    sp = pth_dir(bench_dir)
    to_install = []
    for app in active:
        is_optional = app in optional
        if app in db_list:
            say(f"-- present: {app}")
            continue
        if args.verify_only:
            msg = f"app '{app}' is not installed on {site}"
            if is_optional:
                warn(msg + " (verify-only)")
                deferred.append((app, "not installed (verify-only)"))
            else:
                err(msg)
                failed.append(app)
            continue
        say(f"-- installing: {app}")
        if sp is not None:
            try:
                (sp / f"{app}.pth").write_text(
                    str(bench_dir / "apps" / app) + "\n", encoding="utf-8")
            except OSError as exc:
                warn(f"could not write {app}.pth: {exc}")
        proc = run_bench(bench, bench_dir, ["--site", site, "install-app", app])
        if proc.returncode != 0:
            msg = f"'bench install-app {app}' failed"
            if is_optional:
                warn(msg + " - optional app deferred")
                deferred.append((app, msg))
            else:
                err(msg + ".")
                failed.append(app)
            continue
        to_install.append(app)
        fresh = db_apps(bench_dir, site)
        if app not in fresh:
            msg = f"'{app}' is not in tabInstalled Application after install-app"
            if is_optional:
                warn(msg + " - optional app deferred")
                deferred.append((app, msg))
            else:
                err(msg + ".")
                failed.append(app)
        else:
            db_list = fresh

    deferred_names = {app for app, _ in deferred}
    check_apps = [a for a in active if a in db_list
                  and a not in deferred_names and a not in ("frappe", "erpnext")]
    missing_before, checked = missing_doctypes(bench_dir, site, check_apps)
    if not checked:
        warn("could not compare app DocTypes with the site")
    elif missing_before:
        say("-- DocTypes missing from the site (installed but never synced, or deleted as orphans):")
        for item in missing_before:
            say("     " + item)

    if not args.verify_only:
        reasons = []
        if to_install:
            reasons.append("installed:" + " ".join(to_install))
        if apps_txt_changed:
            reasons.append("apps.txt-updated")
        if missing_before:
            reasons.append("missing-doctypes")
        if not checked:
            reasons.append("doctype-check-failed")
        if os.environ.get("FORCE_MIGRATE", "0") == "1":
            reasons.append("FORCE_MIGRATE")
        if reasons:
            say("== migrate (once; reason: " + " ".join(reasons) + " ) ==")
            proc = run_bench(bench, bench_dir,
                             ["--site", site, "migrate", "--skip-search-index"])
            if proc.returncode != 0:
                err("'bench migrate' failed after installing apps.")
                failed.append("migrate")
            run_bench(bench, bench_dir, ["--site", site, "clear-cache"], capture=True)
            run_bench(bench, bench_dir, ["--site", site, "clear-website-cache"], capture=True)
        else:
            say("== apps installed, registered and synced - migrate skipped ==")

        db_list = db_apps(bench_dir, site)
        check_after = [a for a in active if a in db_list
                       and a not in deferred_names and a not in ("frappe", "erpnext")]
        missing_after, checked_after = missing_doctypes(bench_dir, site, check_after)
        if missing_after:
            err(f"these app DocTypes are still missing from '{site}' after migrate:")
            for item in missing_after:
                say("     " + item)
            failed.append("doctypes")
        elif checked_after and check_after:
            say("-- every DocType shipped by:" +
                "".join(" " + a for a in check_after) + " is present on the site")

        try:
            cfg_path = bench_dir / "sites" / site / "site_config.json"
            cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
            if cfg.get("installed_apps") != db_list:
                cfg["installed_apps"] = db_list
                cfg_path.write_text(json.dumps(cfg, indent=1), encoding="utf-8")
                say("site_config: installed_apps -> " + " ".join(db_list))
                run_bench(bench, bench_dir, ["--site", site, "clear-cache"], capture=True)
            else:
                say("site_config: installed_apps already current")
        except Exception as exc:
            err(f"could not synchronise installed_apps in site_config.json: {exc}")
            failed.append("site-config")
    else:
        if missing_before:
            err(f"{len(missing_before)} app DocType(s) missing on {site} (verify-only)")
            failed.append("doctypes")
        say("== verify-only: no changes made ==")

    db_list = db_apps(bench_dir, site)
    say("-- installed (db): " + " ".join(db_list))
    for app in active:
        if app in deferred_names:
            continue
        if app not in db_list:
            if app in optional:
                warn(f"optional app '{app}' is not installed on {site}")
                deferred.append((app, "not installed"))
            else:
                err(f"{app} is NOT installed on {site}")
                failed.append(app)

    import_apps = [a for a in active if a not in deferred_names and a in db_list]
    if import_apps:
        proc = run([sys.executable, "-c", IMPORT_SNIPPET, *import_apps],
                   cwd=bench_dir, capture=True)
        if proc.returncode != 0:
            detail = ((proc.stderr or "") + (proc.stdout or "")).strip().splitlines()
            err("app import failed: " +
                (detail[-1] if detail else f"rc={proc.returncode}"))
            failed.append("import")
        else:
            say("import ok: " + ", ".join(import_apps))

    if deferred:
        say("== deferred optional apps ==")
        for app, reason in deferred:
            say(f"  WARN {app}: {reason}. Install it later, then re-run this step.")
    if failed:
        problems = list(dict.fromkeys(failed))
        err("install-apps finished INCOMPLETE. Failed: " + ", ".join(problems))
        return 1
    say(f"== install-apps: done - required apps installed on '{site}' ==")
    return 0


def run_host(args):
    script = Path(__file__).resolve()
    container = args.container
    for argv in (
        ["docker", "cp", str(script), f"{container}:{SCRIPT_IN_CONTAINER}"],
        ["docker", "exec", "-u", "root", container,
         "chown", "frappe:frappe", SCRIPT_IN_CONTAINER],
    ):
        proc = subprocess.run(argv, text=True, capture_output=True)
        if proc.returncode != 0:
            err(" ".join(argv) + " failed: " +
                ((proc.stderr or proc.stdout or "").strip()[:400]))
            return 1
    cmd = ["docker", "exec", "-u", "frappe", "-w", args.bench_dir,
           "-e", "HOME=/home/frappe", "-e", "PYTHONDONTWRITEBYTECODE=1",
           container, f"{args.bench_dir}/env/bin/python", SCRIPT_IN_CONTAINER,
           "--inside", "--bench-dir", args.bench_dir, "--site", args.site]
    if args.verify_only:
        cmd.append("--verify-only")
    if args.skip_optional_apps:
        cmd.append("--skip-optional-apps")
    for app in args.optional:
        cmd += ["--optional", app]
    for app in args.include:
        cmd += ["--include", app]
    return subprocess.run(cmd).returncode


def build_parser():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--container", help="bench container name (host mode)")
    parser.add_argument("--site", default=os.environ.get("SITE_NAME", "frontend"))
    parser.add_argument("--bench-dir", default=os.environ.get("BENCH_DIR", DEFAULT_BENCH_DIR))
    parser.add_argument("--optional", action="append", default=[],
                        help="optional app name (repeatable; default mes_oee)")
    parser.add_argument("--include", action="append", default=[],
                        help="extra app(s) to consider, e.g. --include mes_oee")
    parser.add_argument("--verify-only", action="store_true")
    parser.add_argument("--skip-optional-apps", action="store_true")
    parser.add_argument("--inside", action="store_true", help=argparse.SUPPRESS)
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    if args.inside:
        return run_inside(args)
    if not args.container:
        err("--container is required on the host")
        return 2
    return run_host(args)


if __name__ == "__main__":
    raise SystemExit(main())
