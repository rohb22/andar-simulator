# ANDAR Simulator

A web-based traffic simulator and per-time-of-day scheme recommender for city
intersections in the Philippines, built on [SUMO](https://www.eclipse.org/sumo/).
You select an intersection on a map, import its OpenStreetMap data, upload
traffic counts per approach and turn, run the simulation, and get a recommended
traffic scheme for each period of the day (AM peak, midday, PM peak, night) —
including human-executable plans for unsignalized intersections that traffic
enforcers can follow. Every result it produces is a **simulated estimate**: it
is what the model predicts for the counts you uploaded, not a measurement of
the real intersection.

Step 1 is a curation canvas: click the junction dot(s) that make up the
intersection (several dots for a long or merged node), name each street arm, and
exclude service roads, driveways or store entrances. Those names and roles drive
the derived phases, the demand approach keys and every plan — see
[`docs/api.md`](docs/api.md) and N9 in
[`docs/assumptions.md`](docs/assumptions.md).

Working on the code? Read [`AGENTS.md`](AGENTS.md) first — it fixes the scope,
build order and definition of done. Phases 1–4 are complete: headless SUMO
core, demand validation + optimization + plan generation, the full FastAPI
contract, and the React frontend (create → edit → upload → optimize → plans,
with offline demo fallback). Phase 5 is packaging and deployment: the Docker
image, the compute-cap audit and the pre-computed demo set are done; the
deploy steps are in the [Deployment](#deployment) section below, and the
real-intersection validation pass is still pending real data.

## Prerequisites

- **SUMO** installed, with the `SUMO_HOME` environment variable pointing at the
  installation root. The code resolves `sumo` and `netconvert` through
  `SUMO_HOME`; it never calls them by bare name.
- **Python 3.11+**.

`scripts/check_env.py` verifies both before you run anything else.

## Setup

```powershell
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r backend\requirements.txt
.venv\Scripts\python.exe scripts\check_env.py
```

`check_env.py` prints the Python version, the resolved `sumo` / `netconvert`
paths and the SUMO version, and exits nonzero if anything is missing. The
pinned dependency set targets SUMO 1.26.0; older releases down to 1.19 may work
but are untested.

## Quick demo

The committed fixture is a generated 4-way intersection with sample counts, so
the whole Phase-1 pipeline runs without network access:

```powershell
.venv\Scripts\python.exe scripts\run_headless.py --osm backend\tests\fixtures\crossing.osm.xml --csv backend\tests\fixtures\demand_sample.csv --seconds 600 --out data\tmp\run1
```

The command builds the network, checks that every vehicle class may use it,
writes the demand flows, runs SUMO for 600 simulated seconds and prints a JSON
summary (completed trips, throughput, average delay and queue per approach,
teleports, collisions). Progress lines and warnings go to stderr; stdout is
just that JSON document.

Outputs land in `--out` (default `data\tmp\run1`):

| File | Content |
|---|---|
| `net/net.net.xml` | SUMO network built from the OSM file |
| `plain/base.{nod,edg,con,tll,typ}.xml` | editable plain-XML base (network editor, Phase 4) |
| `vtypes.add.xml` | the 8 vehicle types, with any permission remaps applied |
| `flows.rou.xml` | one flow per counted approach/turn/class |
| `tripinfo.xml`, `queue.xml`, `vehroute.xml`, `stats.xml` | raw SUMO outputs |
| `metrics.json` | the metrics dict, full precision |
| `run_report.txt` | readable run report: inputs, junction, permissions, metrics, sanity checks |

### Optimize per period (Phase 2)

```powershell
.venv\Scripts\python.exe scripts\optimize_headless.py --osm backend\tests\fixtures\crossing.osm.xml --csv backend\tests\fixtures\counts_full.csv --out data\tmp\opt1
```

For each time-of-day period with data: evaluates the **comparison baseline**
(default `unregulated` — no signal or officer; the report prints a
`Compared with:` line) then splits the cycle across the project's **phase plan**
(one phase per approach, from `net/phases.json` or the per-approach default;
addendum P.1/P.4) with Webster's K-phase split, searches bounded cycle/split
candidates scored by real SUMO runs across fixed seeds, and prints before/after
metrics with variance plus GEH validation. The printed plan line names every
phase (`phases: Northbound 11s / Eastbound 8s / ... / cycle 51s`), and each
phase's real movements are written into the simulated signal program. Results
are cached, so an identical re-run takes seconds. Two more committed sample
CSVs demonstrate the simple input formats: `demand_simple.csv`
(intersection totals per time bin) and `demand_simple_approach.csv` (totals
per approach) — for simple data every inferred dimension (turn split,
vehicle classes, approach split) is labeled and printed, never silent.
Add `--cycle 180` to honor an operator-set cycle time exactly and only
split it by demand. `--baseline imported` compares with the network exactly as
imported (an existing signal keeps its own program); `--baseline entered
--baseline-greens 40 30 20 10` compares with your current greens, one per phase
in the phase plan's order (1-120 s each; the cycle is greens plus clearance).
The default is `--baseline unregulated` whatever the map says the junction is.
Add `--min-hold 20` to floor every phase green at 20 s
(allowed 7-40; default 10): a low-demand plan then grows its cycle to fit K
holds plus clearance instead of asking an enforcer for a 7 s hold. The printed
`Bounds:` line and each plan's `Why:` sentence say which bound shaped the
result; an out-of-range hold or a hold that cannot fit the phase count inside
the cycle is refused with a plain error, never silently clamped. Periods with
no data are refused, never filled.

Run the tests with:

```powershell
.venv\Scripts\python.exe -m pytest backend\tests -q
```

## Scope and limitations

- **One intersection at a time.** Each intersection is its own project with its
  own network, counts and optimization. Coordinated offsets for adjacent
  intersections are optional and come last.
- **One typical day, per time-of-day period.** Counts have no date column and
  the scheme is per period. Day-of-week and holiday handling are explicitly
  future work, not implemented.
- **Lane-based SUMO model only.** No sublane model and no Philippine-specific
  behavior (motorcycle filtering, lane sharing): every vehicle class occupies a
  full lane position, so motorcycles and tricycles queue like cars.
- **Simulated estimates.** Nothing here claims measured or optimal results;
  see `docs/assumptions.md` for every modelling assumption and its source.

## Documentation

- [`docs/PLAN.md`](docs/PLAN.md) — the project plan and architecture.
- [`docs/deploy.md`](docs/deploy.md) — full deployment guide (frontend, Oracle VM / tunnel, clean-machine checklist).
- [`docs/api.md`](docs/api.md) — API contract (source of truth for endpoints).
- [`docs/assumptions.md`](docs/assumptions.md) — every modelling assumption, with reasoning.
- [`docs/OPEN_QUESTIONS.md`](docs/OPEN_QUESTIONS.md) — decisions still waiting on a human.
- [`docs/tasks/`](docs/tasks/) — phase-by-phase task list and execution rules.

## Local desktop app (no hosting)

The field build runs on one Windows device: the backend serves the built
frontend and the API from the same `127.0.0.1` origin, so there is no cloud
account, CORS or second server.

```powershell
# optional native window; without it the launcher opens the default browser
.venv\Scripts\python.exe -m pip install -r backend\requirements-local.txt

cd frontend
npm run build:local          # builds with VITE_API_URL empty (same origin)
cd ..
.venv\Scripts\python.exe scripts\local_app.py
```

- Data lives in `%LOCALAPPDATA%\ANDAR\data`, not in the repo.
- The default runtime profile is **field** (2 seeds, 15-minute eval, 12
  candidates). Development/test uses `ANDAR_PROFILE=thorough`.
- Each plan card has **Play simulation**: it opens the native SUMO GUI with the
  same flows and best plan used by the analysis, using SUMO's **real world**
  vehicle scheme by default.
- The launcher picks a free loopback port and retries if it is taken; port
  8000 being busy is irrelevant. The default window is **pywebview/WebView2**
  (owned by the app process, so closing it stops the server cleanly); Edge app
  mode is only a fallback when WebView2/pywebview is unavailable.
- Windows child processes (`sumo`, `netconvert`) use `CREATE_NO_WINDOW`, so no
  black cmd windows flash.
- The PyInstaller bundle contains Python, SUMO (including `sumo-gui`) and the
  built frontend. Build the one-click installer with Inno Setup 7:
  `ISCC.exe installer\ANDAR.iss` → `dist\ANDAR-Setup.exe` (per-user, no admin;
  data stays in `%LOCALAPPDATA%\ANDAR\data`).

## Deployment

Everything deploys **free** (AGENTS.md §11): a static frontend plus one Docker
image holding FastAPI + SUMO. There is no external database — projects and run
outputs live on a Docker volume (`/data`). The full guide, including
troubleshooting, is in [`docs/deploy.md`](docs/deploy.md); this section is the
short version.

```text
browser ──► static frontend (Cloudflare Pages / Vercel / Netlify)
                 │  VITE_API_URL baked in at build time
                 ▼
            one Docker image (FastAPI + SUMO 1.25) on
            A) an Oracle Cloud Always Free ARM VM, or
            B) an always-on PC behind a free Cloudflare Tunnel
```

Deployment state: the frontend build, the image and offline demo mode are
**verified locally**; the VM, host and DNS steps are **documented but not yet
executed** — they run at real deploy time with your own accounts. The
[clean-machine checklist](#clean-machine-checklist-pending-real-deploy) at the
end is marked *pending real deploy* until then.

### 1. Frontend (static) — verified locally

`VITE_API_URL` is read at **build time** (it is baked into the bundle), so set
it before building. Write `frontend/.env` **without a BOM**: PowerShell's
`Set-Content`/`Out-File`/`>` add one (UTF-16 or UTF-8-with-BOM), Vite then sees
the key as `\uFEFFVITE_API_URL`, and every page reports the URL as not set.

```powershell
[IO.File]::WriteAllText(
  (Join-Path (Get-Location) "frontend\.env"),
  "VITE_API_URL=https://andar-api.example.com`n",
  (New-Object System.Text.UTF8Encoding($false))
)
cd frontend
npm ci
npm run build          # tsc -b && vite build
```

On Linux/macOS use `printf 'VITE_API_URL=%s\n' "$ANDAR_API_URL" > frontend/.env`
(not `echo >`). The expected tail is `✓ built in …ms`. Then upload `dist/`
to Cloudflare Pages, e.g.:

```bash
printf '/* /index.html 200\n' > dist/_redirects    # SPA deep links (BrowserRouter)
npx wrangler pages deploy dist --project-name andar-simulator
```

(drag-and-drop into the Pages dashboard works too; Vercel auto-detects the SPA
rewrite, Netlify uses the same `_redirects` file). The demo set under
`/demo/*` is part of the build — `frontend/public/demo/` is copied to
`dist/demo/` — so the offline fallback works on the static host with the
backend down. Finally set the backend's CORS origin to the site:

```text
API_CORS_ORIGIN=https://andar-simulator.pages.dev
```

If you build inside Pages instead of uploading `dist/`, set `VITE_API_URL` as a
build-time environment variable there (root `frontend`, output `dist`) and skip
the `.env` entirely.

### 2. Backend, Option A (preferred) — Oracle Cloud Always Free

Create an **Ampere A1** instance, shape **4 OCPU / 24 GB** (the Always Free
allowance; 2 OCPU / 12 GB also works), image **Ubuntu 24.04 LTS** (or 26.04).
The VM distro does not matter for the image: the Dockerfile starts from
`ubuntu:26.04`, so Docker brings its own base inside the VM. Then:

```bash
sudo apt-get update && sudo apt-get install -y ca-certificates curl git
curl -fsSL https://get.docker.com | sudo sh
sudo systemctl enable --now docker
sudo usermod -aG docker "$USER"        # then log out/in

git clone https://github.com/<your-org>/andar-simulator.git
cd andar-simulator && docker build -t andar-backend .

export API_CORS_ORIGIN="https://andar-simulator.pages.dev"
docker run -d --name andar-backend --restart unless-stopped \
  -v andar-data:/data -p 8000:8000 \
  -e API_CORS_ORIGIN="$API_CORS_ORIGIN" \
  andar-backend

curl -s http://localhost:8000/health
# {"status":"ok","sumo_version":"1.25.0","cpu_workers":2,"profile":"field"}
```

Open **TCP 8000** in both firewalls: the VCN **security list** (ingress rule,
source `0.0.0.0/0`) and the VM itself (`sudo ufw allow 8000/tcp`, plus
`sudo iptables -I INPUT -p tcp --dport 8000 -j ACCEPT` on Oracle's Ubuntu
images, which keep only SSH open). To move the image instead of building on the
VM, use a registry or `docker save | gzip` / `scp` / `gunzip | docker load` —
same architecture only.

**ARM note:** the image installs SUMO from Ubuntu's apt archive, which publishes
**arm64**, so it runs on the A1. SUMO's openSUSE Build Service repository is
**amd64-only** and must not be swapped in (assumptions N6). An image built on
an amd64 laptop will not run on the VM (`exec format error`) — build there, or
`docker buildx build --platform linux/arm64`.

### 3. Backend, Option B — always-on PC + Cloudflare Tunnel

No public IP or port forwarding: run the image bound to loopback, then expose
it through a free tunnel. The machine must stay awake.

```bash
docker run -d --name andar-backend --restart unless-stopped \
  -v andar-data:/data -p 127.0.0.1:8000:8000 \
  -e API_CORS_ORIGIN="https://andar-simulator.pages.dev" \
  andar-backend
```

Install `cloudflared`, create a tunnel in the Cloudflare Zero Trust dashboard
with public hostname → `http://localhost:8000`, and install the service with
the token read from an environment variable — never committed:

```bash
read -rsp "Tunnel token: " TUNNEL_TOKEN; echo
sudo cloudflared service install "$TUNNEL_TOKEN"
curl -s https://<subdomain>.<your-domain>/health
```

### 4. Do not use tiny auto-sleeping tiers

Free container tiers around **0.1 vCPU / 512 MB** that sleep when idle cannot
run SUMO optimization: they time out and throttle (AGENTS.md §11, §14). Use an
Always Free VM or an always-on machine behind a tunnel. If a host's free plan
doesn't clearly offer ≥ 1 vCPU, always-on, ≥ 1 GB RAM, it is the wrong host.

### Secrets and URLs — environment only

| Variable | Set where | Value |
|---|---|---|
| `VITE_API_URL` | frontend build (`.env` or Pages build env) | backend base URL |
| `API_CORS_ORIGIN` | backend `docker run -e` | deployed frontend origin, no trailing slash |
| `TUNNEL_TOKEN` | tunnel host shell | Cloudflare tunnel token |

`.env` is gitignored; only `frontend/.env.example` is committed. The image
contains no secrets. Changing either URL means rebuild (frontend) or restart
(backend).

### Clean-machine checklist (pending real deploy)

Run from a fresh clone on a clean machine; each row is *pending real deploy*
today.

| # | Step | Command | Expected |
|---|---|---|---|
| 1 | Prereqs | SUMO installed with `SUMO_HOME`; Python 3.11+ | `sumo --version` |
| 2 | Env | `python -m venv .venv && .venv/bin/python -m pip install -r backend/requirements.txt` | installs clean |
| 3 | Check | `.venv/bin/python scripts/check_env.py` | exit 0, versions printed |
| 4 | Backend tests | `.venv/bin/python -m pytest backend/tests -q` | all pass |
| 5 | Frontend | `cd frontend && npm ci && npm test && npm run build` | tests pass, `✓ built` |
| 6 | Docker | `docker build -t andar-backend . && docker run -d -v andar-data:/data -p 8000:8000 andar-backend && sleep 5 && curl -s http://127.0.0.1:8000/health` | `/health` 200 |
| 7 | Container env | `docker exec andar-backend python scripts/check_env.py` | exit 0 |
| 8 | Demo offline | stop the backend, serve `frontend/dist` | demo banner, 3 projects |
| 9 | Overpass live | `/new` → bbox import | succeeds, or the explicit error |

Step 9 specifically needs a live network: Overpass was unreachable from the
Phase-4 dev network (OPEN_QUESTIONS, smaller notes), and file upload is the
verified fallback. Windows equivalents for rows 2–4: `.venv\Scripts\python.exe
…`.
