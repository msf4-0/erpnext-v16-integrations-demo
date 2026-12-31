"""Persistent record of what the installer last did: .compdemo/manifest.json.

Used to answer "did the selection change?" (rebuild needed?) and to give
`install plan` / a human something concrete to diff against.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional

from selection import Selection

MANIFEST_VERSION = 1
MANIFEST_DIR = Path(".compdemo")
MANIFEST_PATH = MANIFEST_DIR / "manifest.json"


def manifest_path(root: Path) -> Path:
    return root / MANIFEST_PATH


def load(root: Path) -> Optional[Dict[str, Any]]:
    path = manifest_path(root)
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        # A corrupt manifest must not brick the installer; treat as "no history".
        return None


def _selection_dict(selection: Selection) -> Dict[str, Any]:
    return {
        "bundle": selection.bundle,
        "apps": list(selection.apps),
        "fragments": list(selection.fragments),
        "demo_data": selection.demo_data,
    }


def apps_changed(previous: Optional[Dict[str, Any]], selection: Selection) -> bool:
    """True when the app bake-set differs from the last recorded install
    (meaning the bench image must be rebuilt for the site to match)."""
    if not previous:
        return True
    recorded = previous.get("selection") or {}
    prev_apps = tuple(recorded.get("apps") or ())
    return prev_apps != tuple(selection.apps)


def save(root: Path, selection: Selection, extra: Optional[Dict[str, Any]] = None) -> Path:
    data: Dict[str, Any] = {
        "manifest_version": MANIFEST_VERSION,
        "updated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "selection": _selection_dict(selection),
    }
    if extra:
        data.update(extra)
    path = manifest_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    return path