/**
 * Placeholder shell — Task 4.2 replaces it with the router, project list and
 * create page. Nothing here calls the API yet, so the app renders without a
 * backend (AGENTS.md §11: never a blank screen).
 */
function App() {
  const apiUrl = import.meta.env.VITE_API_URL as string | undefined

  return (
    <main>
      <h1>ANDAR Simulator</h1>
      <p>Traffic simulator and scheme recommender for Philippine intersections.</p>
      <p>
        API base URL:{' '}
        <code>{apiUrl ?? '(VITE_API_URL unset — copy .env.example to .env)'}</code>
      </p>
      <p>
        <strong>All results are simulated estimates — validate in the field.</strong>
      </p>
      <p>UI arrives in Task 4.2 (router, project list, create).</p>
    </main>
  )
}

export default App
