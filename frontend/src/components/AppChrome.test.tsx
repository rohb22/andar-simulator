import { MemoryRouter } from 'react-router-dom'
import { renderToStaticMarkup } from 'react-dom/server'
import { expect, it } from 'vitest'

import { AppFooter, AppNav } from './AppChrome'

it('links Help from the main navigation and the footer', () => {
  const nav = renderToStaticMarkup(
    <MemoryRouter>
      <AppNav />
    </MemoryRouter>,
  )
  const footer = renderToStaticMarkup(
    <MemoryRouter>
      <AppFooter />
    </MemoryRouter>,
  )

  expect(nav).toContain('href="/help"')
  expect(nav).toContain('>Help</a>')
  expect(footer).toContain('href="/help"')
  expect(footer).toContain('>Help</a>')
})

it('never drops the simulated-estimates footer reminder', () => {
  const footer = renderToStaticMarkup(
    <MemoryRouter>
      <AppFooter />
    </MemoryRouter>,
  )

  expect(footer).toContain('simulated estimates')
  expect(footer).toContain('Validate every change on site')
})
