"""The install pipeline: ordered steps executed by `install`.

The sequence deliberately mirrors infra/scripts/linux/up-linux.sh (the
verified bring-up) step for step, with two additions the launchers could not
offer: the selection is written to .env / compose/stack.local.yml first, and
every step reports whether it was skipped, so re-runs are cheap and obvious.
"""

from __future__ import annotations

import http.client
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional

import bundles
import composegen
import docker as dockermod
import envfile
import selection as selectionmod
import state

ROOT = Path(__file__).resolve().parents[2]


class StepError(Exception):
    pass


@dataclass
class Ctx:
    root: Path
    selection: selectionmod.Selection
    dry_run: bool = False
    skip_build: bool = False
    skip_provision: bool = False
    skip_apps: bool = False
    skip_seed: bool = False
    no_cache: bool = False
    # filled by preflight
    env: Dict[str, str] = field(default_factory=dict)
    project: str = "comp_demo"
    site_name: str = "frontend"
    erpnext_port: int = 8000
    frappe_series: str = "16"
    compose: Optional[dockermod.Compose] = None
    previous_manifest: Optional[Dict] = None
    # `up --force-build`: rebuild even when the manifest says nothing changed.
    force_build: bool = False

    # -- logging ----------------------------------------------------------
    def log(self, msg: str = "") -> None:
        print(msg, flush=True)

    def step(self, msg: str) -> None:
        print(f"\n==> {msg}", flush=True)

    def warn(self, msg: str) -> None:
        print(f"WARNING: {msg}", flush=True)


# --------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------

def _ping_site(port: int, site_name: str) -> bool:
    try:
        conn = http.client.HTTPConnection("localhost", port, timeout=5)
        conn.request("GET", "/api/method/ping", headers={"Host": site_name})
        resp = conn.getresponse()
        resp.read()
        conn.close()
        return resp.status == 200
    except OSError:
        return False


def _materialise_flows_file(ctx: Ctx) -> None:
    """node-red bind-mounts integrations/node-red/flows.json as a FILE and the
    built flow is gitignored; without this Docker creates a DIRECTORY at the
    mount source and the container refuses to start (up-linux.sh behaviour)."""
    flows = ctx.root / "integrations" / "node-red" / "flows.json"
    if flows.exists():
        return
    if ctx.dry_run:
        ctx.log(f"[dry-run] would create {flows} (empty flow for node-red)")
        return
    flows.parent.mkdir(parents=True, exist_ok=True)
    flows.write_text("[]\n", encoding="utf-8")
    ctx.log(f"node-red: created {flows} (empty flow; Shopify wiring needs credentials)")


# --------------------------------------------------------------------------
# steps
# --------------------------------------------------------------------------

def step_preflight(ctx: Ctx) -> None:
    ctx.step("Preflight")
    if not dockermod.docker_available(log=ctx.log):
        raise StepError("docker preflight failed")

    env_path = ctx.root / ".env"
    if not env_path.exists():
        example = ctx.root / ".env.example"
        if not example.exists():
            raise StepError(".env and .env.example are both missing")
        if ctx.dry_run:
            raise StepError("[dry-run] would create .env from .env.example - "
                            "re-run without --dry-run first")
        shutil.copyfile(example, env_path)
        try:
            env_path.chmod(0o600)
        except OSError:
            pass
        ctx.log("Created .env from .env.example. Set your passwords, then re-run.")
        raise StepError("created .env - re-run the installer once it is configured")

    if not (ctx.root / "versions.env").exists():
        raise StepError("versions.env is missing")

    ctx.env = envfile.read_env(env_path)
    warn = envfile.warn_stray_apps_key(
        env_path.read_text(encoding="utf-8") if env_path.exists() else ""
    )
    if warn:
        ctx.warn(warn)

    validate = ctx.root / "ops" / "scripts" / "validate-env.py"
    if validate.exists():
        result = subprocess.run(
            [sys.executable, str(validate), "--env-file", str(env_path)],
            capture_output=True,
            text=True,
        )
        if result.returncode != 0:
            ctx.log(result.stdout + result.stderr)
            raise StepError(".env failed validation (ops/scripts/validate-env.py)")

    ctx.project = envfile.env_value(ctx.env, "COMPOSE_PROJECT_NAME", "comp_demo")
    ctx.site_name = envfile.env_value(ctx.env, "SITE_NAME", "frontend")
    try:
        ctx.erpnext_port = int(envfile.env_value(ctx.env, "ERPNEXT_PORT", "8000"))
    except ValueError:
        raise StepError("ERPNEXT_PORT in .env is not a number")
    versions = envfile.read_env(ctx.root / "versions.env")
    ctx.frappe_series = envfile.env_value(versions, "FRAPPE_SERIES", "16")
    if not ctx.frappe_series.isdigit():
        raise StepError("FRAPPE_SERIES in versions.env must be an integer")

    if "node-red" in selectionmod.services_for(ctx.selection):
        _materialise_flows_file(ctx)

    ctx.compose = dockermod.Compose(
        ctx.root, ctx.project, dry_run=ctx.dry_run, log=ctx.log
    )
    ctx.previous_manifest = state.load(ctx.root)


