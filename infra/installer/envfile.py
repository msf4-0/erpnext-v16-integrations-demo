"""Read/write the repo .env, including the installer's managed BENCH_APPS block.

The installer is the single writer of BENCH_APPS (the master switch that
select-apps.sh honours first). It lives inside clearly marked lines so a human
can see what the installer owns, and so re-running the installer replaces the
block instead of appending duplicates.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Dict, Optional

MANAGED_BEGIN = "# >>> compdemo installer: app selection (managed) >>>"
MANAGED_END = "# <<< compdemo installer: app selection <<<"

_KEY_RE = re.compile(r"^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=(.*)$")


def parse_env(text: str) -> Dict[str, str]:
    """Parse KEY=VALUE lines (comments ignored); later keys win."""
    env: Dict[str, str] = {}
    for line in text.splitlines():
        m = _KEY_RE.match(line)
        if not m:
            continue
        value = m.group(2).strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        env[m.group(1)] = value
    return env


def read_env(path: Path) -> Dict[str, str]:
    if not path.exists():
        return {}
    return parse_env(path.read_text(encoding="utf-8"))


def env_value(env: Dict[str, str], key: str, default: str = "") -> str:
    value = env.get(key, "")
    return value if value else default


def _render_block(apps) -> str:
    value = " ".join(apps) if apps else "none"
    return (
        f"{MANAGED_BEGIN}\n"
        "# Written by infra/installer - the bake-time app selection.\n"
        "# select-apps.sh honours this master switch over every BENCH_APPS_* key.\n"
        f"BENCH_APPS={value}\n"
        f"{MANAGED_END}\n"
    )


def write_managed_apps(path: Path, apps) -> bool:
    """Ensure the managed block selects exactly `apps`. Returns True if the
    file changed (a change means the image must be rebuilt)."""
    text = path.read_text(encoding="utf-8") if path.exists() else ""
    block = _render_block(apps)

    begin = text.find(MANAGED_BEGIN)
    end = text.find(MANAGED_END)
    if begin != -1 and end != -1 and end > begin:
        end_line_end = text.find("\n", end)
        if end_line_end == -1:
            end_line_end = len(text)
        else:
            end_line_end += 1
        new_text = text[:begin] + block + text[end_line_end:]
    else:
        if text and not text.endswith("\n"):
            text += "\n"
        if text:
            text += "\n"
        new_text = text + block

    if new_text == text:
        return False
    path.write_text(new_text, encoding="utf-8")
    return True


def warn_stray_apps_key(text: str) -> Optional[str]:
    """Return a warning if BENCH_APPS is defined OUTSIDE the managed block."""
    outside = []
    inside = False
    for line in text.splitlines():
        if MANAGED_BEGIN in line:
            inside = True
        elif MANAGED_END in line:
            inside = False
        elif not inside and _KEY_RE.match(line):
            m = _KEY_RE.match(line)
            if m and m.group(1) == "BENCH_APPS":
                outside.append(line.strip())
    if outside:
        return (
            "BENCH_APPS is also defined outside the managed block "
            f"({'; '.join(outside)}). The managed block is appended last and "
            "wins, but consider deleting the stray line."
        )
    return None