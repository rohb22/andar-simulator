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

## Plan output: one plain rotation per period

The operator screens output the best rotation the tool can produce for each
period. They do **not** show verdict banners, “Not recommended”, “Compared
with”, “Why”, “current control”, or “keep the current arrangement” copy.

A feasible period (including a backend `keep_current` result) shows the
rotation, its expected average delay, the period window, the cycle, and the
clock interval of each move. A `not_feasible` period shows only a short
sentence that no rotation can serve the demand; no table is invented.

The plan is a field document: period heading, rotation table, clock times,
repeat line, and one simulated-estimate note. Print it through the browser’s
own dialog; `print.css` produces a plain black-and-white sheet with:

1. a **cover page** — document title, project name, preparation time, minimum
   hold, maximum cycle, fixed-cycle setting, a period summary table, and a
   black-and-white schematic of the saved road layout;
2. **one period per page** after it, with step / action / hold / clock table.

The cover schematic is built from the saved network geometry (`lib/planMap.ts`)
rather than a tile screenshot: tiles may not load offline, print in colour, and
carry attribution; a vector schematic is crisp, free, and uses the same kept
arms and street names as the plan.

## Simulation playback

In the installed desktop app (`127.0.0.1`/`localhost` only), each period card
has **Play simulation**. It opens the **native SUMO GUI** with the same flows,
network and best plan used by the analysis — real SUMO vehicle visuals, signals
and queue behaviour. The button is hidden on the cloud build and in print. The
older in-app canvas clip endpoint remains as an optional fallback/preview, but
the native window is the default because it is the real simulation view.

## Operator timing clamps (advanced timing option)

Under **Step 3 → Advanced timing option**, three ordinary labeled fields, in
this order and wording:

1. **Minimum hold (seconds)** — 7–40, default 10; helper "How long each
   direction is held. Raise it if local practice needs longer holds."
2. **Maximum cycle (seconds)** — 240, shown as the tool's limit (read-only).
3. **Fixed cycle (seconds)** — optional; blank lets ANDAR choose.

Never clamp a form value in the browser: an out-of-range hold or cycle is
refused with the backend's plain message.

The backend applies the minimum hold, maximum cycle and fixed cycle. The
operator sheet does not print constraint badges or a `Why:` sentence: it shows
only the resulting rotation and its expected delay. A stored result that
predates `constraints` still renders its rotation normally.

## Comparison baseline (API/diagnostics only)

The backend still records what it compared against (`baseline` in the optimize
request and result), because that is useful when auditing a run. The operator
UI does **not** show a “Compared with” line or a **Current arrangement** radio.
The tool outputs the best rotation it can; it does not ask the enforcer to
choose an alternative control model.

The request omits `baseline` by default, so the server applies its unregulated
comparison for diagnostics. Stored results without `baseline` render normally.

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