def step_plan(ctx: Ctx) -> None:
    ctx.step("Plan")
    sel = ctx.selection
    ctx.log(f"bundle        : {sel.bundle} ({bundles.BUNDLES[sel.bundle].description})")
    ctx.log(f"apps to bake  : {' '.join(sel.apps) if sel.apps else '(none - core only)'}")
    ctx.log(f"fragments     : {' '.join(sel.fragments) if sel.fragments else '(core only)'}")
    services = selectionmod.services_for(sel)
    ctx.log(f"services      : core (db, redis-cache, redis-queue, bench, seed)"
            + (f" + {', '.join(services)}" if services else ""))
    ctx.log(f"demo data     : {'restore SQL dumps' if sel.demo_data else 'skip (fresh empty site)'}")

    rebuild = state.apps_changed(ctx.previous_manifest, sel)
    if ctx.previous_manifest is None:
        ctx.log("history       : none recorded - this is a first install")
    else:
        prev = ctx.previous_manifest.get("selection", {})
        ctx.log(f"history       : previous selection = bundle '{prev.get('bundle', '?')}', "
                f"apps: {' '.join(prev.get('apps') or ()) or '(none)'}")
        if rebuild:
            ctx.log("              -> app set CHANGED: the bench image must be rebuilt")
        else:
            ctx.log("              -> app set unchanged: no image rebuild needed")
    if rebuild and ctx.skip_build:
        ctx.warn("--skip-build was given but the app selection changed; the site "
                 "will not match the image until you rebuild.")


def step_compose(ctx: Ctx) -> None:
    ctx.step("Compose model")
    target = ctx.root / composegen.STACK_LOCAL
    if ctx.dry_run:
        frags = " ".join(ctx.selection.fragments) if ctx.selection.fragments else "(none)"
        ctx.log(f"[dry-run] would write {target.relative_to(ctx.root)} "
                f"with fragments: {frags}")
        return
    changed = composegen.write(ctx.root, ctx.selection.fragments)
    if changed:
        ctx.log(f"wrote {target.relative_to(ctx.root)} "
                f"({len(ctx.selection.fragments)} fragment(s))")
    else:
        ctx.log(f"{target.relative_to(ctx.root)} already up to date")


def step_env(ctx: Ctx) -> None:
    ctx.step("App selection (.env)")
    value = " ".join(ctx.selection.apps) if ctx.selection.apps else "none"
    if ctx.dry_run:
        ctx.log(f"[dry-run] would set BENCH_APPS={value} in .env (managed block)")
        return
    env_path = ctx.root / ".env"
    changed = envfile.write_managed_apps(env_path, ctx.selection.apps)
    if changed:
        ctx.log(f"BENCH_APPS={value} (managed block updated)")
    else:
        ctx.log(f"BENCH_APPS={value} (unchanged)")


def step_build(ctx: Ctx) -> None:
    ctx.step("Build bench image")
    if ctx.skip_build:
        ctx.log("skipped (--skip-build)")
        return
    services = ["bench"]
    if "planner.yml" in ctx.selection.fragments:
        # The planner is a standalone compose service with its own image
        # (~6 min); the old launchers built it as part of the stack rebuild.
        services.append("scheduler")
    ctx.log("building - 25-40 min on a cold machine, cached afterwards...")
    for service in services:
        ctx.log(f"building {service}...")
        ctx.compose.build(service, no_cache=ctx.no_cache)


def step_up_core(ctx: Ctx) -> None:
    ctx.step("Containers: create + core services")
    ctx.compose.create()
    ctx.compose.start(*dockermod.CORE_SERVICES)
    ctx.log("waiting for MariaDB to become healthy (first boot initialises the "
            "datadir: up to ~10 min on a slow disk)...")
    if not ctx.compose.wait_healthy("db", timeout_s=600, interval_s=3):
        raise StepError(
            f"MariaDB did not become healthy (state: "
            f"{ctx.compose.container_health('db') or 'unknown'})"
        )
    ctx.log("MariaDB is healthy.")


