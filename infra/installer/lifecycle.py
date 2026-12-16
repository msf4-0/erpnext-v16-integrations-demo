"""Lifecycle commands: up, down, status, logs, restart, verify, add, converge.

These share the install pipeline's context but skip its heavier preflight:
`status`/`logs`/`restart` must work even when the Docker daemon is flaky,
`verify` delegates to the read-only acceptance script, and `add` layers a new
bundle/app set on top of the recorded install (rebuilding ONLY when the app
bake-set actually changed - service-only adds never rebuild).
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from typing import Dict, List, Optional

import composegen
import docker as dockermod
import envfile
import selection as selectionmod
import state
import steps


def load_context(ctx: steps.Ctx, require_env: bool = True) -> None:
    """Minimal context fill for lifecycle commands (no docker daemon checks,
    no validate-env, no flows materialisation)."""
    env_path = ctx.root / ".env"
    if not env_path.exists():
        if require_env:
            raise steps.StepError(
                ".env is missing - run './install.sh' first to create it"
            )
        return
    ctx.env = envfile.read_env(env_path)
    ctx.project = envfile.env_value(ctx.env, "COMPOSE_PROJECT_NAME", "comp_demo")
    ctx.site_name = envfile.env_value(ctx.env, "SITE_NAME", "frontend")
    try:
        ctx.erpnext_port = int(envfile.env_value(ctx.env, "ERPNEXT_PORT", "8000"))
    except ValueError:
        raise steps.StepError("ERPNEXT_PORT in .env is not a number")
    versions = envfile.read_env(ctx.root / "versions.env")
    ctx.frappe_series = envfile.env_value(versions, "FRAPPE_SERIES", "16")
    # Prefer the installer's generated model; fall back to full.yml so the
    # lifecycle commands also work on stacks the old launchers brought up.
    compose_file = "compose/stack.local.yml"
    if not (ctx.root / compose_file).exists():
        compose_file = "compose/full.yml"
    ctx.compose = dockermod.Compose(
        ctx.root, ctx.project, compose_file=compose_file,
        dry_run=ctx.dry_run, log=ctx.log,
    )
    ctx.previous_manifest = state.load(ctx.root)


def _bench_image(ctx: steps.Ctx) -> str:
    return envfile.env_value(ctx.env, "BENCH_IMAGE", "comp_demo-bench:v16")


def _image_exists(ctx: steps.Ctx) -> bool:
    if ctx.dry_run:
        return True
    result = subprocess.run(
        ["docker", "image", "inspect", _bench_image(ctx)],
        capture_output=True,
    )
    return result.returncode == 0


# --------------------------------------------------------------------------

def run_up(ctx: steps.Ctx) -> None:
    """Converge the stack to the selection: full pipeline, but the image is
    rebuilt only when the app set changed or no local image exists."""
    steps.step_preflight(ctx)
    steps.step_plan(ctx)
    steps.step_compose(ctx)
    steps.step_env(ctx)

    rebuild = state.apps_changed(ctx.previous_manifest, ctx.selection)
    if (not ctx.force_build and not rebuild) and _image_exists(ctx):
        ctx.log("\n==> Build bench image")
        ctx.log("skipped (app selection unchanged since the last install and the "
                "local image exists - use --force-build or ./install.sh to rebuild)")
    else:
        steps.step_build(ctx)

    steps.step_up_core(ctx)
    steps.step_seed(ctx)
    steps.step_services(ctx)
    steps.step_provision(ctx)
    steps.step_install_apps(ctx)
    steps.step_planner_schema(ctx)
    steps.step_wait_site(ctx)
    steps.step_manifest(ctx)


def run_down(ctx: steps.Ctx, volumes: bool = False, assume_yes: bool = False) -> None:
    load_context(ctx)
    if volumes:
        ctx.log("WARNING: --volumes deletes the named volumes, including db_data "
                "(the site database) and bench_sites (the site files).")
        if not assume_yes:
            if sys.stdin.isatty():
                answer = input("Type 'yes' to confirm the wipe: ")
                if answer.strip() != "yes":
                    raise steps.StepError("aborted: volumes kept")
            else:
                raise steps.StepError(
                    "refusing to wipe volumes non-interactively: re-run with --yes "
                    "if you really mean it"
                )
    ctx.log("==> Stopping the stack (containers removed, volumes kept)")
    # --remove-orphans matches the legacy launchers: it also removes containers
    # left over from compose fragments that are no longer in the selection.
    args = ["down", "--remove-orphans"]
    if volumes:
        args.append("-v")
    ctx.compose.run(*args)
    ctx.log("Stack stopped." + (" Volumes removed." if volumes else ""))


def run_status(ctx: steps.Ctx) -> None:
    load_context(ctx)
    result = ctx.compose.run("ps", "-a", check=False)
    if result.stdout:
        print(result.stdout, end="")


def run_logs(ctx: steps.Ctx, service: str = "", tail: int = 100,
             follow: bool = False) -> None:
    load_context(ctx)
    args = ["logs", "--tail", str(tail)]
    if follow:
        args.append("-f")
    if service:
        args.append(service)
    # Streamed, never captured: `logs -f` must reach the terminal.
    ctx.compose.run(*args, check=False)


def run_restart(ctx: steps.Ctx, services: List[str]) -> None:
    load_context(ctx)
    ctx.compose.restart(*services)


def run_verify(ctx: steps.Ctx) -> None:
    """Delegate to the read-only acceptance script against the CURRENT
    selection's compose model (stack.local.yml when the installer generated
    it, full.yml otherwise)."""
    load_context(ctx)
    script = ctx.root / "ops" / "scripts" / "verify-deployment.sh"
    if not script.exists():
        raise steps.StepError(f"{script} is missing")
    stack_local = ctx.root / composegen.STACK_LOCAL
    compose_file = str(composegen.STACK_LOCAL) if stack_local.exists() else "compose/full.yml"
    env = dict(os.environ)
    env.update({
        "PROJECT": ctx.project,
        "SITE_NAME": ctx.site_name,
        "ERPNEXT_PORT": str(ctx.erpnext_port),
        "COMPOSE_FILE": compose_file,
    })
    ctx.log(f"==> Verify (compose model: {compose_file})")
    if ctx.dry_run:
        ctx.log("[dry-run] would run ops/scripts/verify-deployment.sh")
        return
    result = subprocess.run(
        ["bash", str(script)], cwd=str(ctx.root), env=env, text=True
    )
    if result.returncode != 0:
        raise steps.StepError(
            f"verification failed (exit {result.returncode}) - see the FAIL lines above"
        )


def run_add(
    ctx: steps.Ctx,
    bundle_name: Optional[str] = None,
    add_apps=(),
    remove_apps=(),
    demo_data: Optional[bool] = None,
) -> None:
    """Layer a bundle/apps on top of the recorded install (Q4 semantics):
    the engine diffs old vs new app set and rebuilds ONLY when an app is
    added or removed. Service-only changes never rebuild."""
    steps.step_preflight(ctx)
    if ctx.previous_manifest is None:
        raise steps.StepError(
            "no .compdemo/manifest.json found - nothing has been installed "
            "yet; run './install.sh <bundle>' first"
        )
    recorded = ctx.previous_manifest.get("selection") or {}
    current = selectionmod.Selection(
        bundle=recorded.get("bundle", "full"),
        apps=tuple(recorded.get("apps") or ()),
        fragments=tuple(recorded.get("fragments") or ()),
        demo_data=bool(recorded.get("demo_data", False)),
    )
    try:
        merged = selectionmod.merge_selection(
            current,
            current_fragments=current.fragments,
            bundle_name=bundle_name,
            add_apps=add_apps,
            remove_apps=remove_apps,
            demo_data=demo_data,
        )
    except selectionmod.SelectionError as exc:
        raise steps.StepError(str(exc))

    ctx.log(f"==> add: {' '.join(current.apps) or '(no apps)'}"
            f"  ->  {' '.join(merged.apps) or '(no apps)'}")
    apps_changed = set(current.apps) != set(merged.apps)
    if apps_changed:
        added = [a for a in merged.apps if a not in current.apps]
        removed = [a for a in current.apps if a not in merged.apps]
        if added:
            ctx.log(f"apps added   : {', '.join(added)} (image rebuild required)")
        if removed:
            ctx.log(f"apps removed : {', '.join(removed)} (image rebuild required; "
                    "the site keeps their DocTypes until you prune them yourself - "
                    "app removal is deliberately not automated)")
    else:
        ctx.log("app set unchanged - no image rebuild will run")
    new_services = [
        s for s in selectionmod.services_for(merged)
        if s not in selectionmod.services_for(current)
    ]
    if new_services:
        ctx.log(f"services added : {', '.join(new_services)} (no rebuild needed)")

    ctx.selection = merged
    # Reuse the install pipeline, but never force a rebuild when nothing
    # app-related changed: service-only adds skip the build entirely.
    ctx.skip_build = not (apps_changed or ctx.force_build)
    steps.step_plan(ctx)
    steps.step_compose(ctx)
    steps.step_env(ctx)
    if not ctx.skip_build:
        steps.step_build(ctx)
    steps.step_up_core(ctx)
    steps.step_seed(ctx)
    steps.step_services(ctx)
    steps.step_provision(ctx)
    steps.step_install_apps(ctx)
    steps.step_planner_schema(ctx)
    steps.step_wait_site(ctx)
    steps.step_manifest(ctx)


def run_converge(ctx: steps.Ctx, passthrough: Optional[List[str]]) -> None:
    """Delegate to the verified convergence scripts (tokens, ngrok tunnel,
    Node-RED flow rebuild, demo seeders). They remain the single source for
    demo-environment convergence; the installer owns bring-up and lifecycle."""
    passthrough = list(passthrough or [])
    load_context(ctx, require_env=False)
    if os.name == "nt":
        script = ctx.root / "infra" / "scripts" / "windows" / "setup.ps1"
        cmd = ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass",
               "-File", str(script)] + passthrough
    else:
        script = ctx.root / "infra" / "scripts" / "linux" / "setup-linux.sh"
        cmd = ["bash", str(script)] + passthrough
    if not script.exists():
        raise steps.StepError(f"convergence script not found: {script}")
    ctx.log(f"==> Converge (delegating to {script.relative_to(ctx.root)})")
    if ctx.dry_run:
        ctx.log("[dry-run] " + " ".join(cmd))
        return
    result = subprocess.run(cmd, cwd=str(ctx.root))
    if result.returncode != 0:
        raise steps.StepError(
            f"convergence reported problems (exit {result.returncode})"
        )