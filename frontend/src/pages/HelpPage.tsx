/**
 * Help (/help): short, task-focused answers for the five things users ask
 * about while planning one intersection. Plain product language, no backend or
 * mapping jargon. Reached from the main navigation and the footer, and from
 * the create page when a map fetch fails.
 */

import { Link } from 'react-router-dom'

export default function HelpPage() {
  return (
    <section className="help-page">
      <p className="back-link">
        <Link to="/">← Back to projects</Link>
      </p>
      <span className="eyebrow">Help</span>
      <h1>How to use ANDAR</h1>
      <p className="page-intro">
        Short answers to the questions that come up while preparing one
        intersection.
      </p>

      <section className="card help-section">
        <h2>Getting the map data</h2>
        <p>There are two ways to bring in the road layout. Both create the same project.</p>

        <h3>Draw the area on the map</h3>
        <p>
          This works while the computer has internet, because the roads are
          fetched from OpenStreetMap. Click two opposite corners around the
          intersection. Keep the box tight: one intersection only.
        </p>

        <h3>Export the file yourself</h3>
        <p>
          Open <strong>openstreetmap.org</strong>, zoom to the intersection,
          then click <strong>Share</strong> → <strong>Download</strong>.
          In JOSM: <strong>File</strong> → <strong>Download from OSM</strong>,
          choose one intersection, then <strong>File</strong> →{' '}
          <strong>Save As</strong> and save a <code>.osm</code> file. When you
          create the project, choose <strong>Upload an OSM file</strong>.
        </p>
        <p>
          If the map fetch fails (no connection or a busy map server), use the
          file route. It always works.
        </p>
      </section>

      <section className="card help-section">
        <h2>Naming streets and removing junk</h2>
        <p>
          In Step 1, click the junction dot(s) that make up the crossing. Long
          or split intersections need more than one dot.
        </p>
        <p>
          Name each street the way an enforcer would say it, for example{' '}
          <em>National Avenue</em>. Set the direction and role to{' '}
          <strong>Two-way</strong>, <strong>Entering only</strong> or{' '}
          <strong>Exiting only</strong>.
        </p>
        <p>
          Tick <strong>Exclude</strong> for driveways, service roads, alleys
          and other roads that are not part of the junction. Only kept streets
          get phases, so the plan matches what enforcers see on site.
        </p>
        <p>
          After you save, the map draws only the streets you kept, with their
          names. If a road is missing, press <strong>Show original drawing</strong>
          to see every road in the imported area and add it back.
        </p>
      </section>

      <section className="card help-section">
        <h2>Counts files</h2>
        <p>
          Step 2 offers two spreadsheet templates under{' '}
          <strong>Need a spreadsheet template?</strong>
        </p>
        <ul>
          <li>
            <strong>Simple totals</strong> — <code>time_start,time_end,count</code>.
            You may add an <code>approach</code> column with your street names.
          </li>
          <li>
            <strong>Rich format</strong> — one row per approach, turn, vehicle
            class and time bin:{' '}
            <code>
              intersection_id,approach,turn,time_start,time_end,vehicle_class,count
            </code>
            .
          </li>
        </ul>
        <p>
          Use one row per time bin, with 24-hour times such as{' '}
          <code>07:00</code> or <code>17:30</code>. The count is the number of
          vehicles seen in that bin.
        </p>
        <p>
          Gaps are fine — leave out the periods you did not count. Empty
          periods show <strong>No counts yet</strong> and are never filled in
          silently.
        </p>
        <p>
          The templates are created in this browser, so downloading one needs
          no internet connection.
        </p>
      </section>

      <section className="card help-section">
        <h2>Reading the results</h2>
        <ul>
          <li>
            <strong>Green — Recommended.</strong> The rotation is better than
            the current control. The note says “Use this rotation.”
          </li>
          <li>
            <strong>Amber — Not recommended.</strong> The rotation would be
            worse at these volumes, so keep the current arrangement.
          </li>
          <li>
            <strong>Red — Cannot run one direction at a time.</strong> The
            junction is over capacity for this control rule, and the note names
            the street that overloads.
          </li>
          <li>
            <strong>No counts yet.</strong> Upload counts for that window
            before expecting a plan.
          </li>
        </ul>
        <p>
          Every result also says <strong>Compared with:</strong> — normally the
          junction with no signal or officer, or the signal program that came
          with the map, or the current timing you entered. That line tells you
          what “current” meant for the verdict.
        </p>
        <p>
          The match check compares the simulation with the counts you uploaded.
          On the GEH scale, most comparisons below 5 mean the simulation is
          close to what you counted.
        </p>
        <p>
          Values marked <strong>assumed</strong> are estimates the tool filled
          in because the upload did not include that detail. Editable ones can
          be changed in the Counts step.
        </p>
      </section>

      <section className="card help-section">
        <h2>Printing</h2>
        <p>
          In Step 4, choose <strong>View plan</strong>, then{' '}
          <strong>Print or save as PDF</strong>. Each period fits on its own
          page. Use a timer and follow the rows from top to bottom.
        </p>
      </section>

      <p className="muted">
        Still unsure? <Link to="/">Open a project</Link> or read the notes next
        to the field you are filling in.
      </p>
    </section>
  )
}
