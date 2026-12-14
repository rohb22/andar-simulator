/**
 * Build the frontend for the local desktop launcher.
 *
 * The local backend serves the build and the API from the same origin, so the
 * API base must be the empty string (relative fetch). `.env.local` overrides the
 * normal `.env`; it is written for this build and removed afterwards so a later
 * cloud/field build cannot accidentally inherit the local setting.
 */
import { execFileSync } from 'node:child_process'
import { existsSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const root = resolve(dirname(fileURLToPath(import.meta.url)), '..')
const envLocal = resolve(root, '.env.local')
const original = existsSync(envLocal) ? readFileSync(envLocal, 'utf8') : null

try {
  writeFileSync(envLocal, 'VITE_API_URL=\n', 'utf8')
  execFileSync('npm', ['run', 'build'], { cwd: root, stdio: 'inherit', shell: true })
} finally {
  if (original === null) {
    rmSync(envLocal, { force: true })
  } else {
    writeFileSync(envLocal, original, 'utf8')
  }
}
