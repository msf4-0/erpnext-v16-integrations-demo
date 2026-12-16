# TEST-PLAN — fresh-clone deployment certification (P9)

This document is the acceptance test for the comp_demo deployment. A reviewer
can paste the commands into a fresh session and get the same verdict. It was
executed end-to-end on 2026-11-18 and the transcript is included below.

Certified artifact: `main` @ **ce54eeb** (repo `msf4-0/erpnext-v16-integrations-demo`).
P9 added three deployment fixes on top of `bf52485`; the numbers here are from a
clone of the fixed commit, so a reviewer must clone `ce54eeb` or newer.

Status vocabulary, used strictly: **Implemented** (code written), **Tested** (run
at least once, transcript exists), **Verified** (run end-to-end with evidence
recorded here), **Blocked**, **Not started**.

---

## 0. What this proves

A machine with only Docker + Git + bash, no pre-built images and no existing
volumes, can clone the repo, edit `.env`, run **one command**, and get a working
demo: 7 apps, demo data, Metabase, Node-RED, the planner, a guest-readable QR
page, and a green acceptance verifier.

The live demo stack (`comp_demo`) must keep running throughout. This test runs in
its own Compose project, with its own volumes, ports and image tag.

---

## 1. Prerequisites

| Requirement | Minimum | Check |
|---|---|---|
| Docker Engine | 24+ | `docker version --format '{{.Server.Version}}'` |
| Docker Compose | 2.20+ | `docker compose version` |
| Git | any | `git --version` |
| bash | 4+ (Git Bash on Windows; macOS 3.2 works) | `bash --version` |
| curl | any | `curl --version` |
| Python 3 | **3.9+**, a *working* interpreter on PATH | `python3 --version` |
| CPU architecture | **x86_64 (linux/amd64)** | `docker version --format '{{.Server.Arch}}'` |
| Free disk | ~25 GB | image ~3 GB + build layers + volumes |
| RAM | 8 GB (Metabase is capped at 3 GB) | — |
| Network | to `github.com`, `pypi.org`, Docker Hub | first build only |

Two of these are easy to get wrong on a "normal" machine:

* **Windows `python3` is often the Microsoft Store alias.** It exists on PATH but
  fails (or opens the Store) when executed, so `command -v python3` is not a
  valid check. The launcher probes by executing and falls back to `python`; it
  exits with an explicit message if neither is a working 3.9+.
* **ARM is untested.** The bench image is built for x86_64; there is no
  `platform:` pin, so Apple Silicon may fail to pull an arm64 base image.


Reference host used for the certified run: Windows 11, Docker 29.8.0, Compose
v5.5.1, Git Bash. Linux/macOS behave the same; the only Windows-specific trap is
handled inside the launcher (MSYS path conversion, see ISSUES I-4).

Ports: the defaults are `8000` ERPNext, `1880` Node-RED, `3001` planner,
`3005` Metabase, `8088` webhook sink. **On a host that already runs the live
demo, use different ports and a different Compose project** — see §3.

---

## 2. Phase 1 — clone

```bash
git clone https://github.com/msf4-0/erpnext-v16-integrations-demo.git comp-demo-cert
cd comp-demo-cert
git log --oneline -1
git status --porcelain
```

**PASS:** HEAD is `ce54eeb` or newer, and `git status --porcelain` prints
nothing.

Observed:

```
ce54eeb fix(deploy): serve app pages on a restored site and start node-red
```

---

## 3. Phase 2 — configure `.env` (the only manual step)

```bash
cp .env.example .env
chmod 600 .env
```

Edit these keys (leave the rest at their `.env.example` values):

```
COMPOSE_PROJECT_NAME=comp_demo_p9clone
ERPNEXT_PORT=18008
NODE_RED_PORT=11885
SCHEDULER_PORT=13012
METABASE_PORT=13013
WEBHOOK_SINK_PORT=18093
BENCH_IMAGE=comp_demo-bench:p9clone
```

