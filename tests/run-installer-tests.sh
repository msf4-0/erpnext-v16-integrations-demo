#!/usr/bin/env bash
# Run the unified-installer unit tests (stdlib unittest, no third-party deps).
# Usage: bash tests/run-installer-tests.sh [-v]
set -euo pipefail

ROOT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

PYTHON=""
for candidate in python3 python; do
  if command -v "$candidate" >/dev/null 2>&1 \
     && "$candidate" -c 'import sys; raise SystemExit(0 if sys.version_info[:2] >= (3, 9) else 1)' >/dev/null 2>&1; then
    PYTHON="$candidate"
    break
  fi
done
if [[ -z "$PYTHON" ]]; then
  echo "ERROR: a working Python 3.9+ is required." >&2
  exit 1
fi

exec "$PYTHON" -m unittest discover -s tests -p 'test_installer.py' -v "$@"