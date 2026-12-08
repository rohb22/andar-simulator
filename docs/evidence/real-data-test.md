# Real-data product test — two real Bangkok junctions (figshare 10.6084/m9.figshare.14643411)

Data: manual turning-movement counts (2014-07-31) + field signal logs, extracted from
`manual-volume.rar` / `manual-signal.rar`. Left-hand traffic adapted (L/R swapped,
S→T) onto standard right-hand SUMO geometry. All counts are the researcher's
field counts, not synthetic.

## Case 1 — J4 Sathon-Surasak (busy, ~7 900 veh/h): refused honestly

Project `p_cd85a33e`: 4 arms named from the field, 3/3/2/2 lanes, signalized.
AM demand 15 819 veh (2 h), PM 14 980; midday/night `no_data` (real collection gaps).

Result: **skipped with a plain reason**

> demand exceeds capacity even at the 240 s maximum cycle: total flow ratio
> Y = 1.945 is at or above 1.0: demand exceeds capacity, so no green split of
> a 240 s cycle can clear it. Reduce demand or add capacity before planning.

This is correct for one-approach-per-phase control: the real field plan groups
both Sathon directions in one phase (field log: P1 = 54 % of the AM hour,
P3 = 27 %, P5 = 15 %).

## Case 2 — J6 Bangrak (3 approaches, ~1 850 veh/h): feasible but worse than doing nothing

Project `p_e4a4c590`: 3 arms (west entering excluded, west exit kept — exactly
what the curation Exclude/role model is for), 2 lanes each, signalized.
AM demand 3 444 veh (2 h), PM 3 251; midday/night `no_data`.

| Period | Plan | Delay before → after | Throughput | Served | GEH |
|---|---|---|---|---|---|
| AM | N 13 s / E 21 s / S 19 s, cycle 65 s | **28.2** → **136.8 s** | 1107 → 1169 vph | 585/787 (74 %) | does_not_match (67 % under 5) |
| PM | N 18 / E 17 / S 18, cycle 65 s | **44.7** → **143.1 s** | 1080 → 1200 vph | 600/804 (75 %) | does_not_match (83 % under 5) |

Baseline line (default mode `unregulated`):
`Compared with: unregulated junction (no signal or officer)` — the earlier run
compared against the imported TLS program (64.8 s baseline); the honest
do-nothing baseline lowers it to 28.2 s, and the single-direction rotation is
even further from being useful.

0 teleports, 0 collisions. The tool reports the loss honestly, but it has
nothing better to offer: **single-approach phases split opposing directions of
the SAME street into separate phases** (N alone, then S alone), adding red time
to both. The real field controller groups them — and, per the policy decision,
groups are not offered (they require enforcing "no turn", impossible in PH
practice).

Field log at J6: phases split ~equal thirds (~1 250 / 1 350 / 1 000 s per hour).

## Bugs found by real data (all fixed with regression tests)

1. Flow ids with spaces (`f_Charoen Rat Road_R_car`) crashed SUMO — ids are now
   sanitised, display names untouched (`bb3a33d`).
2. Job path used the strict labeller on diagonal arms (`bearing 297°…`) —
   tolerant labelling with edge-id fallback (`4f2447f`).
3. Job validated phases against the project row's legacy junction instead of the
   curated centre — curation centre wins (`61381ec`).
4. GEH compared arm names vs edge ids → false `does_not_match` — curated arm
   names are the canonical keys (`18d3d73`).

## Final verdicts (after verdict-first, commit c60dc64)

Sathon-Surasak, AM: **not feasible** — *"This junction cannot be run one
direction at a time at these volumes: total Y = 1.95 (Surasak Road 0.81,
Charoen Rat Road 0.63, Sathon Road (south) 0.26, Sathon Road (north) 0.25).
Options: add a lane on Surasak Road, divert some traffic, or keep the current
control."* PM similar (Y = 1.71, Charoen Rat busiest).

Bangrak, AM and PM: **keep current** — *"Not recommended here — the current
control performs better at these volumes. Keep the current arrangement."*
Baseline: *"unregulated junction (no signal or officer)"* (default mode).
The verdict and the comparison basis are the final two lines of the printed
plan.

## Conclusion (product decision)

- The pipeline is real-data-ready: counts accepted with the field's own street
  names, real gaps become `no_data`, infeasible volumes are refused with plain
  reasons and per-arm overload facts, every assumption is labelled, and plans
  carry their verdict.
- Single-approach phasing is safe but **not usable as the only control model**
  at realistic volumes: it splits the same street's opposing traffic and
  measurably worsens delay (Bangrak: 65 → 137 s; Sathon: mathematically
  infeasible, Y = 1.95).
- **Grouped (multi-approach) phases are deliberately NOT supported** (human
  decision 2026-12-08, recorded in assumptions C1): a group phase requires
  "go but don't turn", which is not enforceable in PH field practice. The
  product's correct answer for such junctions is the red verdict above —
  name the overload, suggest capacity, or keep the current control.
- Thus the product optimizes every junction where "one direction at a time"
  is workable, and gives a defensible answer everywhere else.
