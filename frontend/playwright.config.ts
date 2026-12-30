import { mkdtempSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { defineConfig } from '@playwright/test'

// Ports of their own and an empty workspace, so a running preview and its data are never touched.
const python = process.env.VEYRA_PYTHON ?? (process.platform === 'win32' ? '../.venv/Scripts/python.exe' : '../.venv/bin/python')
const workspace = process.env.VEYRA_E2E_DATA ??= mkdtempSync(join(tmpdir(), 'veyra-e2e-'))

export default defineConfig({
  testDir: './e2e',
  workers: 1,
  timeout: 60_000,
  use: { baseURL: 'http://127.0.0.1:5188' },
  webServer: [
    { command: `${python} ../scripts/generate_dataset.py --output "${join(workspace, 'veyra.db')}" && ${python} -m uvicorn app.main:app --app-dir ../backend --port 8188 --log-level warning`,
      url: 'http://127.0.0.1:8188/livez', timeout: 120_000,
      stderr: 'ignore',
      env: { VEYRA_DATABASE_PATH: join(workspace, 'veyra.db'), VEYRA_CORS_ORIGINS: '["http://127.0.0.1:5188"]', VEYRA_OLLAMA_URL: 'http://127.0.0.1:9' } },
    { command: 'pnpm exec vite --host 127.0.0.1 --port 5188 --strictPort', url: 'http://127.0.0.1:5188', env: { VEYRA_API: 'http://127.0.0.1:8188' } },
  ],
})
