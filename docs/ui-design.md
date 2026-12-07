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
  field"**; assumptions are badges prefixed **ASSUMED**; demo data says
  **READ-ONLY**; validation shows its status *and level*.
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
