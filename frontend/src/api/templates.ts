/**
 * The two downloadable CSV templates of Task 4.5. The file CONTENT is built in
 * JS (one header + one example row each) and handed to the browser as a Blob
 * object URL — no static files to keep in sync with the parser.
 *
 * "Rich format" is the full AGENTS.md §7 schema; "simple totals" is the
 * realistic upload when a client only counted vehicles per time bin, and the
 * UI must say so because the backend fills the missing dimensions with LABELED
 * assumptions.
 */

import { templateFull, templateSimple } from '../lib/demandView'

export interface CsvTemplate {
  id: 'full' | 'simple'
  /** Suggested download filename (`<a download>`). */
  filename: string
  label: string
  hint: string
  /** The exact file bytes; pinned by `demandView.test.ts`. */
  content: string
}

export const CSV_TEMPLATES: readonly CsvTemplate[] = [
  {
    id: 'full',
    filename: 'counts_template_full.csv',
    label: 'Rich format (full)',
    hint:
      'one row per approach, turn, time bin and vehicle class — ' +
      'intersection_id,approach,turn,time_start,time_end,vehicle_class,count',
    content: templateFull(),
  },
  {
    id: 'simple',
    filename: 'counts_template_simple.csv',
    label: 'Simple totals — the realistic case',
    hint:
      'time_start,time_end,count only; the missing approach/turn/class ' +
      'dimensions are filled with assumptions that are labeled in the UI',
    content: templateSimple(),
  },
]

/** A downloadable object URL for a template; the caller revokes it. */
export function templateObjectUrl(content: string): string {
  return URL.createObjectURL(
    new Blob([content], { type: 'text/csv;charset=utf-8' }),
  )
}
