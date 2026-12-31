# compose/ - stack topology: core + opt-in fragments

The stack is split so that **ERPNext core runs standalone** and every
integration is an opt-in Compose fragment. One project (`comp_demo`), one
build command - the fragments are only there so you can choose what runs
besides the core.

| File | What it adds | Services |
| --- | --- | --- |
| `../docker-compose.yml` | the base: ERPNext bench, MariaDB, Redis x2, one-shot seeder | `bench`, `seed`, `db`, `redis-cache`, `redis-queue` |
| `planner.yml` | drag-and-drop production planner (port 3001) | `scheduler` |
| `shopify-bridge.yml` | Shopify <-> ERPNext bridge (port 1880) | `node-red` |
| `metabase.yml` | BI / analytics dashboard (port 3005) | `metabase` |
| `webhook-sink.yml` | tunnel-free webhook receiver (port 8088) | `webhook-sink` |
| `apps-barcode.yml`, `apps-shopify.yml`, `apps-item-tracking.yml`, `apps-metabase-integration.yml`, `apps-my-invois.yml` | per-app image-bake selectors (`BENCH_APPS_*` build args merged into `bench`) | *(none - they deepen the core `bench` service)* |
| `full.yml` | `include:` core + all fragments | everything |

## How to run

```bash
# Full stack (what the launchers do; default):
docker compose -p comp_demo --env-file .env --env-file versions.env -f compose/full.yml config

# Core only (ERPNext + db + redis + seeder):
docker compose -p comp_demo --env-file .env --env-file versions.env -f docker-compose.yml config
```

The Windows/Linux launchers (`up.ps1`, `setup.ps1`, `start.ps1`, `up-linux.sh`,
`setup-linux.sh`) target `compose/full.yml`, so `.\up.ps1` / `bash up-linux.sh`
still bring up the whole demo unchanged.

## Custom subsets

Fragments are written for the `include:` model - their relative paths resolve
against `compose/`. To run a subset, make your own include file next to them:

```yaml
# compose/my-stack.yml
name: comp_demo
include:
  - ../docker-compose.yml
  - planner.yml
  - metabase.yml
```

then `docker compose -f compose/my-stack.yml up -d`. Do NOT mix a fragment in
with `-f docker-compose.yml -f compose/planner.yml`: with multiple `-f` flags
Compose resolves every relative path against the project directory instead of
the fragment's directory, and the `../` prefixes break.

## Path rule (why the `../` prefixes)

Compose resolves the relative paths inside an **included** file against that
file's own directory. So inside `compose/*.yml`, `../apps/planner` means
`<repo>/apps/planner`. The core `docker-compose.yml` keeps plain repo-root
paths (`./data/seeds`, build context `.`) because it lives at the root - those
resolve correctly both when it is the main file and when it is included.

## Controlling which apps get baked into the bench image

The five `apps-*.yml` fragments deep-merge one `BENCH_APPS_*` build arg each
into the core `bench` service, and `docker-compose.yml` carries the master
`BENCH_APPS` arg. At build time `infra/docker/select-apps.sh` resolves them
into the actual app set:

| `.env` setting | Image contents |
| --- | --- |
| nothing set (default) | ALL vendored apps (backwards compatible) |
| `BENCH_APPS=none` | core only: frappe + erpnext |
| `BENCH_APPS="barcode_shrdc my_invois"` | exactly those apps (master wins) |
| any `BENCH_APPS_*=1` | selection mode: only the enabled apps |

The resolved install list is baked to `/usr/local/bin/comp-demo-apps.list`
inside the image; `install-all-apps.sh`, `install-apps-linux.sh` and
`verify-deployment.sh` all read it (with a hardcoded fallback for images
published before the list existed). Unit tests: `bash tests/test-select-apps.sh`.

Two consequences to know before running a reduced image:

- `setup.ps1` / `setup-linux.sh` / `up*.ps1` / `up-linux.sh` assume the FULL
  app set and its demo data (barcode workspaces, render deps, tokens). For a
  reduced image use the list-aware tools: `install-apps-linux.sh`,
  `docker compose exec bench bash /usr/local/bin/install-all-apps.sh`,
  `ops/scripts/verify-deployment.sh`.
- Restoring the full demo dump onto a core-only image converges on its own:
  the dump's `tabInstalled Application` lists every custom app, but with only
  frappe + erpnext in `sites/apps.txt` the first `bench migrate` removes the
  orphaned DocTypes/Workspaces. That is Frappe's standard cleanup, not a bug.

## Gotchas

- `--project-directory` overrides where `include:` entries resolve. Don't pass
  it together with `-f compose/full.yml` unless it points at `compose/`'s
  parent (the repo root) AND you account for the shift - the launchers simply
  don't pass it.
- Named volumes follow their fragment: `node_red_data` lives in
  `shopify-bridge.yml`, `webhook_sink_data` in `webhook-sink.yml`. Running
  core-only never creates them; `down -v` on `full.yml` removes them.
- ngrok is not a container in any fragment - the host binary is used (see
  AGENTS.md).
