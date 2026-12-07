# Deployment — free tier only (AGENTS.md §11)

This is the long version of the `## Deployment` section in
[`README.md`](../README.md). It takes a clean machine to a running stack:

- a **static frontend** on Cloudflare Pages (or Vercel / Netlify), and
- **one Docker image** (FastAPI + SUMO) on either
  - **Option A (preferred):** an **Oracle Cloud Always Free** Ampere A1 VM, or
  - **Option B:** any always-on PC/laptop exposed through a free
    **Cloudflare Tunnel**.

Nothing here needs a paid API, database or host. There is **no external
database**: projects, runs and the SQLite index live on a Docker volume
(`/data`, set by `ANDAR_DATA_DIR` in the image).

### What is verified, and what is not

| Piece | Status |
|---|---|
| `npm run build` with a placeholder `VITE_API_URL` (BOM-free `.env`), `dist/demo/*` present, placeholder embedded in the bundle | **Verified locally** (2026-12-07, Task 5.4) |
| `Dockerfile` builds and runs; `/health` 200; `check_env.py` in the container | Verified locally (Task 5.1) |
| Offline demo mode with the backend stopped | Verified locally (Task 5.3) |
| Oracle VM, Cloudflare Pages account, `cloudflared`, DNS, firewall | **Documented, not executed.** These run at real deploy time with the human's own accounts. The checklist in §6 is marked *pending real deploy* until then. |

The image facts this guide relies on (`Dockerfile`, `docs/assumptions.md` N6):

| Fact | Value |
|---|---|
| Base | `ubuntu:26.04`, apt `sumo` **1.25.0**, `SUMO_HOME=/usr/share/sumo` |
| Architectures | plain apt packages → builds on **amd64 and arm64** |
| API inside the container | `uvicorn app.main:app --app-dir backend --host 0.0.0.0 --port 8000` |
| Data | `ANDAR_DATA_DIR=/data`, declared `VOLUME /data` |
| Config | env vars only — `API_CORS_ORIGIN` is the one deploy knob |

---

## 1. Frontend — static build (Cloudflare Pages)

The frontend is a plain Vite SPA. `VITE_API_URL` is **embedded at build
time**: changing the backend URL means rebuilding. If it is missing, the app
shows an explicit "VITE_API_URL is not set" error and the offline demo
fallback — never a blank screen.

### 1.1 Point the build at the backend

Copy the example and edit it. **Write `.env` BOM-free** — this bit us before
(`docs/evidence/phase4-walkthrough.md`): Windows PowerShell's `Set-Content`,
`Out-File` and `>` write UTF-16 or UTF-8 **with** a BOM, and Vite's dotenv
parser then sees the key `\uFEFFVITE_API_URL`, so
`import.meta.env.VITE_API_URL` is `undefined` and every page reports it as not
set. `frontend/.env.example` is ASCII and committable; `.env` is gitignored.

