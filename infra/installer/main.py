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
import selection as selectionmod
import steps
from selection import SelectionError

EXIT_OK = 0
EXIT_FAIL = 1
EXIT_USAGE = 2


def _add_common_install_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "bundle",
        nargs="?",
        default=bundles.DEFAULT_BUNDLE,
        help=f"bundle to install (default: {bundles.DEFAULT_BUNDLE}). "
             f"Available: {', '.join(sorted(bundles.BUNDLES))}",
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

    # Bare invocation with no subcommand behaves like `install`.
    return parser


def _split_list(value: str):
    return [part for part in value.replace(",", " ").split() if part]


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)

    # Tolerate `./install.sh full`, `./install.sh --apps x`, etc. without the
    # explicit `install` subcommand: inject it when the first token is not a
    # known subcommand and not a help flag.
    known = {"install", "plan", "-h", "--help"}
    if not argv or argv[0] not in known:
        argv = ["install"] + argv

    parser = build_parser()
    args = parser.parse_args(argv)
    command = args.command or "install"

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

    root = Path(__file__).resolve().parents[2]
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