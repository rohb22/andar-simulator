# Addendum — Single-approach phase plans (any intersection, safety by construction)

> The vision (human, 2026-12-07): **one approach (lane/direction) per phase.**
> "Give a go northbound" — never northbound *and* southbound together:
> opposing/left-turning traffic could collapse. With exactly one approach green
> at a time there is no opposing green movement to conflict with, so the plan
> is conflict-free **by construction**, and the enforcer instruction is
> unambiguous ("Hold Northbound"). Diagonal arms need no compass side — they
> simply get their own phase (named by edge id until the human renames it).
>
> The cycle is split across the K phases by demand; each phase serves one
> approach's **real turns** (from `turn_pairs` — no fabricated movements).
> The operator-set cycle is split, never changed. Every result stays a
> simulated estimate and is labelled as such.
>
> **Honest capacity note (state it in the docs):** one-approach-at-a-time
> phasing halves capacity versus two-approach phasing (each approach gets
> ~cycle/K green instead of ~cycle/2), so Webster can report `saturated` — the
> optimizer surfaces that and clamps the cycle honestly. Merged phases are
> deliberately NOT exposed in v1 (future work, human decision).
>
> Contract already updated: `docs/api.md` `Phase` model + GET/POST
> `/projects/{id}/phases` + optimize honors stored phases;
> `docs/assumptions.md` C1. Execute P.1 → P.5 in order; each task ends green.

---

### Task P.1 — Phase model + endpoints (+ approach keys)

- **Goal:** per-project phase plan = ordered list of single-approach phases;
  default one phase per approach; movements come from the junction's real
  turns.
- **Files:** `backend/app/optimize/phases.py` (new: model, defaults,
  validation), `backend/app/api/phases.py` (new router), `backend/app/main.py`
  (include), `backend/tests/test_phases.py` (new).
- **Steps:**
  1. Shape: `{"phases": [{"id": "p1", "name": str, "movements":
     [[from_edge, to_edge], ...]}]}` stored at `<project>/net/phases.json`.
  2. `default_phases(net, junction_id)` — one phase per incoming edge that
     has ≥1 real movement; `movements` = that edge's real turns; `name` =
     the approach label when unique (`"Northbound"` etc.) else
     `"Arm <edge-id>"`; ordered N, E, S, W then the rest by edge id.
  3. **Validation rule:** every movement in a phase MUST share one
     `from_edge` (violation → 400 VALIDATION, plain message: "a phase serves
     one approach — move <movement> to its own phase"). Each movement in ≤1
     phase; unknown movements → 400 listing valid ones; leftover movements →
     `unassigned` (never green).
  4. **Approach keys** (so diagonal/unlabelled arms are addressable):
     `approach_key(label_or_edge_id)` — the API accepts a compass label OR
     `edge:<id>` anywhere an approach is named (demand `approach_map` values,
     CSV `approach` values via the mapping form). Unlabelled arms use
     `edge:<id>`. Validate against the junction's incoming edges.
  5. `GET /projects/{id}/phases` → stored plan or default (`source`), plus
     `unassigned` and `warnings` (e.g. an approach with no movements).
  6. `POST /projects/{id}/phases` (full list) → validate → 200 (or 400).
  7. Tests: fixture default = 4 single-approach phases, ordered, each with
     its real turns; diagonal-arm net (conftest `diagonal_arm_net` exists) →
     default phase named `Arm <edge>`; POST roundtrip; two-from-edges-in-one-
     phase → 400 with the message; unknown movement 400; unassigned reported.
- **Verify:** `backend\tests\test_phases.py -q` + full suite.
- **Do NOT touch:** webster/candidates/tls/optimizer.

---

### Task P.2 — Webster with K phases (single-approach ratios)

- **Goal:** greens per phase from each approach's demand; min-cycle floor
  `K × (MIN_GREEN_S + clearance)`; saturation flagged honestly.
- **Files:** `backend/app/optimize/webster.py`, `backend/tests/test_webster.py`.
- **Steps:**
  1. `webster_phases(phase_y: list[float], cfg, fixed_cycle_s=None, names=None)
     -> TimingPlan` — `L = K×(YELLOW_S+ALL_RED_S)`; `Y = Σ phase_y`; `C` from
     the Webster formula clamped, or the operator cycle exactly (bounds
     checked; out-of-range refuses — existing behavior); `g_i =
     round(G·phase_y_i/Y)` with the same min-green assembly.
  2. **Feasibility floor:** `min_cycle = K × (MIN_GREEN_S + YELLOW_S +
     ALL_RED_S)`; `C = max(C, min_cycle)` (document why: K single-approach
     phases each need min green + clearance). Saturated (`Y >= 0.97`) →
     `WebsterUnsatError` as today.
  3. `phase_y_for_plan(pcu_by_approach, lanes_by_approach, phases)` — for
     each phase (single approach or, defensively, its first from-edge):
     `pcu/lanes/SATURATION` of that approach.
  4. Keep `webster_two_phase` unchanged (legacy, still tested) — it is no
     longer used by the optimizer.
  5. Tests: 4-phase hand-computed case (state the arithmetic); operator
     cycle 180 split across 3 phases; min-cycle floor bumps a low-demand T
     case to `3×(7+4)=33 s`; saturation raises.
- **Verify:** `backend\tests\test_webster.py -q` + full suite.

---

### Task P.3 — TLS writer: one-approach phases

- **Goal:** program built from the phase list; no unsafe green possible.
- **Files:** `backend/app/optimize/tls.py`, `backend/tests/test_tls.py`.
- **Steps:**
  1. One green phase per stored phase: links whose `(from,to)` belongs to
     the phase (and only those) → `G` (single-approach: all turns safe, no
     opposing green); then `y` (all its links) → all-red; programID unchanged.
  2. Links not in any phase → `r` always + a warning (reported, not fatal).
  3. Assert at write time: every phase's movements share one from-edge (call
     the P.1 validator; a violation is a bug, raise plainly).
  4. SUMO smoke test: 3-phase single-approach plan on the fixture traffic_light
     variant → exit 0, NO "Unsafe green phase" warning, state lengths match,
     phases in declared order.