```powershell
# from the repo root — writes UTF-8 WITHOUT a BOM
[IO.File]::WriteAllText(
  (Join-Path (Get-Location) "frontend\.env"),
  "VITE_API_URL=https://andar-api.example.com`n",
  (New-Object System.Text.UTF8Encoding($false))
)
```

On Linux/macOS the equivalent is `printf 'VITE_API_URL=%s\n' "$ANDAR_API_URL" > frontend/.env`
(`printf`, not `echo >`, which can also leave a BOM on some shells).

If you build inside the Cloudflare Pages dashboard instead, set
`VITE_API_URL` as a **build-time environment variable** in the Pages project
settings — no `.env` file and no BOM risk — with build command
`npm ci && npm run build`, root directory `frontend`, output directory `dist`.

### 1.2 Build and check it

```powershell
cd frontend
npm ci
npm run build
```

`npm run build` is `tsc -b && vite build`. The expected tail is
`✓ built in …ms` with `dist/index.html` and `dist/assets/*`. The Vite
"chunks larger than 500 kB" note is a size warning, not an error.

The committed demo set ships **inside the build**: `frontend/public/demo/*`
is copied to `dist/demo/*` by Vite, so the offline fallback works on the
static host even when the backend is unreachable or asleep. Check it:

```powershell
Test-Path dist\demo\index.json      # must be True
Select-String -Path dist\assets\*.js -Pattern "andar-api.example.com"
```

### 1.3 SPA fallback (one line, deploy-time only)

The app uses `BrowserRouter`, so a reload on `/projects/<id>` needs the host to
serve `index.html`. For Cloudflare Pages direct upload, put the rewrite rule in
the uploaded directory (do not add it to the repo):

```powershell
Set-Content -Path dist\_redirects -Value "/* /index.html 200" -NoNewline -Encoding ascii
```

(Netlify: same `_redirects` file. Vercel: it detects Vite SPAs and rewrites
automatically; no file needed.)

### 1.4 Upload `dist/`

Cloudflare Pages, direct upload (free):

```bash
npx wrangler pages deploy dist --project-name andar-simulator
```

or drag the `dist/` folder into **Cloudflare Dashboard → Workers & Pages →
Create → Pages → Upload assets**. Vercel (`npx vercel --prod dist`) and Netlify
(`npx netlify deploy --prod --dir dist`) work the same way.

### 1.5 Tell the backend which origin to allow

The API allows exactly one browser origin, from `API_CORS_ORIGIN`
(default `"*"`, `backend/app/main.py`). Set it to the deployed site's origin —
scheme + host, **no trailing slash** — in the backend's environment (step
2.4/3.4):

```text
API_CORS_ORIGIN=https://andar-simulator.pages.dev
```

Restart the container after changing it (the value is read at startup), then
check:

```bash
curl -s -i -H "Origin: https://andar-simulator.pages.dev" https://<backend>/health | grep -i access-control
```

---

## 2. Backend, Option A (preferred) — Oracle Cloud Always Free VM

Oracle's Always Free tier includes **Ampere A1 (ARM)**: up to **4 OCPU and
24 GB RAM** total, free indefinitely. That is enough for SUMO and for the
capped optimizer (≤ 4 workers; see `docs/evidence/phase5-caps.md`).

### 2.1 Create the VM

1. Oracle Cloud → **Compute → Instances → Create instance**.
2. **Image:** Ubuntu **24.04 LTS**, or **26.04 LTS** if your region lists it.
   *The VM distro is independent of the container base image*: the Dockerfile
   starts from `ubuntu:26.04`, so Docker pulls that base inside the VM
   regardless of what the VM itself runs. Ubuntu 24.04 is therefore fine.
3. **Shape:** *Ampere → VM.Standard.A1.Flex*, **4 OCPU / 24 GB memory**
   (the Always Free allowance; a smaller 2 OCPU / 12 GB instance is also
   free and still works). Ampere capacity is sometimes unavailable — retry
   later or pick another availability domain.
4. Add your SSH public key, create, then connect:

```bash
ssh ubuntu@<vm-public-ip>
```

### 2.2 Install Docker

```bash
sudo apt-get update
sudo apt-get install -y ca-certificates curl
curl -fsSL https://get.docker.com | sudo sh
sudo systemctl enable --now docker
sudo usermod -aG docker "$USER"     # log out/in (or `newgrp docker`) to take effect
docker run --rm hello-world
```

### 2.3 Get the image onto the VM

The image is **multi-arch** (plain apt packages), so all three routes work.
Pick one:

**a. Build on the VM (simplest, native ARM — recommended):**

```bash
sudo apt-get install -y git
git clone https://github.com/<your-org>/andar-simulator.git
cd andar-simulator
docker build -t andar-backend .
```

**b. `docker save` / `docker load`:** only between the **same architecture**.
A tar built on an amd64 laptop will *not* run on the ARM VM (`exec format
error`). Build it on the VM with (a), on an arm64 machine, or cross-build
first:

```bash
# on the machine that built the image (arm64, or after buildx --platform linux/arm64)
docker save andar-backend | gzip > andar-backend.tar.gz
scp andar-backend.tar.gz ubuntu@<vm-public-ip>:~
# on the VM
gunzip -c andar-backend.tar.gz | docker load
```

With `docker buildx` from an amd64 machine:
`docker buildx build --platform linux/arm64 -t andar-backend --load .`
(`--load` works for a single platform).

**c. A free registry (ghcr.io, public image):**

```bash
docker tag andar-backend ghcr.io/<your-org>/andar-backend:latest
docker push ghcr.io/<your-org>/andar-backend:latest      # docker login ghcr.io first
# on the VM
docker pull ghcr.io/<your-org>/andar-backend:latest
docker tag ghcr.io/<your-org>/andar-backend:latest andar-backend
```

**ARM-safety note (assumptions N6):** the image installs SUMO from Ubuntu's
apt archive, which publishes arm64 as well as amd64. The SUMO openSUSE Build
Service repository was rejected for exactly this reason — it is **amd64
only** and would break the A1 VM. Do not "improve" the Dockerfile by switching
to that repository without checking `uname -m` on the VM.

### 2.4 Run it

```bash
export API_CORS_ORIGIN="https://andar-simulator.pages.dev"   # your Pages origin
docker run -d --name andar-backend --restart unless-stopped \
  -v andar-data:/data \
  -p 8000:8000 \
  -e API_CORS_ORIGIN="$API_CORS_ORIGIN" \
  andar-backend
```

- `andar-data` is a **named volume** for `/data`: projects, run outputs,
  `cache.db`. It survives container replacement; `docker rm` does not delete it.
- `--restart unless-stopped` brings the API back after VM reboots.
- No secrets are baked into the image; `API_CORS_ORIGIN` is passed at run time.

Check the logs and the container state:

```bash
docker ps
docker logs --tail 50 andar-backend
```

### 2.5 Open port 8000

Two firewalls must both allow it — Oracle's cloud firewall **and** the VM's own:

1. **Security list / NSG** (Oracle console): VCN → Security Lists → default
   list → **Add Ingress Rule**: source `0.0.0.0/0` (or your frontend's egress
   range, impractical on serverless), IP protocol **TCP**, destination port
   **8000**.
2. **VM firewall.** Oracle's Ubuntu images ship `iptables` rules that keep
   only SSH open, so `ufw` alone may not be enough:

```bash
sudo ufw allow 8000/tcp
sudo ufw status verbose
# Oracle Ubuntu images: also persist an iptables rule
sudo iptables -I INPUT -p tcp --dport 8000 -j ACCEPT
sudo netfilter-persistent save    # package iptables-persistent if asked
```

### 2.6 Verify

```bash
curl -s http://localhost:8000/health
# {"status":"ok","sumo_version":"1.25.0","cpu_workers":3}
curl -s http://<vm-public-ip>:8000/health
```

`cpu_workers` should be `3` on a 4-OCPU VM (`min(cpu−1, MAX_WORKERS=4)`), which
confirms SUMO started and the caps apply. Then reload the frontend: the
offline banner disappears, and creating a project goes to the live API.

### 2.7 Update, back up, move

```bash
# update: pull/rebuild, replace the container; the volume keeps the data
docker rm -f andar-backend
docker build -t andar-backend .                # or docker pull ...
docker run -d --name andar-backend --restart unless-stopped \
  -v andar-data:/data -p 8000:8000 -e API_CORS_ORIGIN="$API_CORS_ORIGIN" andar-backend

# back up the volume
docker run --rm -v andar-data:/data -v "$PWD":/backup alpine \
  tar czf /backup/andar-data.tgz -C /data .

# restore on a new VM
docker run --rm -v andar-data:/data -v "$PWD":/backup alpine \
  tar xzf /backup/andar-data.tgz -C /data
```

---

## 3. Backend, Option B — always-on PC + Cloudflare Tunnel

Use this when no VM is available: the API runs on a machine you control and
Cloudflare's free tunnel gives it an HTTPS URL. **No public IP, port
forwarding or router configuration is needed**, and the PC must stay awake.

### 3.1 Run the container locally

Bind the port to loopback only — the tunnel reaches it, the internet does not:

```bash
docker run -d --name andar-backend --restart unless-stopped \
  -v andar-data:/data \
  -p 127.0.0.1:8000:8000 \
  -e API_CORS_ORIGIN="https://andar-simulator.pages.dev" \
  andar-backend
curl -s http://127.0.0.1:8000/health
```

(Windows: identical command in PowerShell with the image built by
`docker build -t andar-backend .` in the repo root; the image targets Linux
containers.)

### 3.2 Install `cloudflared`

```bash
# Ubuntu/Debian
curl -L https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-amd64.deb -o cloudflared.deb
sudo dpkg -i cloudflared.deb
cloudflared --version
```

(There is an arm64 `.deb` with `-arm64` in the name, plus `brew install
cloudflared` on macOS and a `.exe` for Windows — see
<https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/downloads/>.)

### 3.3 Create the tunnel

Dashboard route (no login flow on the host):

1. Cloudflare Zero Trust → **Networks → Tunnels → Create a tunnel → Cloudflared**.
2. Name it `andar-backend`; copy the **tunnel token** when shown.
3. **Public hostname:** subdomain + your domain → service `http://localhost:8000`.

On the host, install it as a service with the token from an **environment
variable** (never paste it into a file that gets committed, never into this
repo):

```bash
read -rsp "Tunnel token: " TUNNEL_TOKEN; echo
sudo cloudflared service install "$TUNNEL_TOKEN"
sudo systemctl status cloudflared --no-pager
```

The API is then at `https://<subdomain>.<your-domain>`; `API_CORS_ORIGIN` stays
the *frontend's* origin, not the tunnel's.

CLI route instead of the dashboard:

```bash
cloudflared tunnel login
cloudflared tunnel create andar-backend
cloudflared tunnel route dns andar-backend andar-api.example.com
cloudflared tunnel run --url http://localhost:8000 andar-backend
```

For a throwaway demo with no account, `cloudflared tunnel --url
http://localhost:8000` prints a random `trycloudflare.com` URL — it changes
every run, so do not put it in the frontend build.

### 3.4 Verify

```bash
curl -s https://<subdomain>.<your-domain>/health
```

Then load the Pages site; the demo banner should disappear and a new project
should be creatable. If the browser console shows a CORS error, the
`API_CORS_ORIGIN` value does not exactly match the site's origin (check
scheme, host, and that there is no trailing slash).

---

## 4. Do not use tiny auto-sleeping container tiers

**Some free "web service" tiers are about 0.1 vCPU / 512 MB and sleep after
inactivity. Do not deploy this backend there** (AGENTS.md §11, §14). SUMO
optimization needs real CPU and memory, the startup import alone is slow, and
a cold sleeping instance turns every first request into a timeout. The
options above are the supported ones: an Always Free ARM VM, or an always-on
machine behind a tunnel. If a host's free tier does not clearly say it has
≥ 1 vCPU, always-on, and ≥ 1 GB RAM, it is the wrong host.

---

## 5. Secrets and URLs: environment variables only

| Variable | Where | Value |
|---|---|---|
| `VITE_API_URL` | frontend **build** (`.env` or Pages project env) | backend base URL, e.g. `https://andar-api.example.com` or `http://127.0.0.1:8000` |
| `API_CORS_ORIGIN` | backend **run** (`docker run -e`) | the deployed frontend origin, exactly |
| `TUNNEL_TOKEN` | tunnel host, read via shell var | from the Cloudflare dashboard; never committed |

Nothing else is needed: no database password, no API key, no account
credentials in the image or the repo. `.env` is gitignored; only
`frontend/.env.example` is committed. The image contains no secrets.

---

## 6. Clean-machine checklist (pending real deploy)

Run this from a **fresh clone** on a clean machine, top to bottom. Every row
is *pending real deploy* today; tick it when executed at deploy time.

| # | Step | Command | Expected |
|---|---|---|---|
| 1 | Fresh clone | `git clone https://github.com/<your-org>/andar-simulator.git && cd andar-simulator` | clean checkout |
| 2 | Prereqs | SUMO installed + `SUMO_HOME` exported; Python 3.11+ | `sumo --version` works |
| 3 | Python env | `python -m venv .venv` then `.venv/bin/python -m pip install -r backend/requirements.txt` | installs without error (Windows: `.venv\Scripts\python.exe`) |
| 4 | Environment check | `.venv/bin/python scripts/check_env.py` | exit 0, prints Python + SUMO versions and resolved binaries |
| 5 | Backend tests | `.venv/bin/python -m pytest backend/tests -q` | all pass (202 as of `docs/evidence/phase5-caps.md`) |
| 6 | Frontend install | `cd frontend && npm ci` | lockfile installs |
| 7 | Frontend build | BOM-free `frontend/.env` (§1.1), then `npm run build` | `✓ built in …ms`; `dist/demo/index.json` exists |
| 8 | Frontend tests | `npm test` | Vitest suite passes |
| 9 | Docker build | `cd .. && docker build -t andar-backend .` | image built (ARM host: builds natively) |
| 10 | Docker run + health | `docker run -d --name andar-backend -v andar-data:/data -p 8000:8000 -e API_CORS_ORIGIN="*" andar-backend && sleep 5 && curl -s http://127.0.0.1:8000/health` | `{"status":"ok","sumo_version":"…","cpu_workers":…}` |
| 11 | Container env | `docker exec andar-backend python scripts/check_env.py` | exit 0 inside the image |
| 12 | Demo mode offline | stop the backend (`docker stop andar-backend`), serve `frontend/dist` (`npm run preview` from `frontend`) | demo banner + 3 demo projects, read-only |
| 13 | Overpass live check | from the app's `/new` page, import a small bbox via Overpass | succeeds, or shows the explicit Overpass error message |

Notes:

- **Overpass** was unreachable from the Phase-4 dev network
  (`docs/OPEN_QUESTIONS.md`, smaller notes: HTTP 000 to overpass-api.de,
  2026-12-07), so this row specifically needs a live network at deploy time.
  The file-upload path is the verified fallback and does not depend on it.
- The Docker image is ~1.5 GB; a fresh `docker build` on the VM takes a few
  minutes. `data/` stays off the image (`.dockerignore`).
- Windows PowerShell equivalents for rows 3–5: `.venv\Scripts\python.exe -m
  pip install -r backend\requirements.txt`, `.venv\Scripts\python.exe
  scripts\check_env.py`, `.venv\Scripts\python.exe -m pytest backend\tests -q`.

---

## 7. Troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| Every page says `VITE_API_URL is not set` | `.env` written with a BOM, or the build ran before the file existed | rewrite BOM-free (§1.1) and rebuild; restart `npm run dev` |
| Browser console: CORS error | `API_CORS_ORIGIN` ≠ the page's origin | set the exact origin, restart the container |
| `curl` from the laptop times out | Oracle ingress rule or VM firewall | add TCP 8000 in the security list **and** `ufw`/`iptables` (§2.5) |
| `exec format error` from `docker run` on the A1 VM | amd64 image on ARM | rebuild on the VM or `--platform linux/arm64` (§2.3) |
| `/health` works on the VM but not through the hostname | tunnel not connected / public hostname misconfigured | `sudo cloudflared tunnel info <name>`, check the dashboard route |
| Optimize takes very long on first run | cold cache, fixture-scale work | expected (47 s cold vs 1.9 s warm on the fixture); check `cpu_workers` in `/health` |
