#!/usr/bin/env bash
# Compatibility shim only - logic lives in install_apps.py (Python, shared
# with Windows). Kept because /usr/local/bin/install-all-apps.sh is baked
# into older images and referenced by seed/linux scripts.
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
if [ -f "$HERE/install_apps.py" ]; then
  exec python3 "$HERE/install_apps.py" --inside "$@"
fi
exec python3 /usr/local/bin/install_apps.py --inside "$@"
