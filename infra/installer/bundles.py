"""Bundle catalogue for the comp_demo installer.

A bundle pairs:
  * custom ERPNext apps to BAKE into the bench image (apps-*.yml fragments,
    resolved through infra/docker/select-apps.sh via the BENCH_APPS master
    build arg the installer writes into .env), and
  * compose service fragments to include (planner, shopify-bridge, metabase,
    webhook-sink).

Keep this table in sync with compose/full.yml and infra/docker/select-apps.sh.
The unit tests in tests/test_installer.py assert every fragment listed here
exists on disk and that "full" covers everything.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, Tuple

# Custom apps vendored under apps/ (order = install order, matches
# /usr/local/bin/comp-demo-apps.list written by select-apps.sh). frappe and
# erpnext ship in the base image and are never listed here.
KNOWN_APPS: Tuple[str, ...] = (
    "barcode_shrdc",
    "shopify",
    "item_tracking",
    "metabase_integration",
    "my_invois",
)

# App -> compose fragment that bakes it into the bench image (build-arg key).
APP_BAKE_FRAGMENT: Dict[str, str] = {
    "barcode_shrdc": "apps-barcode.yml",
    "shopify": "apps-shopify.yml",
    "item_tracking": "apps-item-tracking.yml",
    "metabase_integration": "apps-metabase-integration.yml",
    "my_invois": "apps-my-invois.yml",
}

# App -> service fragments that only make sense alongside the app. Adding an
# app through --apps therefore also brings its supporting services.
APP_SERVICE_FRAGMENTS: Dict[str, Tuple[str, ...]] = {
    "shopify": ("shopify-bridge.yml", "webhook-sink.yml"),
    "metabase_integration": ("metabase.yml",),
}

# Canonical fragment order - keeps the generated compose/stack.local.yml
# deterministic no matter how a selection was assembled.
CANONICAL_FRAGMENTS: Tuple[str, ...] = (
    "apps-barcode.yml",
    "apps-shopify.yml",
    "apps-item-tracking.yml",
    "apps-metabase-integration.yml",
    "apps-my-invois.yml",
    "planner.yml",
    "shopify-bridge.yml",
    "metabase.yml",
    "webhook-sink.yml",
)

# Fragment -> the compose service it adds (for start/stop/logs/status).
FRAGMENT_SERVICE: Dict[str, str] = {
    "planner.yml": "scheduler",
    "shopify-bridge.yml": "node-red",
    "metabase.yml": "metabase",
    "webhook-sink.yml": "webhook-sink",
}


@dataclass(frozen=True)
class Bundle:
    name: str
    description: str
    apps: Tuple[str, ...]
    # Service fragments not derived from an app (e.g. the planner has no app).
    service_fragments: Tuple[str, ...] = ()
    # Default for --demo-data: True restores the SQL dumps, False provisions a
    # fresh empty site. "full" is the demo experience; reduced installs are not.
    demo_data_default: bool = False


_ALL_SERVICE_FRAGMENTS = tuple(
    f for f in CANONICAL_FRAGMENTS if f in FRAGMENT_SERVICE
)

BUNDLES: Dict[str, Bundle] = {
    "base": Bundle(
        name="base",
        description="ERPNext core only (db + redis + bench + seed), no custom apps",
        apps=(),
    ),
    "barcode": Bundle(
        name="barcode",
        description="Barcode/QR item tracking (barcode_shrdc + item_tracking)",
        apps=("barcode_shrdc", "item_tracking"),
    ),
    "commerce": Bundle(
        name="commerce",
        description="Shopify bridge (shopify app + Node-RED + webhook sink)",
        apps=("shopify",),
    ),
    "analytics": Bundle(
        name="analytics",
        description="Manufacturing analytics (metabase_integration + Metabase)",
        apps=("metabase_integration",),
    ),
    "einvoicing": Bundle(
        name="einvoicing",
        description="Malaysia e-invoicing (my_invois)",
        apps=("my_invois",),
    ),
    "planning": Bundle(
        name="planning",
        description="Drag-and-drop production planner (scheduler service only)",
        apps=(),
        service_fragments=("planner.yml",),
    ),
    "full": Bundle(
        name="full",
        description="Everything: all apps + all services + demo data",
        apps=KNOWN_APPS,
        service_fragments=("planner.yml",),
        demo_data_default=True,
    ),
}

DEFAULT_BUNDLE = "full"


def known_app(app: str) -> bool:
    return app in KNOWN_APPS