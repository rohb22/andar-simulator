# Addendum — Diagonal arms: render with warnings, refuse politely

> Triggered by a real intersection ("soldiers", 5-approach cluster): the
> network endpoint 500'd because an arm sits at ~30.6° from north, outside the
> N/E/S/W ±45° windows. The guard is right (a diagonal arm is a human
> modelling decision, AGENTS §15) — the response is wrong. This task makes the
> geometry renderable (unlabelled diagonal arms + `warnings`) and turns the
> accidental 500 into a plain 400 on demand upload. Contract already updated:
> `docs/api.md` `GET /projects/{id}/network` now documents `warnings`.

---

### Task D.1 — Backend: tolerant labels + warnings + demand 400

- **Goal:** the network endpoint always renders; diagonal arms are listed, not
  fatal; demand upload refuses with 400 VALIDATION and the plain message.
- **Files:**
  `backend/app/sim/network.py` (ADD `approach_label_or_none(edge) -> str | None`
  and `junction_approaches_tolerant(net, junction_id) -> (approaches, warnings)`;
  keep `approach_label` raising — that is the strict demand-path guard;
  existing behavior and tests untouched),
  `backend/app/api/network.py` (`build_network` uses the tolerant variant;
  response gains `warnings: list[str]`),
  `backend/app/api/demand.py` (the labeling call for `available_approaches`
  catches `ValueError` → `400 VALIDATION` envelope with the message + the hint
  "pick a 4-approach junction or edit the network (diagonal arms are never
  guessed)"),
  `backend/tests/test_api_network.py`, `backend/tests/test_api_demand.py`.
- **Steps:**
  1. Tolerant labeling: for each incoming edge at the junction, try
     `approach_label`; on `ValueError`, skip the label and append the
     exception's message to `warnings` (dedupe). Keep the strict
     `junction_approaches` untouched.
  2. `build_network` uses the tolerant variant for `label` assignment (the
     labeled edge set; the turn list can stay built from connections —
     unlabeled arms simply produce no labelled turn pairs; if `turn_pairs`
     itself raises on the diagonal arm, fall back to listing turns whose both
     ends resolve, and add a warning) and returns `warnings: []` when empty.
  3. Demand upload: wrap the `junction_approaches`-based label collection in
     try/except `ValueError` → 400 VALIDATION (envelope) with
     `str(exc)` + the hint; nothing is persisted on refusal.
  4. Tests:
     - Build a diagonal-arm net in a temp dir: copy the fixture's plain files,
       move one arm-end node (e.g. node `101`) onto a ~30° bearing, rebuild
       via `rebuild_from_plain`, create a project-like dir with that net, then
       `GET /network` → **200**, the three cardinal arms labelled, `warnings`
       non-empty mentioning the bearing, `network_version` present.
     - `POST /demand` on that project → **400 VALIDATION**, message contains
       the bearing text and the hint, nothing written under `demand/`.
     - Regression: the committed four-arm fixture → `warnings == []` and all
       labels/`turns` unchanged (existing tests already pin most of this).
- **Verify:** `backend\tests\test_api_network.py backend\tests\test_api_demand.py -q`, then the full backend suite.
- **Expected:** new cases pass; suite 206 + N green.
- **Do NOT touch:** `app/sim/network.py`'s existing functions/tests, other
  endpoints, config, docs.

---

### Task D.2 — Frontend: show the warnings

- **Goal:** the Network tab surfaces `warnings` instead of a silent oddity.
- **Files:** `frontend/src/api/types.ts` (add `warnings?: string[]` to
  `NetworkGeometry`), `frontend/src/pages/NetworkPage.tsx` (render each
  warning as an amber note above the map, labeled "Unlabelled arm" style;
  none → nothing), plus one small test if a pure helper is introduced.
- **Verify (verbatim tails):** `npm run build` clean; `npx vitest run` green.
- **Do NOT touch:** demo components, other pages, backend.

---

## Done when

- Suites green; the real "soldiers" project's network page renders with the
  diagonal-arm warning; demand upload there answers 400 with that message
  (or simply refuses) instead of 500; clean four-arm junctions are unchanged.
