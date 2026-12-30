import { describe, expect, it, vi } from 'vitest'
import { renderToStaticMarkup } from 'react-dom/server'
import { GettingStarted } from './GettingStarted'
import { SettingsPage } from '../pages/SettingsPage'
import { ResultTable } from './ResultTable'
import { WorkspaceBoundary } from './WorkspaceBoundary'
import { recentQuestions, rememberQuestion, uploadProblem } from '../services/onboarding'
import { chartFor } from '../services/results'
import type { QueryResult } from '../types/api'

describe('local preview onboarding', () => {
  it('explains schema limits and offers real destinations', () => {
    const html = renderToStaticMarkup(<GettingStarted onNavigate={() => {}}/>)
    expect(html).toContain('Connect your data')
    expect(html).toContain('Review schema')
    expect(html).toContain('compatible product tables')
    expect(html).toContain('not inferred automatically')
  })
  it('shows local retention, model endpoint and import guidance', () => {
    const html = renderToStaticMarkup(<SettingsPage onDatabaseChanged={() => {}}/>)
    expect(html).toContain('Import checklist')
    expect(html).toContain('WAL')
    expect(html).toContain('configured Ollama endpoint')
    expect(html).toContain('remain on disk')
    expect(html).toContain('static snapshot')
  })
  it('distinguishes empty results from connection failures', () => {
    const html = renderToStaticMarkup(<ResultTable columns={['id']} rows={[]}/>)
    expect(html).toContain('No rows matched')
    expect(html).toContain('not a connection error')
  })
  it('renders healthy content through the recovery boundary', () => {
    expect(renderToStaticMarkup(<WorkspaceBoundary><p>Workspace</p></WorkspaceBoundary>)).toContain('Workspace')
  })
  it('offers recovery without claiming a failed action was rolled back', () => {
    const boundary = new WorkspaceBoundary({ children: <p>Workspace</p> })
    boundary.state = WorkspaceBoundary.getDerivedStateFromError()
    const html = renderToStaticMarkup(boundary.render())
    expect(html).toContain('Reload app')
    expect(html).toContain('check Settings before retrying')
    expect(html).not.toContain('has not been changed')
  })
  it.each(['data.db', 'data.SQLITE', 'data.sqlite3', 'data.csv', 'Report.XLSX'])('accepts supported file %s', name => {
    expect(uploadProblem([{ name, size: 100 * 1024 * 1024 }])).toBeNull()
  })
  it('rejects invalid, empty, mixed and oversized inputs before upload', () => {
    expect(uploadProblem([{ name: 'data.pdf', size: 123 }])).toContain('cannot be read')
    expect(uploadProblem([{ name: 'data.db', size: 0 }])).toContain('empty')
    expect(uploadProblem([{ name: 'data.db', size: 9 }, { name: 'a.csv', size: 9 }])).toContain('on its own')
    expect(uploadProblem([{ name: 'a.csv', size: 60 * 1024 * 1024 }, { name: 'b.csv', size: 60 * 1024 * 1024 }])).toContain('100 MB')
    expect(uploadProblem([{ name: 'a.csv', size: 9 }, { name: 'b.csv', size: 9 }])).toBeNull()
  })
  it('keeps recent questions apart for each database, newest first', () => {
    const store = new Map<string, string>()
    vi.stubGlobal('localStorage', { getItem: (key: string) => store.get(key) ?? null, setItem: (key: string, value: string) => store.set(key, value) })
    rememberQuestion('a.db', 'one'); rememberQuestion('a.db', 'two'); rememberQuestion('a.db', 'ONE'); rememberQuestion('b.db', 'three')
    expect(recentQuestions('a.db')).toEqual(['ONE', 'two'])
    expect(recentQuestions('b.db')).toEqual(['three'])
    store.set('veyra-recent', 'not json')
    expect(recentQuestions('a.db')).toEqual([])
    vi.unstubAllGlobals()
  })
  it('charts one measure, and never the IDs of listed rows', () => {
    const base = { question: 'q', plan: { composition: { measure: { function: 'sum' } } }, labels: { sum_x: 'Total x' }, columns: ['dimension', 'sum_x'], rows: [{ dimension: '2026-01', sum_x: 1 }, { dimension: '2026-02', sum_x: 2 }] } as unknown as QueryResult
    expect(chartFor(base)?.series[0]).toMatchObject({ type: 'line', name: 'Total x', data: [1, 2] })
    expect(chartFor({ ...base, rows: [{ dimension: 'US', sum_x: 1 }, { dimension: null, sum_x: 2 }] })?.series[0].type).toBe('bar')
    expect(chartFor({ ...base, plan: { composition: { measure: null } } } as unknown as QueryResult)).toBeNull()
  })
  it('charts a defined measure beside the period it is compared with, and names bars by their groups only', () => {
    const base = { question: 'q', labels: {}, plan: { analysis: { metrics: ['net'], compare: { label: 'May 2026' }, window: { label: 'June 2026' } } }, columns: ['name', 'id', 'net', 'net_before', 'change'], rows: [{ name: 'A', id: 1, net: 5, net_before: 4, change: 1 }, { name: 'B', id: 2, net: 6, net_before: 9, change: -3 }] } as unknown as QueryResult
    expect(chartFor(base)).toMatchObject({ xAxis: { data: ['A', 'B'] }, series: [{ name: 'June 2026', data: [5, 6] }, { name: 'May 2026', data: [4, 9] }] })
    expect(chartFor({ ...base, rows: base.rows.map(row => ({ ...row, name: 'A' })) })?.xAxis.data).toEqual(['A · 1', 'A · 2'])
    expect(chartFor({ ...base, columns: ['net', 'net_before'] })).toBeNull()
  })
})