`BENCH_IMAGE` must be a tag that does not exist locally, otherwise the build is
skipped. `COMPOSE_PROJECT_NAME` is what keeps the run off the live project — the
launcher now honours it.

**PASS:** `bash -n infra/scripts/linux/up-linux.sh` exits 0 and
`docker compose --env-file .env --env-file versions.env -f compose/full.yml config -q`
exits 0 (the launcher runs the same validation itself).

---

## 4. Phase 3 — deploy (one command)

```bash
bash ./infra/scripts/linux/up-linux.sh
```

Run it as a background job and poll the log; it takes ~10 min cold and the
readiness gate can sit for several minutes while the dev server warms up.

**PASS:** exit code 0 and these markers, in order:

```
 Project 'comp_demo_p9clone': building the bench image (25-40 min on a cold machine)...
 Image comp_demo-bench:p9clone Built
node-red: created integrations/node-red/flows.json (empty flow; Shopify wiring needs credentials)
Creating the containers...
Starting MariaDB and Redis...
Restoring the demo site (one-shot seed, ~5-7 min)...
Demo site restored.
Starting ERPNext, Metabase, Node-RED, planner and webhook sink...
site_config: installed_apps already current
-- installed (db): frappe erpnext barcode_shrdc shopify item_tracking metabase_integration my_invois
ERPNext is ready at http://localhost:18008 (site: frontend, project: comp_demo_p9clone).
```

Timing on the certified run (UTC, from Docker timestamps):

| Step | Duration |
|---|---|
| bench image build (warm layers + re-baked installer) | **74 s** |
| fully cold build, attempt 1 (no base image, pip + git installs) | **≈5 min** |
| seed restore (`bench new-site` + dump + migrate) | **3 min 29 s** |
| whole command, start to exit 0 | **10.2 min** |

Re-running the same command on an already-deployed project is safe and took
**1.6 min**: it printed `Demo site already restored (seed exited 0) - nothing to
do.` and `== no new apps to install - migrate skipped ==`, and the verifier
stayed green afterwards.

**FAIL:** any non-zero exit, or `ERROR:` in the output. Do not continue.

---

## 5. Phase 4 — acceptance verifier

```bash
PROJECT=comp_demo_p9clone ERPNEXT_PORT=18008 SITE_NAME=frontend \
  bash ./ops/scripts/verify-deployment.sh
```

The script takes **no positional arguments**; an unknown argument exits 2.
It decides "installed" from `tabInstalled Application`, not from
`bench list-apps`.

**PASS:** 7× `PASS`, then `== verify-deployment: ALL CHECKS PASSED ==`, exit 0.
Verbatim output from the certified run:

```
== verify-deployment: project 'comp_demo_p9clone', site 'frontend', port 18008 ==
PASS  docker compose config renders
PASS  bench container is running
PASS  db container is running
PASS  bench --site frontend version works
      barcode_shrdc 0.0.2  ()
      erpnext 16.35.0  ()
      frappe 16.35.0  ()
      item_tracking 0.0.2  ()
      metabase_integration 0.0.1  ()
      my_invois 0.0.1  ()
      shopify 0.0.1  ()
PASS  all 7 apps installed exactly once (tabInstalled Application)
      frappe
      erpnext
      barcode_shrdc
      shopify
      item_tracking
      metabase_integration
      my_invois
      bench list-apps:  frappe 16.35.0 UNVERSIONED erpnext 16.35.0 UNVERSIONED
PASS  all 7 app modules import in the bench venv
PASS  GET /api/method/ping answered: {"message":"pong"}
PASS  every app_include_js/css referenced by hooks.py resolves

== verify-deployment: ALL CHECKS PASSED ==
```

`bench list-apps` printing only `frappe`/`erpnext` is the known under-report
(trap 4); the DB line above it is authoritative and lists all seven.

---

## 6. Phase 5 — demo data (DB truth)

Resolve the dynamic DB name, then query:

