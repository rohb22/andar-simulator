/**
 * The app header and footer, kept out of `App.tsx` so the Help link can be
 * rendered in a test without loading the map pages (Leaflet needs a browser).
 *
 * The header carries the main navigation (Projects / Help / New project) and
 * the footer repeats the Help link next to the simulated-estimates reminder.
 */

import { Link, NavLink } from 'react-router-dom'

export function AppNav() {
  return (
    <header className="app-nav">
      <Link className="brand" to="/">
        <span className="brand-mark" aria-hidden="true">A</span>
        <span>
          <strong>ANDAR</strong>
          <small>Intersection planner</small>
        </span>
      </Link>
      <nav aria-label="Main navigation">
        <NavLink to="/" end>Projects</NavLink>
        <NavLink to="/help">Help</NavLink>
        <NavLink className="nav-create" to="/new">New project</NavLink>
      </nav>
    </header>
  )
}

export function AppFooter() {
  return (
    <footer className="app-footer">
      <p>
        ANDAR results are simulated estimates. Validate every change on site
        before implementation.
      </p>
      <p>
        <Link to="/help">Help</Link> — getting map data, adding counts, and
        using a plan.
      </p>
    </footer>
  )
}
