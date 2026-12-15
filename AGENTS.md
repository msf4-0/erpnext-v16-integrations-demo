# AGENTS.md — comp_demo (complete ERPNext demo workspace)

> Authoritative stack architecture, ports, versions, and database durability:
> [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md).

Self-contained ERPNext v16 demo **and** the workspace that drives it. One docker
project (`comp_demo`), one build command, everything included: barcode/QR item
tracking, e-invoicing, drag-and-drop production planning, Shopify ↔ ERPNext via
Node-RED, plus the **erpnext-planner** and module-* agents used to build it.

The stack is split at the Compose level: `docker-compose.yml` is the standalone
ERPNext core (db + redis + bench + seeder), every integration is an opt-in
fragment under `compose/`, and `compose/full.yml` includes them all - that is
what the launchers target, so the normal flow is unchanged. Running
`docker-compose.yml` alone gives a core-only stack (no planner / Node-RED /
Metabase / webhook-sink services); see [`compose/README.md`](compose/README.md).

## Build & run (from the repository root)

```powershell
copy .env.example .env                        # if .env is missing (holds secrets — do not commit)
powershell -File .\infra\scripts\windows\up.ps1  # full build: stack + provision v16 + install apps + seed + verify
powershell -File .\infra\scripts\windows\up.ps1 -SkipProvision   # reuse an existing site (skip the long v16 provision)
powershell -File .\infra\scripts\windows\up.ps1 -SkipInstall     # reuse installed apps
powershell -File .\infra\scripts\windows\up.ps1 -SkipScheduler   # skip the planner image build (~6 min)
```

On Linux, use the native Bash core-site launcher (no PowerShell required):

```bash
cp .env.example .env   # if missing; set passwords before sharing the site
bash ./infra/scripts/linux/up-linux.sh            # build image, restore demo site, install 7 apps, start the stack
bash ./infra/scripts/linux/setup-linux.sh         # converge + verify the running stack (use on subsequent sessions)
bash ./infra/scripts/linux/setup-linux.sh --verify-only  # read-only health report
bash ./infra/scripts/linux/install-apps-linux.sh  # re-ensure the apps on an existing site (idempotent)
```

`up-linux.sh` is the whole deployment: it builds the image, restores the demo
site with demo data, installs all seven apps and starts the full stack (Metabase,
Node-RED, planner, webhook sink). `setup-linux.sh` is the Linux equivalent of
`setup.ps1`: it converges an existing stack, refreshes tokens as needed, rebuilds
the Node-RED flow, wires an available ngrok tunnel, seeds the demo data and
verifies the services. Use `--full` to delegate a rebuild to `up-linux.sh`;
`--full --wipe` deletes named volumes and requires an explicit confirmation.
`install-apps-linux.sh` only re-ensures the apps on an existing site.

Full build ≈ 25–35 min. Status/down/logs (also usable directly):

```powershell
docker compose -p comp_demo --env-file .env --env-file versions.env -f compose/full.yml ps
docker compose -p comp_demo --env-file .env --env-file versions.env -f compose/full.yml down      # stop, keep volumes
docker compose -p comp_demo --env-file .env --env-file versions.env -f compose/full.yml down -v   # WIPE the site and named volumes
```

## Endpoints

| Service | URL | Notes |
| --- | --- | --- |
| ERPNext (Desk + REST) | http://localhost:8000 | `Administrator` / `admin`, site `frontend` |
| Manufacturing Analytics (inside ERPNext) | http://localhost:8000/metabase | Frappe page embedding the Metabase dashboard |
| Metabase | http://localhost:3005 | `admin@demo.local` / `DemoPass2026!` |
| Production planner | http://localhost:3001 | drag-and-drop scheduling; user `planner@fix.local` |
| Node-RED (Shopify bridge) | http://localhost:1880 | flow: `integrations/node-red/flows.json` |
| ngrok API | http://localhost:4040 | host ngrok binary (no container) |

## Features in the build

- **Barcode / QR item tracking** — `barcode_shrdc` (v16-fixed, source in `apps/barcode`), `Barcode Printing` doctype; server-side rasterisation deps pre-installed.
- **E-invoicing** — `` (alyf-de, version-16 branch).
- **Drag-and-drop production planning** — the `scheduler` service + `seed_planner_demo.py` demo data (Work Orders ↔ Job Cards).
- **Shopify ↔ ERPNext** — `shopify` app + Node-RED flow + ngrok webhooks; store `SHOPIFY_STORE` in `.env`.
- **Frappe Flow (v16.60+)** — `frappe.flow` chat at `/flow`; runs as a bench-local daemon on `flow-server/flow.sock`, provisioned and started by `bench flow-server setup` on every bench container start.

## Agents (this workspace)

| Agent | Mode | Purpose |
| --- | --- | --- |
| `erpnext-planner` | primary | Question-first ERPNext consultant: runs the 10-phase interview (`.opencode/agents/references/question-bank.md`), then Spec + Impact Matrix, waits for "approved" before coding. |
| `erpnext-test-runner` | subagent | Builds/rebuilds/tears down the comp_demo stack for testing a change. |
| `module-developer` | primary | Authors new doctypes/features into an app repo under `apps/`, verified on comp_demo. |
| `module-installer` | primary | Provisions the comp_demo sandbox and installs named custom apps. |
| `module-fixer` | primary | Fixes already-installed modules in the running comp_demo bench. |

Skills live in `.opencode/skills/` (interview, doctype-builder, production-workflow, demo-data, test-sandbox, …). Sub-agents imported from `the external ERPNext AI Script workspace`; planner + test-runner from `the external SHRDC OpenCode ERP workspace`. After editing any agent/skill/config, **restart opencode**.

## Gotchas

- **On the original Windows Docker Desktop host, `docker compose up -d` HANGS.** The Windows launcher uses `create` + `start`; Linux uses `docker compose up -d`.
- **The DB lives in the `db_data` named volume** mounted at `/var/lib/mysql` and persists across container and Docker restarts. `docker compose -p comp_demo --env-file .env --env-file versions.env -f compose/full.yml down -v` deletes it; see [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md).
- **Frappe Flow needs its daemon.** `docker exec comp_demo-bench-1 bash -lc 'cd /home/frappe/frappe-bench && bench flow-server status'` must say `running`; if it says `not running`, read `logs/flow-server-boot.log` and `logs/flow-server.log`. The bench `command:` starts it on every boot, and the image must bake `procps` because the daemon lifecycle shells out to `ps`. Manual recovery: `... bench flow-server setup`.
- Verification is **REST-based** (`/api/resource/...`), not UI-based. Never treat a returned UI action as proof of change.
- **Bench image app selection**: `BENCH_APPS=none` (or `BENCH_APPS="<apps>"`,
  or per-app `BENCH_APPS_*` keys) in `.env` controls which custom apps get
  baked (`infra/docker/select-apps.sh`, resolved install list at
  `/usr/local/bin/comp-demo-apps.list`). Default = all apps. The list-aware
  tools (`install-apps-linux.sh`, `install-all-apps.sh`, `verify-deployment.sh`)
  follow the selection; `setup*`/`up*` launchers assume the full stack.
  Test: `bash tests/test-select-apps.sh`.
- Never run destructive flows (`down -v`, cancel/delete/submit financial docs) without explicit confirmation.
- The native Linux workflows (`up-linux.sh`, `setup-linux.sh`, and
  `install-apps-linux.sh`) use Bash and do not require `pwsh`.