def step_seed(ctx: Ctx) -> None:
    ctx.step("Demo site restore (one-shot seed)")
    if not ctx.selection.demo_data:
        ctx.log("skipped (demo data not requested - the site will be provisioned "
                "fresh and empty)")
        return
    if ctx.skip_seed:
        ctx.log("skipped (--skip-seed)")
        return
    if ctx.dry_run:
        ctx.log("[dry-run] would start the seed container and wait for the "
                "demo-site restore (up to 3 h)")
        return
    if ctx.selection.demo_data_forced:
        ctx.warn("restoring the FULL demo site onto an image without all apps: "
                 "bench migrate will treat DocTypes of uninstalled apps as "
                 "orphans and delete them. Use a reduced bundle without "
                 "--demo-data unless you want that.")
    seed_state = ctx.compose.container_state("seed")
    if seed_state == "exited 0":
        ctx.log("demo site already restored (seed exited 0) - nothing to do")
        return
    ctx.log("restoring the demo site (~5-7 min on an SSD, 90+ min on an HDD)...")
    ctx.compose.start("seed")
    seed_state = ctx.compose.wait_exit("seed", timeout_s=3 * 3600, interval_s=5)
    if seed_state.startswith("running"):
        raise StepError("seed is still running after 3 h - it has not failed; "
                        "re-run the installer to keep waiting")
    if seed_state != "exited 0":
        ctx.compose.logs("seed", tail=40)
        raise StepError(f"seed did not finish cleanly (state: {seed_state or 'missing'})")
    ctx.log("demo site restored")


def step_services(ctx: Ctx) -> None:
    ctx.step("Selected services")
    services = selectionmod.services_for(ctx.selection)
    if services:
        ctx.log(f"starting {', '.join(services)}...")
        ctx.compose.start(*services)
    else:
        ctx.log("no opt-in services in this selection (core stack only)")
    # bench was only CREATED by step_up_core (deliberately: it must not boot
    # before the seed restore when demo data is on). Start it HERE, after any
    # seed/fragment work, before waiting for it - otherwise it sits in
    # "Created" forever and every real install dies at the reachability wait.
    ctx.log("starting bench...")
    ctx.compose.start("bench")
    ctx.log("waiting for the bench container to become reachable...")
    if not ctx.compose.wait_exec_ok("bench", timeout_s=120, interval_s=2):
        state = ctx.compose.container_state("bench") or "unknown"
        hint = ""
        if state == "created":
            hint = (" (container never started - check `docker logs "
                    f"{ctx.compose.container_name('bench')}`)")
        raise StepError(
            f"the bench container did not become reachable (state: {state}){hint}"
        )
    ctx.log("bench is reachable.")


def step_provision(ctx: Ctx) -> None:
    ctx.step(f"Provision site '{ctx.site_name}'")
    if ctx.skip_provision:
        ctx.log("skipped (--skip-provision)")
        return
    container = ctx.compose.container_name("bench")
    # Copy the WHOLE ops/scripts tree to /tmp/scripts (same layout the legacy
    # Windows launcher used): provision-base.sh + lib/common.sh run from it,
    # and later steps (planner schema, demo user) reach their helpers there.
    # `SRC/.` copies the CONTENTS, so /tmp/scripts ends up holding the tree.
    ctx.compose.exec("bench", "mkdir", "-p", "/tmp/scripts", user="root",
                     check=False)
    ctx.compose.cp("ops/scripts/.", container, "/tmp/scripts/")
    # Resolve frappe's PRIMARY group inside the image instead of hard-coding
    # "frappe:frappe": some image builds (e.g. comp_demo-bench:v16) have no
    # frappe group at all (frappe's gid is root) and chown would die with
    # "invalid group". `id -gn frappe` returns the real one; "root" is the
    # fallback if the user cannot be resolved.
    ctx.compose.exec("bench", "bash", "-lc",
                     'chown -R "frappe:$(id -gn frappe 2>/dev/null || echo root)" '
                     '/tmp/scripts',
                     user="root")
    # provision-base.sh sources lib/common.sh relative to its own directory.
    ctx.compose.exec("bench", "bash", "/tmp/scripts/provision-base.sh",
                     ctx.frappe_series)


