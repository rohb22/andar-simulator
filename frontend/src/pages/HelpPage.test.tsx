import { MemoryRouter } from 'react-router-dom'
import { renderToStaticMarkup } from 'react-dom/server'
import { expect, it } from 'vitest'

import HelpPage from './HelpPage'

// The five tasks the Help page must cover, written out by hand.
const SECTION_TITLES = [
  'Getting the map data',
  'Naming streets and removing junk',
  'Counts files',
  'Reading the results',
  'Printing',
]

it('renders the five help section titles', () => {
  const html = renderToStaticMarkup(
    <MemoryRouter>
      <HelpPage />
    </MemoryRouter>,
  )

  for (const title of SECTION_TITLES) {
    expect(html).toContain(`<h2>${title}</h2>`)
  }
  expect(html.match(/<h2>/g) ?? []).toHaveLength(SECTION_TITLES.length)
})