- **Verify:** `backend\tests\test_tls.py -q` + full suite.

---

### Task P.4 — Optimizer/CLI/plans wiring + demo regeneration

- **Goal:** the optimizer uses the stored phase plan; plans read
  "Phase i: Hold <name> <g> seconds (all turns allowed)"; demo set
  regenerated.
- **Files:** `backend/app/optimize/optimizer.py`,
  `backend/app/optimize/candidates.py` (cycle grid; split factor scales each
  phase's share and renormalizes — K=1 degenerate = no-op),
  `backend/app/plans/generate.py`, `scripts/optimize_headless.py`,
  `scripts/make_demo.py` (re-run) + regenerated demo JSON, plus tests
  asserting the new phase shape.
- **Steps:**
  1. `optimize_period` loads phases (stored or default), `phase_y_for_plan`,
     `webster_phases`; pass `names` so the TimingPlan carries them.
  2. Plan text: per phase `Phase i: Hold <name> <g_i> seconds (all turns
     allowed)`; cycle line unchanged (operator-set marker preserved).
  3. CLI prints the phase lines; docstring notes the stored plan is used.
  4. Regenerate the demo set; record the new before/after numbers honestly
     (one-approach phasing changes them — expected; note any `saturated`
     flags in the demo projects' payloads).
- **Verify:** the three Task-2.13 CLI proof runs (full / simple / `--cycle
  180`) + full suite + `scripts/make_demo.py`.

---

### Task P.5 — Frontend: phase editor + display (follow the redesign)

- **Goal:** assign names/order to single-approach phases; plans render them;
  the merged redesign's field-rotation view carries the new phase model.
- **Files:** `frontend/src/api/types.ts` (`Phase {name, green_s, left_turns,
  movements}`; PhasesResponse; `getPhases`/`savePhases`), new
  `frontend/src/components/PhaseEditor.tsx`, `frontend/src/pages/
  NetworkPage.tsx` mount, `frontend/src/components/OperationalPlanCard.tsx`
  (+ `frontend/src/lib/runView.ts` `.street` at ~line 326),
  `frontend/src/lib/phaseView.ts` + tests, css. **Follow
  `docs/ui-design.md` for every visual decision.**
- **Steps:**
  1. Editor: list phases in order (name input per phase = approach label or
     "Arm <edge>"; the approach's real turns listed read-only under it);
     up/down reorder; nothing else editable in v1 (one approach per phase is
     the rule — no movement reassignment); unassigned approaches shown; save
     posts the full list; errors verbatim; use the existing card/button/
     warning classes.
  2. **Rotation view (redesign):** step line becomes
     `MOVE — Let <phase.name> traffic go` / `Hold all other approaches` /
     `<green_s> sec`; CLEAR row unchanged; op-card header/verdict/details
     unchanged. Update `runView.ts`'s `.street` usage the same way.
  3. Run/Plans: render `plan.phases[].name` where structured phase info is
     shown (plan text stays backend-authored, byte-exact).
  4. Tests: reorder helper, name defaulting, save payload shape, rotation
     step text for a single-approach phase.
- **Verify:** `npm run build` + `npx vitest run`; orchestrator QA on the real
  junction.

---

## Done when

- Any junction (T, 5-arm, diagonal arms) has one phase per approach by
  default; the optimizer splits the cycle across them (fresh or
  operator-set), reports `saturated` honestly when single-approach capacity
  is exceeded, and the plans read "Hold <approach> n seconds (all turns
  allowed)"; the frontend lets the human name/reorder phases; suites green;
  demo set regenerated; orchestrator QA on "soldiers" passes.
