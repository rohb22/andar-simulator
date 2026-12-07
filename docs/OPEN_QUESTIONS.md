# Open Questions — human decisions needed

These are the ambiguous or missing decisions in AGENTS.md. **The executor
does not guess silently**: until an item is answered, the recommended default
below is used, labeled in code/`docs/assumptions.md`/the UI exactly as shown.
Answer inline (e.g. "#1: agreed" / "#2: use 06:00–09:00") and the relevant
task will pick it up.

---

**#1 — Objective weights (AGENTS §9 says "confirm the weights with the human").**
- Why: the optimizer's whole ranking depends on it; the formula allows any
  relative weighting of delay (s), queue (veh), throughput (veh/h).
- Recommended default: `w1 = 1.0` (avg delay, seconds), `w2 = 1.0` (avg queue,
  vehicles), `w3 = 0.05` (throughput, veh/h). Typical before/after deltas then
  contribute comparable magnitudes: delay moves 5–30 points, queue 2–10,
  throughput 1–5. Weights are stored inside every result either way.
- If unanswered: use the default, tagged [GUESS] in assumptions and visible in
  the results UI.

**#2 — Period boundaries and unassigned bins.**
- Why: defines what "AM peak" etc. mean for every recommendation; counts CSVs
  may cover bins outside any period.
- Recommended default: AM Peak 07:00–09:00, Midday 11:00–14:00, PM Peak
  17:00–19:00, Night 22:00–06:00 (wraps midnight). Bins >50% inside a period
  belong to it; other bins are listed as "unassigned" in the demand summary
  and ignored by the optimizer. Per-project overrides are a small config
  change later if needed.
- If unanswered: default used, [GUESS]-labeled.

**#3 — Demo-day data is UNKNOWN until the demo (updated 2026-12-07).**
- The human confirms the tool will be demoed with data nobody has seen in
  advance; the best case is per-lane car counts per time bin. Therefore the
  input layer is built to **load what they bring**: the simple schemas are
  primary, common header aliases resolve automatically, per-lane rows sum,
  `counts_unit` can be declared, and every gap (turn split, classes,
  approaches) is a labeled editable assumption.
- Pre-confirming their header/units is NOT possible — so the upload page
  must make fixing a rejected CSV a 30-second task (clear error table +
  downloadable templates). That is a Phase-4 acceptance criterion.
- Recommended default: as implemented (vehicles-per-bin, all-cars, even
  splits) — all labeled `assumed`.
- Phase 5: real-intersection validation stays **pending data** until the
  demo; demo projects remain synthetic and clearly labeled.

**#4 — Real "before" signal timings.**
- Why: "before" currently = the OSM signal program (often wrong/simplified) or
  the raw priority junction. With the actual field timing, before/after
  comparisons become credible.
- Recommended default: keep OSM-derived "before", labeled as such; if the
  human can supply the actual timing sheet for a test intersection, add it
  as a manual `tlLogic` override for that project's before-scenario.
- If unanswered: OSM-derived before, labeled in results.

**#5 — PCU and saturation-flow source (AGENTS §6: cite, don't invent).**
- Why: Webster greens and the PCU-based objective depend on these.
- Recommended default: keep the [GUESS] placeholders (PCU: car 1.0, jeepney
  1.5, bus 2.5, truck 2.0, motorcycle 0.5, tricycle 0.75, ebike 0.5; sat flow
  1800 pcu/h/lane) until a citation is provided — e.g. DPWH planning manual or
  a local study. If you have a source, give it and the task updates
  `vehicle_params.py` + assumptions.
- If unanswered: [GUESS] values stay, visibly labeled.

**#6 — Two-phase scheme vs preserving protected-left phases.**
- Why: many PH signals have protected-left phases; optimizing a simplified
  two-phase plan could misrepresent such intersections.
- Recommended default: two-phase (NS / EW, permissive lefts) for v1 — it
  matches the AGENTS §9 enforcer example and keeps Webster/search tractable;
  existing programs are still simulated as the "before".
- If unanswered: two-phase; assumption C1 flagged.

**#7 — Pedestrians.**
- Why: enforcer plans in the field usually include pedestrian crossings; the
  simulator ignores pedestrians entirely.
- Recommended default: ignore (out of AGENTS scope); note the limitation in
  plan output footer text so enforcers know it is vehicle-flow only.
- If unanswered: ignored + limitation labeled.

