# Addendum — Intersection curation (click the dots, name the streets, exclude the junk)

> The workflow the human wants: inside the box, junction **dots** are clickable;
> click the dot(s) that make up the intersection (multi-select for long/merged
> intersections like the ANDAR PPO network); then curate each touching **arm**:
> **name** it ("X Street"), set its **role** (two-way / entering only / exiting
> only / excluded), and **exclude** irrelevant edges (store entrances, service
> roads, driveways). Everything downstream derives from this curation — phases
> (one per kept entering arm, named), demand approach names, plans, metrics.
>
> Contract already updated: `docs/api.md` GET/POST `/projects/{id}/intersection`
> + the "Derived everywhere" rules; `docs/assumptions.md` N9. Single-approach
> phase rule (C1) unchanged. Execute C.1→C.5 in order; **suites are the gate —
> no separate manual QA round**. Ship fast: minimal, boring code; no scope creep.

---

### Task C.1 — Backend: curation model + derivation

- **Goal:** one module that stores/validates the intersection curation and
  everything derives from it.
- **Files:** `backend/app/sim/curation.py` (new), `backend/app/optimize/phases.py`
  (default phases derive from curation), `backend/app/sim/network.py`
  (movements/turn filtering helper), `backend/tests/test_curation.py` (new).
- **Steps:**
  1. Doc shape at `<project>/net/intersection.json`:
     `{"center_junctions": [ids], "edges": {edge_id: {"name": str|null,
     "role": "entering"|"exiting"|"excluded"}}, "phase_order": [edge_ids]}`.
  2. `default_intersection(net)` — centre = the junction with the most
     incoming edges (network-wide); roles by direction (to-junction in centre
     → entering; from-junction in centre → exiting); names null.
  3. `load/store` (atomic), `validate_intersection(net, doc)` — ids exist,
     edges touch the centre, roles valid, phase_order ⊆ kept entering edges.
  4. **Derivations:**
     - `kept_edges(doc, net)` → entering/exiting edge sets (excluded and
       internal edges removed; an edge is internal if both its junctions are
       in `center_junctions`).
     - `arms(doc, net)` → list with edge id, name, role, lanes, compass label
       fallback.
     - `movements(doc, net)` → `turn_pairs` filtered to kept edges only.
     - `default_phases` (P.1) now uses `movements` + names from curation,
       ordered by `phase_order` (unlisted entering arms keep their natural
       order after); names: curation name → compass label → `Arm <edge>`.
  5. Tests (fixture net + a synthetic 5-arm/diagonal net from existing
     fixtures): default centre/roles; name → phase name; excluded edge absent
     from arms/movements/phases; internal edge absent; phase_order respected;
     validation errors (unknown junction/edge/role, bad order) with plain
     messages; multi-junction centre (two joined nodes via `diagonal_arm_net`-
     style patch or a small hand-built plain variant) merges arms.
- **Verify:** `backend\tests\test_curation.py -q` + full suite.
- **Do NOT touch:** API routes, optimizer, frontend, docs.

---

### Task C.2 — Backend: intersection endpoints + demand wiring

- **Goal:** the curation is served/persisted and demand keys accept arm names.
- **Files:** `backend/app/api/intersection.py` (new router, include in
  `app/main.py`), `backend/app/api/demand.py` (approach name resolution),
  `backend/app/api/demand.py` + `backend/app/api/jobs.py` (pass curated
  movements/arms into expansion + labeling), tests
  (`test_api_intersection.py` new, extend `test_api_demand.py`).
- **Steps:**
  1. `GET /projects/{id}/intersection` — stored or default + `arms` + warnings
     (per the contract).
  2. `POST /projects/{id}/intersection` — validate + store; if the set of
     kept entering arms changed → clear demand artifacts, status back to
     `network_ready`, `note` says so; 200 with the fresh payload.
  3. Approach resolution: extend the approach-key helper so a CSV `approach`
     value resolves to an arm by **name (case-insensitive)** → compass label →
     `edge:<id>`; error messages list the valid **arm names**; demand summary
     reports the resolved mapping (no silent guesses).
  4. Demand upload + simulate/optimize use curated arms/movements: labels for
     expansion come from kept entering arms only; unassigned/excluded edges
     never enter flows.
  5. Tests: GET default matches C.1; POST roundtrip; demand by name works;
     demand mentions an excluded edge → 400 listing valid names; changing the
     arm set clears demand with the note; unchanged save does not.
- **Verify:** `backend\tests\test_api_intersection.py backend\tests\test_api_demand.py -q`
  + full suite.
- **Do NOT touch:** optimizer internals, frontend, docs.

---

### Task C.3 — Optimizer/plans: curated arms end to end

- **Files:** `backend/app/optimize/optimizer.py`,
  `backend/app/optimize/{webster,candidates}.py` (only whatever breaks),
  `backend/app/plans/generate.py`, tests.
- **Steps:** optimize_period loads curation → movements/arms → pcu_by_edge
  only for kept entering edges → phases from curation names/order →
  candidates/evaluate unchanged; plan text already phase-named; ensure
  excluded edges appear in no metric/plan; a project whose curation keeps
  3 of 6 arms simulates only those 3.
- **Verify:** full backend suite + the T CLI run
  (`t_junction.osm.xml` + `demand_simple.csv`, `--period am_peak`) with the
  curation saved in its scratch dir; report the phases used.
- **Do NOT touch:** API routes, frontend.

---

### Task C.4 — Frontend: the curation canvas (step 1)

- **Files:** `frontend/src/components/IntersectionSetup.tsx` (new; replaces
  the PhaseEditor mount in the wizard step 1), `NetworkMap.tsx` (junction
  dots clickable, selected-centre highlight, arm highlighting), `client.ts`
  (`getIntersection`/`saveIntersection`), `types.ts`,
  `frontend/src/lib/intersectionView.ts` + tests, `index.css`
  (**follow `docs/ui-design.md`**). Remove the separate PhaseEditor panel
  (phases now derive); keep the rotation card untouched.
- **Steps:**
  1. Dots are clickable; selected dots form the centre (multi-select,
     toggle); "Use largest junction" shortcut when none selected; show dot
     count.
  2. Arms panel per touching edge: arrows for direction (→ ⇄ ←), name input,
     role select (two-way / entering only / exiting only), **Exclude** toggle;
     two-way is stored as one entering + one exiting (map the pair); excluded
     arms greyed; internal edges hidden with a note.
  3. Save → POST; changed-arm-set note surfaced; refetch geometry; phases
     preview (read-only list of derived phase names) so the user sees what
     will be green.
  4. Tests: pair→roles mapping, arm grouping (street = pair), role/exclude
     toggling, save payload shape (full doc).
- **Verify:** `npm run build` + `npx vitest run`.
- **Do NOT touch:** backend, plan/rotation components.

---

### Task C.5 — Closeout: demo + suites + docs touch

- **Files:** `scripts/make_demo.py` (regen), demo JSON committed, plus any
  README/docs line that still describes the old junction-candidate flow.
- **Steps:** run `make_demo.py` (demo projects are 4-arm fixture → defaults
  unchanged); regenerate; full backend + frontend suites; grep for stale
  wording ("junction candidates", "Use this junction") and update the docs
  touched; commit.
- **Verify:** both suites green; demo index loads in a served build.
- **Do NOT touch:** behaviour.

---

## Done when

- In the UI: click the T's dot, name its three streets, exclude any service
  arm, save; the phases preview shows the three named phases; demand upload
  accepts the street names; optimize + rotation use them. Suites green.
