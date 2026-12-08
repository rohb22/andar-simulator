/**
 * The two downloadable CSV templates of Task 4.5. The file CONTENT is built in
 * JS (one header + one example row each) and downloaded as a Blob at click
 * time — no static files to keep in sync with the parser, and no network
 * request (the template works offline).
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

/**
 * Download one template as a CSV file.
 *
 * The Blob URL is created *at click time* and revoked after the browser has
 * started the download. It is never created during render: React StrictMode
 * mounts, cleans up and remounts effects in development, and a URL revoked by
 * that first cleanup makes `<a href>` point at nothing. Chrome then reports
 * "Failed — no internet connection" even though the file is generated locally
 * and no network request is involved.
 */
export function downloadTemplate(template: CsvTemplate): void {
  const blob = new Blob([template.content], {
    type: 'text/csv;charset=utf-8',
  })
  const url = URL.createObjectURL(blob)
  // Attach the anchor: a detached `<a download>` is ignored by some browsers.
  const anchor = document.createElement('a')
  anchor.href = url
  anchor.download = template.filename
  anchor.rel = 'noopener'
  anchor.style.display = 'none'
  document.body.appendChild(anchor)
  anchor.click()
  anchor.remove()
  // Revoking immediately can cancel the download in Safari/Firefox.
  window.setTimeout(() => URL.revokeObjectURL(url), 1000)
}
