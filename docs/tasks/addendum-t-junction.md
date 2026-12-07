# Addendum — T-junctions (and any arm count): movement-aware turn split

> Triggered by the real "soldiers" intersection, which is a **T (3 arms)**.
> The architecture already handles any arm count (labels, edges, turns, flows,
> Webster, GEH are arm-agnostic) — but the assumed turn split was applied
> blindly as T/R/L on every approach, so a T's stem would fabricate a
> through-movement that does not exist and the flow builder would (correctly)
> refuse it. This task makes the assumption split aware of the movements that
> actually exist. Contract already updated: `docs/api.md` `Assumption.kind`
> gained `turn_split_adjusted` + the demand section explains the rule;
> `docs/assumptions.md` D9 updated.

---

### Task T.1 — Movements-aware expansion + T fixture + caller wiring

- **Goal:** simple-count uploads work on T-junctions (and any junction):
  counts split only across existing movements, missing share redistributed
  proportionally, totals exact, adjustment labeled.
- **Files:**
  `backend/app/demand/expand.py` (extend `expand_counts`),
  `backend/app/api/demand.py` (pass `available_turns`),
  `scripts/optimize_headless.py` (pass `available_turns`),
  `backend/tests/fixtures/make_t_fixture.py` (generator) +
  `backend/tests/fixtures/t_junction.osm.xml` (generated, committed),
  `backend/tests/test_expand.py` (extend) + `backend/tests/test_api_demand.py`
  (one T case), `frontend/src/api/types.ts` (AssumptionKind union).
- **Steps:**
  1. `expand_counts(..., available_turns: dict[str, set[str]] | None = None)`:
     when provided, for each approach the requested split `{T,R,L}` is
     restricted to `available_turns[approach]`; the restricted weights are
     renormalized to the approach's count with `largest_remainder` (exact sum,
     no fabricated movement). `None` keeps today's behavior exactly.
  2. When any approach's available set differs from all three, append an
     `Assumption("turn_split_adjusted", detail="<approach> has no <turn>
     movement — its <p>% share redistributed across <existing turns>",
     editable=False, values={approach: {turn: fraction}})` — AND keep the
     existing uniform `turn_split` entry (the requested split) so the demand
     page's editable inputs keep working. One adjusted entry per affected
     approach (or one aggregated entry — your call, state which).
  3. Callers (`api/demand.py`, `scripts/optimize_headless.py`): build
     `available_turns` from `network.turn_pairs` — `{from_label: set(turn)}`.
  4. T fixture generator: junction node `j` at lat 14.40930 / lon 121.04750;
     arms N (+0.0018 lat), E (+0.00205 lon), W (−0.00205 lon); each way two
     nodes ending at `j`, `highway=residential`, names "North Arm"/"East
     Arm"/"West Arm"; no south arm. Numeric OSM ids (netconvert requirement).
     Build it once and record the junction id/type in the commit message.
  5. Tests:
     - Expansion on the T (3 approaches): totals preserved exactly; the stem
       approach produces **no T rows**; its count splits 50/50 L/R when the
       requested split is 70/15/15 restricted to {L,R} (hand math in a
       comment); `turn_split_adjusted` present with per-approach values;
       uniform `turn_split` still present.
     - 4-arm regression: no `turn_split_adjusted`, existing tests unchanged.
     - `POST /demand` with `demand_simple.csv` on a T project → 200 with the
       adjusted assumption; `GET /demand` echoes it.
     - Optional end-to-end: `scripts/optimize_headless.py --osm
       backend/tests/fixtures/t_junction.osm.xml --csv
       backend/tests/fixtures/demand_simple.csv --period am_peak --out
       data\tmp\t-run` (cold cache for the T net; one period ≈ 1 min) — record
       the before/after lines and that plans were produced.
- **Frontend:** only `types.ts` (union). The demand page renders assumptions
  generically (verified) — no component change expected; if any found, state it.
- **Verify:** `backend\tests\test_expand.py backend\tests\test_api_demand.py -q`,
  the full backend suite, the optional CLI run, `npm run build` + `npx vitest run`.
- **Do NOT touch:** `webster.py`, `candidates.py`, `tls.py` (already
  arm-agnostic), the diagonal-arm files from the parallel addendum, docs.

---

## Done when

- Backend + frontend suites green; a T project accepts simple counts with a
  labeled adjusted split; the optimizer produces plans for the T; the 4-arm
  fixture behaves exactly as before.
