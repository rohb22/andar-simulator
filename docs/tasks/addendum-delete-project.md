# Addendum — Delete a project

> Requested after the five phases shipped. Same execution rules as
> `docs/tasks/phase-1.md` (top block). Contract first: `docs/api.md` already
> gained `DELETE /projects/{id}` (204 / 404 / 409 JOB_RUNNING) — implement
> exactly that, no other API change.

---

### Task A.1 — Backend: DELETE /projects/{id}

- **Goal:** delete a project (DB row + jobs rows + its whole folder), guard
  against deleting mid-job, keep the shared run cache.
- **Files:** `backend/app/api/projects.py` (new route),
  `backend/app/db.py` (helpers `delete_project(id)`, `delete_jobs_for_project(project_id)`),
  `backend/tests/test_api_projects.py` (new tests).
- **Steps:**
  1. `db.py`: `delete_jobs_for_project(project_id, db_path=None)` — delete all
     jobs rows for the project; `delete_project(id, db_path=None) -> bool`
     (True when a row was deleted). Same connection pattern as the existing
     helpers.
  2. `projects.py`: `@router.delete("/projects/{project_id}", status_code=204)`:
     - unknown project → plain `raise HTTPException(404, ...)` (envelope
       NOT_FOUND);
     - any job for the project with status `queued` or `running` →
       `409` envelope code `JOB_RUNNING`, message naming the job id and
       saying to wait for it to finish (use `error_response`);
     - remove `<project>/` folder with `shutil.rmtree` if it exists
       (a failure there → plain raise so the handler maps it; do not
       pretend the delete happened);
     - then `delete_jobs_for_project` + `delete_project`; return
       `Response(status_code=204)`.
     - The run cache (`data/cache.db`) is NOT touched (document in the
       docstring why: content-hashed, shared, harmless).
- **Tests (TestClient, tmp `ANDAR_DATA_DIR`):**
  1. create (multipart fixture) → DELETE → 204; `GET /projects/{id}` → 404
     NOT_FOUND envelope; the project folder is gone from disk; its db row and
     interview job rows are gone.
  2. unknown id → 404 envelope.
  3. active-job guard: create a project, insert a `running` job row via
     `app.db.insert_job` + `update_job`, DELETE → 409 with code
     `JOB_RUNNING`; the project still exists; mark the job `failed`, DELETE
     again → 204.
  4. cache file survives the delete (create a dummy `cache.db` under the tmp
     root first, assert it still exists after).
- **Verify:** `.venv\Scripts\python.exe -m pytest backend\tests\test_api_projects.py -q`
  then the full backend suite.
- **Expected:** new tests pass; full suite green (202 + N).
- **Do NOT touch:** any other endpoint, `config.py`, Phase 1/2 modules, docs.

---

### Task A.2 — Frontend: delete control + typed client

- **Goal:** a discoverable, confirm-first delete in the UI; typed client call;
  disabled in demo mode (the demo pages are already read-only separate
  components — no change needed there).
- **Files:** `frontend/src/api/client.ts` (+`deleteProject(id): Promise<void>`,
  DELETE, 204 → resolves, non-2xx → `ApiError` via the existing envelope
  parsing), `frontend/src/pages/ProjectList.tsx` (per-card delete),
  `frontend/src/App.tsx` or the project header component (project-page
  delete), `frontend/src/lib/demoMode.ts` untouched, new small component
  `frontend/src/components/ConfirmDelete.tsx` if useful, plus tests
  (`frontend/src/api/client.test.ts` extension or a new test file).
- **Steps:**
  1. `client.deleteProject(id)`.
  2. `ConfirmDelete`: two-step — a red "Delete project" action that expands to
     an inline confirm: "Delete <name>? This removes its network, demand,
     results and plans on disk. This cannot be undone." with **Delete
     permanently** (calls the API; disabled while in flight) and **Cancel**.
     Errors render verbatim (e.g. the 409 JOB_RUNNING message from the
     backend).
  3. Wire it on the ProjectList cards (small "Delete" action) and on the
     project page header (a "Delete project" button next to the project
     metadata). On success: from the project page navigate to `/`; from the
     list, refresh the list.
  4. Tests: stub `fetch` — 204 resolves (and the request method/path are
     `DELETE /projects/<id>`); a 409 envelope body becomes an `ApiError` with
     code `JOB_RUNNING`; a 404 → `NOT_FOUND`.
- **Verify (verbatim tails):** `npm run build` clean; `npx vitest run` all
  passed.
- **Expected:** build clean, suite green (102 + N).
- **Do NOT touch:** demo-mode components, `types.ts` (no new types needed),
  other pages.

---

## Done when

- Backend + frontend suites green; deleting a project removes it everywhere
  (list, page, disk) and a running job blocks deletion with an honest error.
- The orchestrator's browser QA deletes the QA project via the UI and sees it
  vanish from the list.
