# Phase 5 — Deployment and hardening (free tier only)

> Prerequisite: **Phases 1–4 green.** Execution rules: see the top of
> `docs/tasks/phase-1.md`. Hard rule (AGENTS §11): everything below must be
> **free**. If any step needs a paid tier or a sleeping 0.1-vCPU container,
  STOP and ask the human.

---

### Task 5.1 — Docker image (FastAPI + SUMO, one image)

- **Files:** `Dockerfile`, `.dockerignore`.
- **Steps:**
  - `.dockerignore`: `.venv`, `data/`, `frontend/`, `docs/`, `.git`.
  - `Dockerfile`: `FROM python:3.11-slim`; `apt-get install -y sumo` (Debian
    ships SUMO; works on amd64 and arm64 — the Oracle Always Free VM is ARM);
    set `ENV SUMO_HOME=/usr/share/sumo`; `pip install -r
    backend/requirements.txt`; copy `backend/app` and `scripts`; `ENV
    ANDAR_DATA_DIR=/data`; `VOLUME /data`; `EXPOSE 8000`; `CMD uvicorn
    app.main:app --host 0.0.0.0 --port 8000` (app-dir backend).
  - No secrets in the image; config from env vars only.
- **Verify:**
  ```
  docker build -t andar-backend .
  docker run --rm -v andar-data:/data -p 8000:8000 andar-backend
  curl http://127.0.0.1:8000/health
  ```
  then inside the container run the Phase-1 fixture CLI
  (`docker exec … python scripts/check_env.py`) and one `run_headless.py` pass.
- **Expected:** `/health` 200; container SUMO version recorded in
  `docs/assumptions.md` (note any drift vs the dev machine's version);
  `check_env.py` exit 0 inside the container.
- **Do NOT touch:** backend code (if the image fails, fix env/config wiring,
  not logic).

### Task 5.2 — Compute caps audit (free-tier safety)

- **Files:** `backend/app/config.py` (verify only), `docs/evidence/phase5-caps.md`.
- **Steps:** confirm and document evidence for: `EVAL_S` ≤ 1800 (+ warm-up),
  `MAX_CANDIDATES` ≤ 40, seeds ≤ 3 default / 5 max, workers =
  `min(cpu−1, MAX_WORKERS)` and never above CPU count (AGENTS §11), run cache
  active in `optimize_period` and `simulate`. Write one paragraph per cap in
  the evidence file with the config lines quoted.
- **Verify:** run `scripts/optimize_headless.py` twice on the fixture; the
  second run's `cache_hits` covers most candidates and wall time drops —
  paste both wall times into the evidence file.
- **Expected:** documented caps + a demonstrable cache speedup.
- **Do NOT touch:** cap values themselves without asking (they are the
  agreed defaults).

### Task 5.3 — Pre-computed demo set

- **Files:** `scripts/make_demo.py`, outputs to `data/demo/` AND
  `frontend/public/demo/` (both committed — small JSON only), plus a copy of
  the generated fixture network under `data/demo/` sources.
- **Steps:**
  - Generate 2–3 demo projects: (a) the signalized fixture, (b) an
    unsignalized variant (junction priority) with an enforcer plan, (c)
    optionally a real intersection with real counts **if the human provided
    them** — otherwise a third synthetic one, clearly labeled. Demo counts
    are synthetic: stamp every demo payload with `"source": "sample data
    (synthetic) — for demonstration only"` (AGENTS §2.4: never fake realism).
  - Output per project: `project.json, network.json, demand.json,
    results.json, plans.json` + `index.json` — shapes byte-compatible with
    the `docs/api.md` schemas (the frontend demo loader already expects
    these).
- **Verify:** `python scripts/make_demo.py` then, with the backend STOPPED,
  `npm run build` in frontend and serve `dist/` (`npm run preview`) → the
  app shows the banner and all three demo projects render read-only.
  Screenshot `docs/evidence/phase5-demo.png`.
- **Expected:** demo mode fully browsable with zero backend.
- **Do NOT touch:** frontend demo loader contract.

### Task 5.4 — Deploy docs (Cloudflare Pages + Oracle VM / Tunnel)

- **Files:** `README.md` (rewrite the Deployment section), optionally
  `docs/deploy.md` with the long version.
- **Steps — write the exact commands for:**
  1. Frontend: `cd frontend && npm run build` → upload `dist/` to Cloudflare
     Pages (or Vercel/Netlify); set `VITE_API_URL` at build time; note that
     `/demo/*` must ship with the build (it does — `public/`).
  2. Backend, option A (preferred): Oracle Cloud Always Free VM (Ampere A1,
     4 OCPU): Ubuntu image, `docker` install, `docker run -d --restart unless-
     stopped -v /home/ubuntu/andar-data:/data -p 8000:8000 andar-backend`,
     firewall + security-list for 8000, CORS env var set.
  3. Backend, option B: any always-on PC/laptop + free `cloudflared` tunnel
     pointing to localhost:8000.
  4. Explicitly warn: do NOT deploy to tiny auto-sleeping container tiers
     (AGENTS §11).
- **Verify:** run the frontend build locally with a placeholder
  `VITE_API_URL` and confirm it builds; document (not execute) the VM steps —
  execution happens when the human has the account/VM; a clean-machine
  checklist (fresh clone → backend tests → docker → demo mode) goes in
  `README.md`.
- **Expected:** a person who has never touched this repo can follow
  `README.md` from a clean machine to a running stack.
- **Do NOT touch:** code paths.

### Task 5.5 — Real-intersection validation + final hardening pass

- **Steps:**
  - With the human's chosen 2–3 real intersections and their counts (OPEN_QUESTIONS
    #3 — if data is still missing, do this step on the fixtures only and mark
    the checklist item clearly as pending): run the full pipeline per
    intersection, record before/after + GEH status in
    `docs/evidence/phase5-real.md`, and flag every GEH `does_not_match` case
    as untrustworthy in the results (never present it as validated).
  - Audit: `.gitignore` keeps big generated files out of git except
    `data/demo/` (verify `git status` shows no nets/run outputs);
    `docs/assumptions.md` gets a final review pass — every GUESS still
    labeled, sources added where found; `README.md` covers every runnable
    piece; `docs/api.md` matches the implementation one last time.
  - Full suites: backend pytest, frontend vitest + build, docker run, demo
    mode with backend stopped — all green in one sitting; paste the outputs
    into `docs/evidence/phase5-final.txt`.
- **Expected:** every AGENTS §13 definition-of-done bullet true for the
  delivered code.
- **Do NOT touch:** anything outside the listed files/evidence.

---

## Phase 5 is done when

- One Docker image builds and runs the whole backend+SUMO pipeline (ARM-safe).
- Compute caps proven; cache proven; demo mode proven with the backend dead.
- README deploy steps exist for both backend hosting options and are
  clean-machine-verifiable; no paid service anywhere in the chain.
- 2–3 intersections validated with real counts (or explicitly marked pending
  data), GEH status surfaced, no overselling anywhere in the UI or docs.
- `docs/assumptions.md`, `docs/api.md`, `README.md` final and consistent.
