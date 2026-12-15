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
