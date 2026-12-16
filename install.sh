#!/usr/bin/env bash
# ---------------------------------------------------------------------------
# install.sh - thin Linux/macOS edge for the unified comp_demo installer.
#
# ALL install logic lives in infra/installer/ (Python, stdlib only). This file
# only finds a working Python >= 3.9 and execs the engine. See:
#   ./install.sh --help
#   ./install.sh plan full
#   ./install.sh commerce --apps barcode_shrdc
# ---------------------------------------------------------------------------
set -euo pipefail

ROOT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT_DIR"

# Git Bash / Cygwin rewrites POSIX-looking arguments into Windows paths; the
# engine forwards container paths verbatim, so conversion must stay off.
if [[ "${OSTYPE:-}" == msys* || "${OSTYPE:-}" == cygwin* ]]; then
  export MSYS_NO_PATHCONV=1
  export MSYS2_ARG_CONV_EXCL='*'
fi

# Probe by EXECUTING: the Microsoft Store python3 alias exists on some hosts
# but fails when run. Require 3.9+ (the engine uses 3.9-compatible syntax and
# the repo's other tooling assumes the same floor).
PYTHON=""
for candidate in python3 python; do
  if command -v "$candidate" >/dev/null 2>&1 \
     && "$candidate" -c 'import sys; raise SystemExit(0 if sys.version_info[:2] >= (3, 9) else 1)' >/dev/null 2>&1; then
    PYTHON="$candidate"
    break
  fi
done
if [[ -z "$PYTHON" ]]; then
  echo "ERROR: a working Python 3.9+ is required (it runs infra/installer)." >&2
  echo "       Install Python from https://python.org and re-run." >&2
  exit 1
fi

exec "$PYTHON" "$ROOT_DIR/infra/installer/main.py" "$@"