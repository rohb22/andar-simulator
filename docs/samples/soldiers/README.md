# Soldiers junction — sample counts for manual testing

These files exercise the whole operator path on the existing **soldiers**
project (`p_6a208a1f`) or on a new project with the same street setup.

The street names must match the saved arms:

| Saved name | Role in the sample |
|---|---|
| `northbound` | entering and exiting |
| `southbound` | entering and exiting |
| `soldiers` | entering and exiting |

One road in the saved curation is excluded (`1025030925#0`). That is why the
valid counted movements at this T-junction are:

| Approach | Allowed counted turns |
|---|---|
| `northbound` | `T`, `L` |
| `southbound` | `T`, `R` |
| `soldiers` | `L`, `R` |

A rich-format row with any other turn is correctly rejected.

## Files

| File | What it tests | What to expect |
|---|---|---|
| `soldiers_counts_simple_all_periods.csv` | The normal field case: one total per street per bin, all four periods. | All periods **complete**. AM 1,380 · Midday 1,290 · PM 1,800 · Night 593 (total 5,063). |
| `soldiers_counts_full_all_periods.csv` | Rich format, turn by turn, all periods. | All periods **complete**, total 5,063, badged **Rich format (full)**. |
| `soldiers_counts_full_am_classes.csv` | Rich format with `car`, `motorcycle`, `jeepney`, `truck`. | AM **complete**, 1,380 vehicles; other periods **no_data**. |
| `soldiers_counts_light_am.csv` | Very light AM traffic. | AM **complete**, 70 vehicles. A rotation is probably **not recommended** here; record the actual verdict. |
| `soldiers_counts_heavy_am.csv` | AM traffic far above capacity (4,200 veh/h per approach). | AM **complete**, 25,200 vehicles. Expect the **red “cannot run one direction at a time”** result naming the overloaded streets. |
| `soldiers_counts_vph_am.csv` | The **vehicles per hour** unit selector. | Choose **vehicles per hour (converted)** before uploading: AM 3,600 vehicles (1,200 per approach), 120/120 min. If uploaded as vehicles, the same file reads 7,200. |
| `soldiers_counts_invalid.csv` | The red row-error table. | At least three errors: negative count, non-numeric count, invalid end time. Nothing is overwritten. |
| `soldiers_counts_unknown_approach.csv` | An approach that is not a kept arm. | Rejected with a message listing the valid arms; the mapping panel opens. |
| `soldiers_counts_full_bad_movement.csv` | A turn that does not exist at this junction. | Rejected: `northbound` has no `R` movement. |

## Manual test checklist

### 0. Start

Two terminals:

```powershell
cd C:\Users\rohb\Desktop\andar-simulator
.venv\Scripts\python.exe -m uvicorn app.main:app --app-dir backend --port 8020
```

```powershell
cd C:\Users\rohb\Desktop\andar-simulator\frontend
npm run dev
```

Hard-refresh the frontend.

### 1. Map and curation

1. Open the **soldiers** project (or create a new one and name the arms exactly as above).
2. In **Step 1**, confirm only the kept streets are drawn and labelled `northbound`, `southbound`, `soldiers`.
3. Pan far away, then click **Focus on intersection**. The map must return to the crossing.
4. Click **Show original drawing**. The full imported map returns; excluded roads say **Not part of your intersection** on hover.
5. Hover a kept road. The tooltip must use the saved name, not “(unnamed edge)”.
6. Click **Show only my intersection** to return.
7. Change a street name or role, save, and confirm the drawing updates immediately.

### 2. Simple counts, all periods

1. Go to **Step 2**.
2. Upload `soldiers_counts_simple_all_periods.csv`.
3. Confirm the period table:
   - AM: complete, 1,380, 120 of 120 min
   - Midday: complete, 1,290, 180 of 180 min
   - PM: complete, 1,800, 120 of 120 min
   - Night: complete, 593, 480 of 480 min
4. Confirm the old **Assumptions applied** block is gone.
5. Go to **Step 3**. It lists all four periods and analyzes every one with complete counts in a single job. Click **Find a better plan for every period** once.
6. In the results, read the verdict and **Compared with:** line for each of the four periods.
7. Open **Step 4** and print one rotation. Check the clock times and the `Recommendation:` line.

### 3. Rich format

1. Back in **Step 2**, upload `soldiers_counts_full_all_periods.csv`.
2. Confirm the badge is **Rich format (full)** and all four periods are complete with total 5,063.
3. Run the analysis once and confirm the result uses the turn-level counts for all four periods.
4. Upload `soldiers_counts_full_am_classes.csv`, confirm AM = 1,380, and run the analysis. Only AM has data, so the other periods appear as not analyzed; the AM result uses the four vehicle classes.

### 4. Light and heavy traffic

1. Upload `soldiers_counts_light_am.csv` and run the analysis. The AM plan still shows a rotation; there must be no “Not recommended” or “current control” wording.
2. Upload `soldiers_counts_heavy_am.csv` and run the analysis. AM must show **No rotation can be produced for this period** and no rotation table.
3. Upload `soldiers_counts_simple_all_periods.csv` again before finishing, so the project is left in the normal state.

### 5. Plan output and printing

With the simple all-period file loaded, run the analysis and open **Step 4**:

1. All analyzed periods appear, each with its own rotation.
2. There is no “Not recommended”, “Compared with”, “Why”, “Optimal for these counts”, or “current control” text.
3. Click **Print or save as PDF**.
4. Check the print preview: a cover page with the project name, minimum hold, maximum cycle, fixed-cycle setting, period summary and road schematic; then one period per page with a plain step / action / hold / clock table and the repeat line.

### 6. Counts unit

1. Upload `soldiers_counts_vph_am.csv` **with the unit set to “vehicles per hour (converted)”**.
2. Confirm AM shows 3,600 vehicles and 120 of 120 min covered.
3. Re-upload the same file with the unit left on **vehicles per time bin** and confirm it reads 7,200. That proves the selector is working.
4. Re-upload the simple all-period file to restore the project.

### 7. Rejections

1. Upload `soldiers_counts_invalid.csv`. Confirm the red table lists the exact bad rows and that the stored demand is unchanged.
2. Upload `soldiers_counts_unknown_approach.csv`. Confirm it is rejected and names the valid arms.
3. Upload `soldiers_counts_full_bad_movement.csv`. Confirm the `northbound` `R` movement is refused.

### 8. Templates and offline

1. In **Step 2**, download both spreadsheet templates. They must download normally.
2. Set DevTools → Network → **Offline** and download one again. It must still work.
3. Optionally stop the backend and reload the frontend. The app should show demo mode, not a blank page.

## Expected period totals

| Period | Window | Northbound | Southbound | Soldiers | Total |
|---|---|---|---|---|---:|---:|
| AM Peak | 07:00–09:00 | 500 | 480 | 400 | 1,380 |
| Midday | 11:00–14:00 | 450 | 480 | 360 | 1,290 |
| PM Peak | 17:00–19:00 | 640 | 640 | 520 | 1,800 |
| Night | 22:00–06:00 | 242 | 202 | 149 | 593 |

Grand total: **5,063 vehicles**.