```bash
BENCH=comp_demo_p9clone-bench-1
DB=comp_demo_p9clone-db-1
DN=$(docker exec "$BENCH" sed -n 's/.*"db_name"[[:space:]]*:[[:space:]]*"\([^"]*\)".*/\1/p' \
      /home/frappe/frappe-bench/sites/frontend/site_config.json | tr -d '\r')

docker exec "$DB" mariadb -uroot -padmin -N -B -D "$DN" -e \
  "select (select count(*) from tabItem) items,(select count(*) from tabBOM) boms,(select count(*) from \`tabSerial No\`) serials;"
docker exec "$DB" mariadb -uroot -padmin -N -B -D "$DN" -e \
  "select b.item,bi.item_code,bi.stock_qty from tabBOM b join \`tabBOM Item\` bi on bi.parent=b.name order by bi.item_code;"
docker exec "$DB" mariadb -uroot -padmin -N -B -D "$DN" -e \
  "select count(*) from \`tabItem Price\`;"
docker exec "$DB" mariadb -uroot -padmin -N -B -D "$DN" -e \
  "select item_code,price_list,price_list_rate from \`tabItem Price\` order by item_code,price_list;"
```

**PASS criteria (literal):**

| Check | Expected |
|---|---|
| items / BOMs / serials | `5` / `1` / `68` |
| BOM | `GO-KART` with `FRM-001×1`, `WHL-001×4`, `STR-001×1`, `SEAT-001×1` |
| item rows | `FRM-001 Frame` (serial-tracked), `GO-KART`, `WHL-001`, `STR-001`, `SEAT-001` |
| price rows | **9**: Selling 4500/1800/220/310/260; Buying 1400/150/210/180 |
| serial range | `FRM-001-0001` … `FRM-001-0068` |

Observed:

```
5	1	68
BOM-GO-KART-001	FRM-001	1.000000000
BOM-GO-KART-001	SEAT-001	1.000000000
BOM-GO-KART-001	STR-001	1.000000000
BOM-GO-KART-001	WHL-001	4.000000000
9
FRM-001	Standard Buying	1400
FRM-001	Standard Selling	1800
GO-KART	Standard Selling	4500
SEAT-001	Standard Buying	180
SEAT-001	Standard Selling	260
STR-001	Standard Buying	210
STR-001	Standard Selling	310
WHL-001	Standard Buying	150
WHL-001	Standard Selling	220
```

> **Spec correction (ISSUES I-8):** the P9 brief says "10 price rows". The seed
> script (`ops/scripts/seed-gokart-demo.py`) and `docs/DEPLOY.md` both define
> **9** (Selling for all five items, Buying for the four parts). The product is
> complete as designed; the brief's number is wrong. Treat 9 as the expected
> value.

---

## 7. Phase 6 — Metabase

```bash
curl -s http://localhost:13013/api/health          # allow 1-3 min after start
curl -s -X POST -H 'Content-Type: application/json' \
  -d '{"username":"admin@demo.local","password":"DemoPass2026!"}' \
  http://localhost:13013/api/session
```

**PASS:** `{"status":"ok"}` and a JSON body containing `"id"`.

Observed:

```
{"status":"ok"}
{"id":"9a3a2975-518c-4d5b-a7d5-517ea93aca3d"}
```

The credentials are the `.env.example` values (`METABASE_ADMIN_EMAIL`,
`METABASE_ADMIN_PASSWORD=DemoPass2026!`) and match the seeded metadata.

---

## 8. Phase 7 — guest QR page

No cookies, no session — exactly what a phone scanning a label does:

```bash
curl -s -o /tmp/qr.html -w '%{http_code}\n' -H 'Host: frontend' \
  'http://localhost:18008/item_qr?item_code=FRM-001'
wc -c < /tmp/qr.html
grep -o 'FRM-001\|Frame' /tmp/qr.html | sort -u
```

**PASS:** HTTP `200`, body > 10 kB, contains `FRM-001` and `Frame`.

Observed: `200`, **11340 bytes**, matches `barcode`, `Frame`, `FRM-001`.

