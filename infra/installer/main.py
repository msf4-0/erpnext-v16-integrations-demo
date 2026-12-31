"""comp_demo unified installer - CLI entry point.

Usage (repo root):
    ./install.sh [install|plan] [bundle] [options]     # Linux / macOS
    .\\install.ps1 [install|plan] [bundle] [options]   # Windows

Python >= 3.9, stdlib only. The PowerShell/Bash files at the repo root are
thin edges that locate Python and exec this module.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import bundles
import lifecycle
import selection as selectionmod
import steps
from selection import SelectionError

EXIT_OK = 0
EXIT_FAIL = 1
EXIT_USAGE = 2


def _add_common_install_args(parser: argparse.ArgumentParser,
                             bundle_default=bundles.DEFAULT_BUNDLE) -> None:
    parser.add_argument(
        "bundle",
        nargs="?",
        default=bundle_default,
        help=(
            f"bundle to install (default: {bundle_default}). "
            if bundle_default is not None
            else "optional bundle to layer on top of the current install. "
        )
        + f"Available: {', '.join(sorted(bundles.BUNDLES))}",
    )
    parser.add_argument(
        "--apps",
        default="",
        metavar="LIST",
        help="comma/space-separated custom apps to ADD on top of the bundle "
             f"(known: {', '.join(bundles.KNOWN_APPS)})",
    )
    parser.add_argument(
        "--no-app",
        default="",
        dest="no_app",
        metavar="LIST",
        help="comma/space-separated apps to REMOVE from the bundle",
    )
    parser.add_argument(
        "--demo-data",
        choices=("auto", "on", "off"),
        default="auto",
        help="restore the demo SQL dumps (auto: on for 'full', off otherwise)",
    )
    parser.add_argument("--skip-build", action="store_true",
                        help="do not rebuild the bench image")
    parser.add_argument("--skip-provision", action="store_true",
                        help="do not run provision-base.sh (site already exists)")
    parser.add_argument("--skip-apps", action="store_true",
                        help="do not run the app installer")
    parser.add_argument("--skip-seed", action="store_true",
                        help="do not wait for / run the demo-site seed")
    parser.add_argument("--no-cache", action="store_true",
                        help="docker build --no-cache")
    parser.add_argument("--dry-run", action="store_true",
                        help="print what would run, change nothing")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="install",
        description="Unified comp_demo installer: pick a bundle, get a stack.",
        epilog=(
            "commands:\n"
            "  install [bundle]   full bring-up (default bundle: full)\n"
            "  plan [bundle]      show what an install would do\n"
            "  up [bundle]        converge the running stack to a selection\n"
            "                     (rebuilds only when the app set changed)\n"
            "  add [bundle]       layer apps/services on top of the current\n"
            "                     install (service-only adds never rebuild)\n"
            "  down [--volumes]   stop the stack (volumes need --yes)\n"
            "  status             docker compose ps\n"
            "  logs [service]     tail container logs\n"
            "  restart [services] restart containers\n"
            "  verify             run the read-only acceptance checks\n"
            "  converge           delegate to the setup scripts (tokens,\n"
            "                     ngrok, Node-RED flow, demo seeders)\n"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    sub = parser.add_subparsers(dest="command")

    p_install = sub.add_parser(
        "install", help=f"install a bundle (default: {bundles.DEFAULT_BUNDLE})"
    )
    _add_common_install_args(p_install)

    p_plan = sub.add_parser(
        "plan", help="show what an install would do (never changes anything)"
    )
    _add_common_install_args(p_plan)

    p_up = sub.add_parser(
        "up", help="converge the running stack to a selection (smart rebuild)"
    )
    _add_common_install_args(p_up)
    p_up.add_argument("--force-build", action="store_true", dest="force_build",
                      help="rebuild the bench image even when nothing changed")

    p_add = sub.add_parser(
        "add", help="layer a bundle/apps on top of the current install"
    )
    _add_common_install_args(p_add, bundle_default=None)
    p_add.add_argument("--force-build", action="store_true", dest="force_build",
                       help="rebuild even when the app set did not change")

    p_down = sub.add_parser("down", help="stop the stack (keep volumes)")
    p_down.add_argument("--volumes", action="store_true",
                        help="ALSO delete named volumes incl. the site database "
                             "(requires --yes or an interactive confirmation)")
    p_down.add_argument("--yes", action="store_true",
                        help="skip the --volumes confirmation prompt")
    p_down.add_argument("--dry-run", action="store_true",
                        help="print what would run, change nothing")

    p_status = sub.add_parser("status", help="show container status (ps -a)")
    p_status.add_argument("--dry-run", action="store_true")

    p_logs = sub.add_parser("logs", help="show container logs")
    p_logs.add_argument("service", nargs="?", default="",
                        help="service name (default: the whole project)")
    p_logs.add_argument("--tail", type=int, default=100)
    p_logs.add_argument("-f", "--follow", action="store_true")
    p_logs.add_argument("--dry-run", action="store_true")

    p_restart = sub.add_parser("restart", help="restart containers")
    p_restart.add_argument("services", nargs="*",
                           help="service names (default: all)")
    p_restart.add_argument("--dry-run", action="store_true")

    p_verify = sub.add_parser("verify", help="run the acceptance checks")
    p_verify.add_argument("--dry-run", action="store_true")

    p_converge = sub.add_parser(
        "converge",
        help="delegate to setup-linux.sh / setup.ps1 (tokens, ngrok, flows, seeds)",
    )
    p_converge.add_argument("args", nargs=argparse.REMAINDER,
                            help="arguments passed through to the setup script")
    p_converge.add_argument("--dry-run", action="store_true")

    # Bare invocation with no subcommand behaves like `install`.
    return parser


def _split_list(value: str):
    return [part for part in value.replace(",", " ").split() if part]


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)

    # Tolerate bare `./install.sh full`, `./install.sh --apps x`, etc. without
    # the explicit `install` subcommand: inject it when the first token is
    # not a known subcommand and not a help flag.
    known = {
        "install", "plan", "up", "add", "down", "status", "logs",
        "restart", "verify", "converge", "-h", "--help",
    }

    # `converge` forwards arbitrary setup-script flags (--verify-only, --full,
    # ...). argparse's REMAINDER cannot capture leading-dash tokens, so strip
    # the global --dry-run by hand and pass the rest through untouched.
    if argv and argv[0] == "converge":
        rest = [a for a in argv[1:] if a != "--dry-run"]
        dry = "--dry-run" in argv[1:]
        ctx = steps.Ctx(
            root=Path(__file__).resolve().parents[2],
            selection=selectionmod.resolve(bundles.DEFAULT_BUNDLE),
            dry_run=dry,
        )
        try:
            lifecycle.run_converge(ctx, rest)
        except steps.StepError as exc:
            print(f"\nERROR: {exc}", file=sys.stderr)
            return EXIT_FAIL
        return EXIT_OK

    if not argv or argv[0] not in known:
        argv = ["install"] + argv

    parser = build_parser()
    args = parser.parse_args(argv)
    command = args.command or "install"
    root = Path(__file__).resolve().parents[2]

    # Commands that do not resolve a bundle first.
    if command in ("down", "status", "logs", "restart", "verify", "converge"):
        ctx = steps.Ctx(
            root=root,
            selection=selectionmod.resolve(bundles.DEFAULT_BUNDLE),  # unused
            dry_run=getattr(args, "dry_run", False),
        )
        try:
            if command == "down":
                lifecycle.run_down(ctx, volumes=args.volumes, assume_yes=args.yes)
            elif command == "status":
                lifecycle.run_status(ctx)
            elif command == "logs":
                lifecycle.run_logs(ctx, service=args.service, tail=args.tail,
                                   follow=args.follow)
            elif command == "restart":
                lifecycle.run_restart(ctx, args.services)
            elif command == "verify":
                lifecycle.run_verify(ctx)
            elif command == "converge":
                lifecycle.run_converge(ctx, args.args)
        except steps.StepError as exc:
            print(f"\nERROR: {exc}", file=sys.stderr)
            return EXIT_FAIL
        except KeyboardInterrupt:
            print("\nERROR: interrupted.", file=sys.stderr)
            return EXIT_FAIL
        return EXIT_OK

    try:
        demo = {"auto": None, "on": True, "off": False}[args.demo_data]
        sel = selectionmod.resolve(
            bundle_name=args.bundle,
            add_apps=_split_list(args.apps),
            remove_apps=_split_list(args.no_app),
            demo_data=demo,
        )
    except SelectionError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return EXIT_USAGE

    ctx = steps.Ctx(
        root=root,
        selection=sel,
        dry_run=args.dry_run,
        skip_build=args.skip_build,
        skip_provision=args.skip_provision,
        skip_apps=args.skip_apps,
        skip_seed=args.skip_seed,
        no_cache=args.no_cache,
    )

    try:
        if command == "plan":
            steps.run_plan(ctx)
        elif command == "up":
            ctx.force_build = getattr(args, "force_build", False)
            lifecycle.run_up(ctx)
        elif command == "add":
            lifecycle.run_add(
                ctx,
                bundle_name=args.bundle,
                add_apps=_split_list(args.apps),
                remove_apps=_split_list(args.no_app),
                demo_data=demo,
            )
        else:
            steps.run_install(ctx)
    except steps.StepError as exc:
        print(f"\nERROR: {exc}", file=sys.stderr)
        return EXIT_FAIL
    except KeyboardInterrupt:
        print("\nERROR: interrupted.", file=sys.stderr)
        return EXIT_FAIL
    return EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())