def step_planner_schema(ctx: Ctx) -> None:
    """Virtual Work Order doctype + demo batch group for the planner.

    The doctype belongs to no installed app, so without this the planner's
    Batch / Timers tabs come up empty. Idempotent; a failure is a warning,
    not a hard stop (the rest of the stack is still valid).
    """
    ctx.step("Planner schema (Virtual Work Order)")
    if "scheduler" not in selectionmod.services_for(ctx.selection):
        ctx.log("skipped (no scheduler service in this selection)")
        return
    if ctx.skip_apps or ctx.skip_provision:
        ctx.log("skipped (site provisioning was skipped)")
        return
    if ctx.dry_run:
        ctx.log("[dry-run] would seed the Virtual Work Order doctype + demo user")
        return
    envs = {"SITE_NAME": ctx.site_name}
    result = ctx.compose.exec(
        "bench", "bash", "-lc",
        "cd /home/frappe/frappe-bench && ./env/bin/python /tmp/scripts/seed-vwo-doctype.py",
        envs=envs, check=False,
    )
    if result.returncode != 0:
        ctx.warn("Virtual Work Order seeding failed - the planner's Batch/Timers "
                 "tabs will be empty until ops/scripts/seed-vwo-doctype.py runs")
        return
    ctx.log("Virtual Work Order doctype + demo batch group ready")
    # The demo user needs its Virtual Work Order permissions re-synced after
    # the doctype exists (idempotent).
    ctx.compose.exec(
        "bench", "bash", "-lc",
        "cd /home/frappe/frappe-bench && ./env/bin/python /tmp/scripts/create-demo-user.py",
        envs=envs, check=False,
    )


def step_install_apps(ctx: Ctx) -> None:
    ctx.step(f"Install apps on site '{ctx.site_name}'")
    if ctx.skip_apps:
        ctx.log("skipped (--skip-apps)")
        return
    ctx.log("running the image-baked installer (list-driven, idempotent)...")
    ctx.compose.exec(
        "bench", "bash", "/usr/local/bin/install-all-apps.sh",
        envs={"SITE_NAME": ctx.site_name},
    )


def step_wait_site(ctx: Ctx) -> None:
    ctx.step("Wait for ERPNext")
    url = f"http://localhost:{ctx.erpnext_port}/api/method/ping"
    ctx.log(f"waiting for {url} (Host: {ctx.site_name})...")
    ready = False
    if ctx.dry_run:
        ready = True
    else:
        for _ in range(80):
            if _ping_site(ctx.erpnext_port, ctx.site_name):
                ready = True
                break
            time.sleep(3)
    if not ready:
        raise StepError(
            "ERPNext did not answer its ping endpoint. Check: "
            f"docker compose -p {ctx.project} logs bench"
        )
    ctx.compose.exec("bench", "bench", "--site", ctx.site_name, "list-apps", check=False)
    # Flow (v16.60+) daemon status is informational only (old images lack it).
    ctx.compose.exec(
        "bench", "bash", "-lc",
        "cd /home/frappe/frappe-bench && bench flow-server status",
        check=False,
    )


def step_manifest(ctx: Ctx) -> None:
    ctx.step("Done")
    if ctx.dry_run:
        ctx.log("[dry-run] would write .compdemo/manifest.json and print endpoints")
        return
    path = state.save(ctx.root, ctx.selection, extra={"project": ctx.project})
    ctx.log(f"manifest written: {path.relative_to(ctx.root)}")
    sel = ctx.selection
    rows = [("ERPNext (Desk + REST)", f"http://localhost:{ctx.erpnext_port}")]
    ports = {
        "metabase": ("METABASE_PORT", "3005", "Metabase"),
        "node-red": ("NODE_RED_PORT", "1880", "Node-RED (Shopify bridge)"),
        "scheduler": ("SCHEDULER_PORT", "3001", "Production planner"),
        "webhook-sink": ("WEBHOOK_SINK_PORT", "8088", "Webhook sink"),
    }
    for service in selectionmod.services_for(sel):
        key, default, label = ports[service]
        port = envfile.env_value(ctx.env, key, default)
        rows.append((label, f"http://localhost:{port}"))
    width = max(len(name) for name, _ in rows)
    ctx.log("")
    for name, url in rows:
        ctx.log(f"  {name:<{width}}  {url}")
    ctx.log("")
    ctx.log(f"site: {ctx.site_name}   project: {ctx.project}")
    ctx.log(f"verify with: ./install.sh verify   (or ops/scripts/verify-deployment.sh)")


# --------------------------------------------------------------------------

def run_install(ctx: Ctx) -> None:
    steps = [
        step_preflight,
        step_plan,
        step_compose,
        step_env,
        step_build,
        step_up_core,
        step_seed,
        step_services,
        step_provision,
        step_install_apps,
        step_planner_schema,
        step_wait_site,
        step_manifest,
    ]
    for step in steps:
        step(ctx)


def run_plan(ctx: Ctx) -> None:
    # plan needs almost no context: only the resolved selection + manifest.
    ctx.previous_manifest = state.load(ctx.root)
    step_plan(ctx)