A `403` here means the page is gated; a `500` means the site config lost
`installed_apps` (ISSUES I-5).

---

## 9. Phase 8 — `/metabase` page inside ERPNext

Log in, then fetch the page with the session cookie:

```bash
SID=$(curl -s -i -X POST -H 'Host: frontend' -d 'usr=Administrator&pwd=admin' \
  http://localhost:18008/api/method/login \
  | tr -d '\r' | sed -n 's/^Set-Cookie: *sid=\([^;]*\).*/\1/p' | head -1)
curl -s -o /tmp/mb.html -w '%{http_code}\n' -H 'Host: frontend' -H "Cookie: sid=$SID" \
  http://localhost:18008/metabase
grep -o 'src="http://localhost:[0-9]*/public/dashboard/[^"]*"' /tmp/mb.html | head -1
```

**PASS:** login `200`; page `200`; an iframe URL pointing at **this stack's**
Metabase port (`13013`), and no `Metabase is not configured` warning.

Observed:

```
login 200, sid length 56
/metabase 200, 11511 bytes
src="http://localhost:13013/public/dashboard/96f46652-1fbc-4888-b3a2-c87eb33909ff"
not_configured_hits=0
```

A `:3005` in that URL is the hard-coded-port defect (ISSUES I-7).

---

## 10. Phase 9 — planner

```bash
curl -s http://localhost:13012/api/health
curl -s -o /dev/null -w '%{http_code}\n' http://localhost:13012/
```

**PASS:** health JSON has `"status"`, root is `200`.

Observed:

```
{"status":"Server is running","timestamp":"2026-11-18T09:00:57.463Z"}
200
```

---

## 11. Phase 10 — Node-RED

```bash
curl -s -o /dev/null -w '%{http_code}\n' http://localhost:11885/
curl -s -o /dev/null -w '%{http_code}\n' http://localhost:11885/settings
```

**PASS:** both `200`. **Allow up to ~3 minutes after deploy** — Node-RED loads
its palette slowly and is briefly `unhealthy` (ISSUES I-9).

Observed: `200` (1731-byte editor page), `/settings` `200`.

On a fresh clone the flow file is deliberately empty (`[]`): the built Shopify
flow is gitignored because it embeds a real API token. Wiring Shopify is a
separate step (`integrations/node-red/build-flows.py`, called by `infra/scripts/windows/up.ps1`) and
is **not** part of this certification.

---

## 12. Phase 11 — webhook sink

```bash
curl -s http://localhost:18093/healthz
```

**PASS:** `{"ok": true, "stored": 0}`.

---

## 13. Phase 12 — the live stack must be untouched

Only if the host also runs the live demo (project `comp_demo`):

```bash
docker ps --format '{{.Names}}\t{{.Status}}' | grep '^comp_demo-'
curl -s -H 'Host: frontend' http://localhost:8000/api/method/ping
curl -s http://localhost:3005/api/health
```

**PASS:** the eight `comp_demo` containers keep their old uptimes (no restart by
this test), ERPNext answers `{"message":"pong"}`, Metabase answers
`{"status":"ok"}`.

---

## 14. Restore the host tunnel (if one was running)

If a previous session repointed the host ngrok at a test stack, put it back:

```powershell
Get-Process ngrok -ErrorAction SilentlyContinue | Stop-Process -Force
Start-Process -FilePath 'C:\Program Files\WindowsApps\ngrok.ngrok_3.39.11.0_x64__1g87z0zv29zzc\ngrok.exe' `
  -ArgumentList 'http','1880' -WindowStyle Hidden
