#!/usr/bin/env bash
# ---------------------------------------------------------------------------
# up-linux.sh - FORWARDER to the unified installer.
#
# The bring-up implementation now lives in infra/installer/ (Python, stdlib
# only) and is driven by ./install.sh. This forwarder keeps the documented
# Linux command working exactly as before:
#
#   1. ./install.sh full          - build + create + start + seed + install
#   2. setup-linux.sh             - convergence pass (tokens, ngrok tunnel,
#                                   Node-RED flow rebuild, demo seeders)
#
# The legacy 241-line implementation is preserved at
# archive/legacy-up-linux.sh for reference.
#
# To install a SUBSET instead, call the installer directly:
#   ./install.sh plan barcode     # preview
#   ./install.sh barcode          # install
# ---------------------------------------------------------------------------
set -Eeuo pipefail

ROOT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../../.." && pwd)"
cd "$ROOT_DIR"

if [[ "${1:-}" == "--help" || "${1:-}" == "-h" ]]; then
  cat <<'HELP'
Usage: ./up-linux.sh

Forwarder: runs ./install.sh full (unified installer, full stack) and then
setup-linux.sh to converge (tokens, tunnel, flows, demo seeders).

For subset installs or other options use the installer directly:
  ./install.sh --help
  ./install.sh plan <bundle>
  ./install.sh <bundle> [--apps ...] [--no-app ...]
HELP
  exit 0
fi
if (( $# > 0 )); then
  echo "ERROR: this forwarder takes no options; use ./install.sh --help." >&2
  exit 2
fi

bash "$ROOT_DIR/install.sh" full

exec bash "$ROOT_DIR/infra/scripts/linux/setup-linux.sh" "$@"