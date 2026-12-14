# UI design system (follow this for every frontend change)

Source: the merged `figma/redesign-frontend-user-experience-a20c` branch
(commit `40c4c77`). This file is the binding contract for UI work — new
screens and components must follow it, not invent a parallel style.

## Look and feel

- **Light theme, plain CSS classes** (no UI framework, no Tailwind, no CSS-in-JS).
  All styles live in `frontend/src/index.css`; print rules only in
  `frontend/src/print.css` under `@media print`.
- Font: `Inter, ui-sans-serif, system-ui, …`, 16px / 1.6. Ink `#20293a`,
  page `#f5f7f6`, links `#0b5cad`. Existing dark-mode overrides in
  `index.css` must keep working — add matching overrides when you add colors.
- Single-column shell: `main` max-width 900px, 24px padding; `.app-nav`
  (brand left, links right) and `.app-footer` (honesty labels) wrap every page.
- Cards: soft border (`rgba(128,128,128,0.35)`-style separators), generous
  padding, no heavy shadows. Section headings `h3` inside cards.

## Component vocabulary (reuse, don't duplicate)

| Component | Purpose |
|---|---|
| `ConfirmDelete.tsx` | red action → inline confirm (destructive actions) |
| `ErrorNote.tsx` | renders `ApiError.message` + `details` verbatim |
| `OperationalPlanCard.tsx` | **field rotation** view of a `PlanOutput` |
| `NetworkMap.tsx` / `MapPicker.tsx` | Leaflet maps, OSM attribution mandatory |
| `ResultsView.tsx` | metrics / charts / GEH badge blocks |
| `DemoList.tsx` | read-only demo mode (badges: READ-ONLY) |

## Language and labeling (AGENTS §2.4/§9/§10 — non-negotiable)

- Plans are **field rotations**: "Follow this rotation", "Use a timer.
  Complete each row from top to bottom", `MOVE` → "Let <direction> traffic
  go", `CLEAR` → "Stop everyone and clear the intersection", "Repeat from
  step 1 until <end time>".
- Every result block carries **"simulated estimates — validate in the
  field"**; demo data says **READ-ONLY**; validation shows its status *and
  level*. Inferred demand is handled server-side and is **not** shown as an
  assumptions block in operator screens (the old block was clutter). The
  Counts step keeps only the file's unit choice (vehicles per bin / per hour).
- The backend's `plan.text` is rendered **byte-exact** — never reworded in the
  browser.
- Disabled controls in demo mode carry `READ_ONLY_TOOLTIP`; amber notices use
  `.warning-note`.

## Phase model note (P.5 must carry the redesign)

`OperationalPlanCard` currently derives rotation text from the legacy
`phase.street` (`"NS"|"EW"`). The phase model replaces it with
`phase.name` ("Northbound", "X Street", "Arm <edge>"), one approach per
phase. The rotation must become:

- step: `MOVE — Let <phase.name> traffic go` · `Hold all other approaches` ·
  `<green_s> sec`
- `CLEAR — Stop everyone and clear the intersection` · `<clearance> sec`
  (unchanged)

`runView.ts` has the other `.street` usage (line ~326) — update it the same
way. Do not reintroduce a two-street abstraction in the UI.

## Verdict-first recommendations

Every period result and plan card opens with a verdict banner **above** the
tables: green `.verdict-apply` ("Recommended"), amber `.verdict-keep` ("Not
recommended") or red `.verdict-not-feasible` ("Cannot run one direction at a
time"). The sentence inside is the backend's `recommendation.text`, rendered
verbatim — never reworded in the browser.

A `keep_current` rotation is still shown, under an amber `.rotation-warning`
band, because the numbers stay useful; a `not_feasible` period shows the
explanation and no rotation at all (there is none). A stored result that
predates `recommendation` shows no banner rather than a guessed one.

## Operator timing clamps (advanced timing option)

Under **Step 3 → Advanced timing option**, three ordinary labeled fields, in
this order and wording:

1. **Minimum hold (seconds)** — 7–40, default 10; helper "How long each
   direction is held. Raise it if local practice needs longer holds."
2. **Maximum cycle (seconds)** — 240, shown as the tool's limit (read-only).
3. **Fixed cycle (seconds)** — optional; blank lets ANDAR choose.

Never clamp a form value in the browser: an out-of-range hold or cycle is
refused with the backend's plain message.

Next to a plan's cycle, a small badge names the bound that shaped it:
**"Optimal for these counts"**, **"Minimum hold 20 s applied"**,
**"Fixed cycle 180 s"** or **"Maximum cycle 240 s applied"** (use a quiet
`.badge muted` for the first, `.badge warning` for a clamp). Directly under it,
render the backend's own `Why:` sentence byte-exact — it is already product
copy, so do not reword or recompose it. A stored result that predates the
`constraints` field shows no badge and no sentence rather than inventing one.

## Explicit comparison baseline (`Compared with: …`)

At the top of **Step 3 → Advanced timing option**, a **Current arrangement**
radio group says what the recommended plan is compared with:

1. **Unregulated (default — no signal or officer)** — the default; the request
   omits `baseline` and the server default applies.
2. **As imported with the map** — sends `baseline: {mode: "imported"}`.
3. **Enter current timing…** — sends `baseline: {mode: "entered", greens:
   [...]}`; one numeric green per derived phase name (`GET /phases`, in plan
   order), plus the computed cycle ("greens + 4 seconds clearance per change").
   Never pad, clamp, or guess a green.

Results and plan cards show **`Compared with: <description>`** above the verdict
banner, built from the result's `baseline.description` (backend product copy,
verbatim). The plan `text` already carries the same line after `Expected:` — do
not duplicate or rewrite it. A stored result without `baseline` shows no line.

## Step 1 map: only the intersection you defined

Once the curated centre and street roles are known, the map draws **only kept
arms** (`entering` / `exiting`) and labels each street once with its curated
name (falling back to the OSM name, then the compass label). Excluded roads,
roads that do not touch the centre, and internal centre edges are hidden.

A secondary **Show original drawing** button toggles the full imported network
(and its compass labels) so a missed lane can be found; the button then reads
**Show only my intersection**. Next to it, **Focus on intersection** refits the
map to the chosen centre and its arms after the user pans away; it works in
both drawings and never changes saved data. The curated state is driven by the
same document the setup panel saves, so saving updates the drawing without a
reload.

Hover tooltips use the **same name rule as the map label**: saved street name,
then OSM name, then `<compass> approach`, then `Road <edge id>`. Never show
`(unnamed edge)` when a map label exists. In the original drawing an excluded
road's tooltip says **Not part of your intersection**. Never show the raw SUMO
junction word `priority` to the operator: use
**Unregulated — no signal or officer**, **Signalized — traffic lights**, or
**Give-way rules — no signal (map default)**.

## No turn bans

Turn banning is not offered in the road editor. The rotation holds one
direction at a time and allows every turn from it; a ban would contradict the
printed plan. The backend op remains part of the API for stored projects, but
no screen stages it.
