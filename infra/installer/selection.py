"""Resolve a bundle + overrides into a concrete install selection."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, List, Optional, Tuple

from bundles import (
    APP_BAKE_FRAGMENT,
    APP_SERVICE_FRAGMENTS,
    BUNDLES,
    CANONICAL_FRAGMENTS,
    DEFAULT_BUNDLE,
    KNOWN_APPS,
)


class SelectionError(Exception):
    """Bad bundle name / app name / override combination."""


@dataclass(frozen=True)
class Selection:
    bundle: str
    apps: Tuple[str, ...]
    fragments: Tuple[str, ...]
    demo_data: bool
    # True when the app set differs from what a previous manifest recorded -
    # the bench image must be rebuilt for the change to take effect.
    demo_data_forced: bool = False


def _sort_fragments(fragments: Iterable[str]) -> Tuple[str, ...]:
    order = {name: i for i, name in enumerate(CANONICAL_FRAGMENTS)}
    unique = sorted(set(fragments), key=lambda f: order.get(f, len(order)))
    return tuple(unique)


def _fragments_for(apps: Tuple[str, ...], service_extras: Tuple[str, ...]) -> Tuple[str, ...]:
    frags: List[str] = []
    for app in apps:
        if app in APP_BAKE_FRAGMENT:
            frags.append(APP_BAKE_FRAGMENT[app])
        frags.extend(APP_SERVICE_FRAGMENTS.get(app, ()))
    frags.extend(service_extras)
    return _sort_fragments(frags)


def resolve(
    bundle_name: Optional[str] = None,
    add_apps: Iterable[str] = (),
    remove_apps: Iterable[str] = (),
    demo_data: Optional[bool] = None,
) -> Selection:
    """Bundle + --apps/--no-app overrides -> Selection.

    Raises SelectionError on unknown bundle or app names, and when an app is
    removed that is not part of the (already resolved) selection.
    """
    name = (bundle_name or DEFAULT_BUNDLE).strip()
    if name not in BUNDLES:
        raise SelectionError(
            f"unknown bundle '{name}' (available: {', '.join(sorted(BUNDLES))})"
        )
    bundle = BUNDLES[name]

    apps = list(bundle.apps)
    for app in add_apps:
        app = app.strip()
        if not app:
            continue
        if app not in KNOWN_APPS:
            raise SelectionError(
                f"unknown app '{app}' (known apps: {', '.join(KNOWN_APPS)})"
            )
        if app not in apps:
            apps.append(app)
    for app in remove_apps:
        app = app.strip()
        if not app:
            continue
        if app not in KNOWN_APPS:
            raise SelectionError(
                f"unknown app '{app}' (known apps: {', '.join(KNOWN_APPS)})"
            )
        if app not in apps:
            raise SelectionError(
                f"--no-app {app}: app is not part of bundle '{name}' "
                f"(selection before removal: {' '.join(apps) or 'none'})"
            )
        apps.remove(app)

    # Keep the canonical install order regardless of how the set was built.
    ordered = tuple(a for a in KNOWN_APPS if a in apps)
    fragments = _fragments_for(ordered, bundle.service_fragments)

    if demo_data is None:
        demo = bundle.demo_data_default
        forced = False
    else:
        demo = demo_data
        forced = demo_data and set(ordered) != set(KNOWN_APPS)

    return Selection(
        bundle=name,
        apps=ordered,
        fragments=fragments,
        demo_data=demo,
        demo_data_forced=forced,
    )


def services_for(selection: Selection) -> Tuple[str, ...]:
    """Compose service names the selection adds on top of the core stack."""
    from bundles import FRAGMENT_SERVICE

    return tuple(
        FRAGMENT_SERVICE[f] for f in selection.fragments if f in FRAGMENT_SERVICE
    )


def merge_selection(
    current: Selection,
    current_fragments: Tuple[str, ...],
    bundle_name: Optional[str] = None,
    add_apps: Iterable[str] = (),
    remove_apps: Iterable[str] = (),
    demo_data: Optional[bool] = None,
) -> Selection:
    """Layer a new bundle/apps on top of what is ALREADY installed.

    Used by `install add`: the result is the union of the current app set,
    the named bundle's apps and any --apps, minus --no-app. Service fragments
    are unioned the same way (the planner fragment has no app of its own, so
    fragments cannot always be re-derived from apps alone - the manifest's
    recorded fragments are the base).
    """
    apps = list(current.apps)
    fragments = list(current_fragments)

    if bundle_name:
        if bundle_name not in BUNDLES:
            raise SelectionError(
                f"unknown bundle '{bundle_name}' "
                f"(available: {', '.join(sorted(BUNDLES))})"
            )
        bundle = BUNDLES[bundle_name]
        for app in bundle.apps:
            if app not in apps:
                apps.append(app)
        fragments.extend(bundle.service_fragments)

    for app in add_apps:
        app = app.strip()
        if not app:
            continue
        if app not in KNOWN_APPS:
            raise SelectionError(
                f"unknown app '{app}' (known apps: {', '.join(KNOWN_APPS)})"
            )
        if app not in apps:
            apps.append(app)

    for app in remove_apps:
        app = app.strip()
        if not app:
            continue
        if app not in KNOWN_APPS:
            raise SelectionError(
                f"unknown app '{app}' (known apps: {', '.join(KNOWN_APPS)})"
            )
        if app not in apps:
            raise SelectionError(
                f"--no-app {app}: app is not currently installed "
                f"(installed: {' '.join(apps) or 'none'})"
            )
        apps.remove(app)

    ordered = tuple(a for a in KNOWN_APPS if a in apps)
    # Bake + app-service fragments are fully re-derived from the final app
    # set (so removing an app also removes its shopify-bridge etc.). Bundle-
    # level fragments (planner.yml has no app) survive from the current set.
    derived = set(_fragments_for(ordered, ()))
    app_service_frags = {
        f for frags in APP_SERVICE_FRAGMENTS.values() for f in frags
    }
    bake_frags = set(APP_BAKE_FRAGMENT.values())
    kept = [
        f for f in fragments
        if f not in derived and f not in app_service_frags and f not in bake_frags
    ]
    all_frags = sorted(derived | set(kept), key=_fragment_order)

    label = bundle_name if bundle_name else current.bundle
    if demo_data is None:
        demo = current.demo_data
        forced = False
    else:
        demo = demo_data
        forced = demo_data and set(ordered) != set(KNOWN_APPS)

    return Selection(
        bundle=label,
        apps=ordered,
        fragments=tuple(all_frags),
        demo_data=demo,
        demo_data_forced=forced,
    )


def _fragment_order(name: str) -> int:
    try:
        return CANONICAL_FRAGMENTS.index(name)
    except ValueError:
        return len(CANONICAL_FRAGMENTS)