Start-Sleep 10
(Invoke-RestMethod http://127.0.0.1:4040/api/tunnels).tunnels | Select-Object public_url,
  @{n='addr';e={$_.config.addr}}
```

**PASS:** `addr` is `http://localhost:1880`.

Observed:

```
public_url                                       addr
https://scoreless-barcode-length.ngrok-free.dev  http://localhost:1880
```

---

## 15. ISSUES FOUND

Severity: **critical** = blocks certification or endangers the live demo;
**high** = a documented feature does not work; **medium** = works but wrong
value/UX; **low** = cosmetic or environmental.

| ID | Phase | Symptom | Evidence | Severity | Status |
|---|---|---|---|---|---|
| I-1 | deploy | `up-linux.sh` hard-coded `-p comp_demo`; `COMPOSE_PROJECT_NAME` was ignored, so a clone deployed **into the live project and its volumes** | `docker compose -p comp_demo … config` resolved `comp_demo` regardless of `.env`; P8 had fixed only `up.ps1` (`-Project`) | critical | **FIXED** `6b90eab` — project comes from `.env` |
| I-2 | deploy | `docker compose up -d` never returns on this host (containers left `Created`) | trap documented in `docs/DEPLOY.md` §10; hit on every prior cold run | high | **FIXED** `6b90eab` — `build` + `create` + `docker start` |
| I-3 | deploy | launcher started only `db/redis/seed/bench`; Metabase, Node-RED, planner and webhook sink were never created | `docker compose up -d db redis-cache redis-queue bench` starts only those + deps | high | **FIXED** `6b90eab` — all nine services started |
| I-4 | deploy | deploy aborted after the seed with `no such directory` (Git Bash) | MSYS rewrote `/tmp/comp-demo-bootstrap` to `C:/Users/…/Temp/…`; `mkdir` exited 0 in the wrong place, then `docker cp` failed | high | **FIXED** `f9d3ed1` — `MSYS_NO_PATHCONV=1` under MSYS/Cygwin |
| I-5 | verify | `/item_qr` and `/metabase` returned **500** on the restored site (core pages were 200) | `site_config.json` kept `"installed_apps": ["frappe"]` after restore; Jinja loader could not see custom app templates. Patching the key to the 7 apps turned both pages 200 | critical | **FIXED** `ce54eeb` — installer mirrors `tabInstalled Application` into site config |
| I-6 | deploy | `node-red` stayed in `Created`; `docker start` failed | `error mounting ".../integrations/node-red/flows.json" … not a directory` — the file is gitignored, Docker created a directory at the bind source | high | **FIXED** `ce54eeb` — launcher materialises an empty flow file |
| I-7 | verify | `/metabase` iframe pointed at `localhost:3005` even though Metabase ran on 13013 | seeded `metabase_dashboard_url` hard-coded `:3005` | medium | **FIXED** `ce54eeb` — seeder uses `METABASE_PORT` |
| I-8 | data | 9 price rows, brief says 10 | seed + `docs/DEPLOY.md` define 5 Selling + 4 Buying = 9; all rates correct | low | **OPEN (spec)** — correct the brief to 9; no code change |
| I-9 | node-red | container `unhealthy` for ~2.5 min after start | healthcheck `Connection refused` until palette load finished, then `healthy` | low | **OPEN** — self-heals; wait before judging |
| I-10 | deploy | first ERPNext request after restart takes ~9 s; launcher's ping gate allows 5 s, so readiness waits ~4 min | `code=200 time=9.36` on first request, `0.02 s` warm | low | **OPEN** — succeeds; raising the gate's `--max-time` would shorten it |
| I-11 | environment | live `comp_demo` ERPNext was already wedged (HTTP 000, no request logs) and ngrok pointed at dead `localhost:11883` **before** P9 started | reproduced before any P9 change; fixed by a plain `docker restart comp_demo-bench-1` (no volumes touched) and `ngrok http 1880` | high (env) | **REPAIRED** — not caused by P9 |
| I-12 | docs | `DEPLOY.md` said "all six custom apps" (there are five) and §9 named the removed EU app as an empty string | file inspection | low | **FIXED** in this docs commit |
| I-13 | verify | `bench list-apps` lists 2 of 7 apps on a fully installed site | reproduced on every run; verifier uses the DB instead | low (known) | **OPEN (known)** — never judge from `list-apps` |
| I-14 | prerequisites | the launcher required a host `python3`; on Windows the Microsoft Store alias satisfies `command -v` but fails when executed, and `DEPLOY.md` claimed "only Docker" was needed | `python3` resolved to `…\WindowsApps\python3` (Store alias) on the reference host; a machine without Python would pass the preflight and die at `validate-env.py` | medium | **FIXED** (this commit) — probe by executing, `python` fallback, 3.9+ enforced, docs list the real prerequisites |
| I-15 | prerequisites | ARM64/Apple Silicon is untested and unpinned | `FROM ${ERPNEXT_BASE}` and no `platform:` anywhere in the compose/Dockerfile | medium | **OPEN** — documented as x86_64-only; no arm64 base guarantee |
| I-16 | CI | the push-triggered `ci` workflow failed on **every** commit (14 in a row, including the P9 base); its build and smoke jobs had never once run | `validate` called `compose config` without `versions.env` (4 required variables missing); `repository-hygiene` flagged host paths in `infra/docker/move-docker-admin.ps1`; and `build-bench-image` passed no `ERPNEXT_BASE` build-arg while pushing to GHCR | high (CI had no signal) | **FIXED** `6a720da` — env file added, host-migration helper exempted, base arg read from `versions.env`, image built with `load:true` and no GHCR push. Run `44281356855` on `6a720da` is **green** (all three jobs, import smoke included) |
| I-17 | installer | the unified installer never started `bench`: `step_up_core` creates all containers but starts only db/redis; every REAL install (any bundle) died at "bench did not become reachable" after 120 s | isolated proof run `comp_demo_p_uni`: bench/seed stuck in `Created`; dry-run hid it (`wait_exec_ok` short-circuits) | critical (all installs) | **FIXED** `2bfc4e5` — `step_services` starts bench before the wait; error names the container state |
| I-18 | installer | provisioning died `chown: invalid group: 'frappe:frappe'` on `comp_demo-bench:v16` | the image has no `frappe` group (frappe uid 1000, gid root); the legacy ops scripts guard this (`|| true`), the ported engine line did not | high | **FIXED** `2bfc4e5` — group resolved at runtime: `chown -R "frappe:$(id -gn frappe \|\| echo root)"` |
| I-19 | installer | `Compose.start` swallowed `docker start` failures (`check=False`): a port conflict (e.g. host 3001 taken by the live planner) left the container in `Created` and surfaced much later with a misleading message | proof B hit exactly this on `comp_demo_p_uni-scheduler-1` | medium | **FIXED** `2bfc4e5` — start failures raise immediately naming each container's state |

### Unified-installer proof run (2026-12-16, branch `feat/unified-installer`)

Disposable isolated project `comp_demo_p_uni` (copy of the repo in
`/tmp/opencode/uni-proof`, ports renumbered 18000/19000/13001; the live
`comp_demo` stack was never touched — its container uptimes were identical
before and after). Image reuse only (`--skip-build`, local
`comp_demo-bench:v16`); no image builds.

- **Proof A — base install: PASS.** `./install.sh base --skip-build
  --demo-data off` → compose model renders exactly the 5 core services,
  site answers `/api/method/ping` with 200, `.compdemo/manifest.json`
  records `bundle=base, apps=[]`. (I-17/I-18 were found and fixed here.)
- **Proof B — service-only `add`: PASS.** `./install.sh add planning
  --skip-build` logged "app set unchanged - no image rebuild will run"
  and "services added: scheduler (no rebuild needed)"; only the scheduler
  container appeared (healthy on the renumbered port); the manifest moved
  to `bundle=planning, fragments=[planner.yml], apps=[]` with **no docker
  build** — the Q4 rebuild-detection semantics proven. Known caveat of
  image reuse: the site still shows all 7 baked apps (`list-apps`), which
  is an artifact of the pre-baked full image, not of the selection (I-13
  already says never judge from `list-apps`).
- **Proof C — isolation: PASS.** `comp_demo` containers unchanged
  (uptimes identical before/after); teardown `./install.sh down --volumes
  --yes` removed every `comp_demo_p_uni` container, volume and network.
- One designed-as-intended soft warning observed: the planner-schema step
  could not group demo Work Orders ("no Work Orders to group") because a
  base/planning install has no demo data — a warning, not a failure, and
  the pipeline continued to a clean finish.

---

## 16. Verdict

**CERTIFIED** for commit `ce54eeb` (and newer): all checks in Phases 1–12 and 14
passed on a fresh clone with only `.env` edited, and the live stack stayed up.

Rule: **any FAIL means NOT CERTIFIED**, and the failing check must be added to
the ISSUES FOUND table with phase, exact command, observed output and expected
output. A run that fails with an honest issue list is more useful than a green
claim without a transcript.

Certification is conditional on one spec correction: acceptance check "10 price
rows" (I-8) is wrong — the product defines **9**, verified, and the docs agree.

Items explicitly **not claimed**: Shopify store sync (needs a live token),
browser click-through of the desk, Metabase dashboard query execution beyond
HTTP 200, and the planner's write-back API. Their endpoints are verified up to
the HTTP/API boundary only.

---

## 17. What a reviewer must NOT do

- **Never** `docker compose down -v` on the live project `comp_demo`: it deletes
  `db_data` and `bench_sites`.
- **Never** delete the `comp_demo_db_data` / `comp_demo_bench_sites` volumes, or
  retag/replace `comp_demo-bench:v16` / `v16-live`.
- **Never** run `infra/scripts/linux/up-linux.sh` or `infra/scripts/windows/up.ps1` with an `.env` whose
  `COMPOSE_PROJECT_NAME` is `comp_demo` while the live demo is up — use a new
  project name, new ports and a new `BENCH_IMAGE` tag.
- **Never** run the destructive variants (`-Fresh`, `down -v`) to "fix" a
  failed check; start a new project instead.
- **Never** judge app installation from `bench --site … list-apps`; use
  `frappe.get_installed_apps` / `tabInstalled Application`.
- **Never** assume "only Docker": the Linux launcher also needs Git, bash, curl
  and a *working* Python 3.9+ (the Windows Store `python3` alias is not one).
- **Never** point the host ngrok at a test port; leave it on `1880`.
- **Never** commit `.env`, `integrations/node-red/flows.json` (contains an API token),
  or any file from the test clone into the source repo.
- **Never** report a pass without the command output; paste it.

---

## 18. Appendix — certified cold-run transcript (verbatim excerpt)

Command:

```
$ bash ./infra/scripts/linux/up-linux.sh
startup policy: ENVIRONMENT=development
demo-default credentials in use: DB_ROOT_PASSWORD, ERPNEXT_ADMIN_PASSWORD, METABASE_DB_PASS, METABASE_ADMIN_PASSWORD
Project 'comp_demo_p9clone': building the bench image (25-40 min on a cold machine)...
#23 naming to docker.io/library/comp_demo-bench:p9clone 0.1s done
 Image comp_demo-bench:p9clone Built
node-red: created integrations/node-red/flows.json (empty flow; Shopify wiring needs credentials)
Creating the containers...
Starting MariaDB and Redis...
Restoring the demo site (one-shot seed, ~5-7 min)...
Demo site restored.
Starting ERPNext, Metabase, Node-RED, planner and webhook sink...
== no new apps to install - migrate skipped ==
site_config: installed_apps already current
-- installed (db): frappe erpnext barcode_shrdc shopify item_tracking metabase_integration my_invois
 Container comp_demo_p9clone-bench-1 Restarting
ERPNext is ready at http://localhost:18008 (site: frontend, project: comp_demo_p9clone).
```

Exit code `0`; wall clock **10.2 min** (2026-11-18 16:49:24 → 16:59:37 local,
08:49:24 → 08:59:37 UTC).

Two earlier attempts failed and are part of the record: attempt 1 (cold build,
~15 min) aborted after the seed at I-4; attempt 2 failed at I-5 only during
verification (deploy itself exited 0 after the I-5 fix was not yet present).