**#8 — Bbox import via Overpass vs file-upload only.**
- Why: Overpass is free but rate-limited; file upload is bulletproof.
- Recommended default: both, file upload presented as the reliable path when
  Overpass fails (never a silent fallback — the error says exactly what
  happened).
- If unanswered: both implemented per Phase 3.

**#9 — Jeepney vClass: `passenger` vs `bus`.**
- Recommended default: `passenger` (permission-safe on every imported road;
  jeepney dynamics come from its own accel/speed/length params, which is what
  actually matters in the lane-based model). AGENTS allowed either.
- If unanswered: `passenger`, [DECISION]-logged.

**#10 — Map library: Leaflet vs MapLibre GL.**
- Recommended default: Leaflet (raster OSM tiles, simplest, free, matches the
  Dashboard's plain-React feel). AGENTS allows either.
- If unanswered: Leaflet.

**#11 — Backend hosting: Oracle Always Free VM vs laptop/PC + Cloudflare Tunnel.**
- Why: both free; Oracle A1 (4 OCPU ARM, 24 GB) is preferred by AGENTS §11
  but needs an account and an ARM-safe image (planned for).
- Recommended default: Oracle VM primary, Tunnel documented as fallback.
- If unanswered: docs cover both; deployment waits on account availability.

**#12 — Cycle time: bounds AND the operator-fixed cycle workflow.**
- Update (2026-12-07): the human describes the field workflow as "they set
  a cycle time — say 180 s — and the lanes split it accordingly". So the
  optimizer accepts an operator-set cycle per period (`cycle_s` /
  `period_cycles`): the Webster cycle formula is skipped, the fixed cycle is
  split across the two phases by demand, and results/plans label it
  `operator-set`. A "dynamic" cycle (different per period) is exactly
  `period_cycles`.
- Recommended default: free-cycle bounds widened to 45–240 s (must admit
  180 s; was 45–120), min green 7 s, yellow 3 s, all-red 1 s (true
  clearance 4 s per phase change; AGENTS §9's example text says "3
  seconds" — we print the real value).
- If unanswered: defaults used, [GUESS]-labeled; operator-set cycles are
  always honored within the bounds.

**#13 — Night period spanning midnight — confirm the split.**
- Recommended default: single Night period 22:00–06:00 (wraps); bins
  05:00–06:00 belong to Night, not AM Peak.
- If unanswered: wrap, per D2.

**#14 — Demo projects: synthetic counts acceptable for the public demo?**
- Why: AGENTS requires pre-computed demos; real counts are better marketing
  but may not exist yet.
- Recommended default: synthetic counts stamped "sample data (synthetic) —
  for demonstration only"; swap in real anonymized counts when #3 provides
  them.
- If unanswered: synthetic, labeled.

**#15 — Scope of cluster mode (adjacent-intersection offsets).**
- Why: AGENTS §1 allows a small cluster as optional, last.
- Recommended default: not in v1 at all; revisit only after Phases 1–5 are
  done and the human asks.
- If unanswered: excluded.

**#16 — Simple-format defaults: turn split and PH vehicle mix.**
- Why: with totals-only data, the recommended greens depend on the assumed
  turn split, and capacity depends on whether slow vehicles are represented.
  These are the two most result-changing assumptions in the whole tool.
- Recommended default: turn split T 70 / R 15 / L 15, user-editable on the
  demand page and labeled in every result and plan; class handling =
  all-cars by default with an explicit opt-in PH mix toggle
  (car .40 / motorcycle .35 / jeepney .10 / truck .03 / tricycle .03 /
  suv .05 / bus .02 / ebike .02 — GUESS, pending citation, OFF by default,
  because inventing a mix silently is worse than simulating plain cars).
- If unanswered: defaults are used and labeled `assumed` everywhere results
  appear.

---

## Smaller notes (no decision blocking, just awareness)

- The AGENTS §9 example clearance line ("+ 3 seconds clearance") is prose; the
  implementation prints the actual yellow+all-red (4 s by default). #12.
- `intersection_id` in the CSV must be a single value per upload (one project
  = one intersection). Documented in api.md; loosen only if asked.
- SUMO version drift dev-vs-container is recorded in assumptions N6; if
  versions differ materially, rerun the fixture evidence on the container.
- Overpass was unreachable from the dev machine's network during Phase-4 QA
  (HTTP 000 to overpass-api.de, 2026-12-07). The file-upload path is the
  verified working route and the UI's Overpass failure message is the
  designed fallback; re-verify live Overpass during the Phase-5
  clean-machine check.
