import type { ActivityMetrics, Clarification, CombinedDatabase, CombineRequest, Conversation, DatabaseInfo, DatasetContext, Health, ImportResult, MetricDefinition, QueryResult, SavedQuestion, SchemaResponse, SnapshotProvenance, SourceSchema } from '../types/api'

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  let response: Response
  try { response = await fetch(path, init) }
  catch { throw new Error('Cannot reach VEYRA. Keep the launcher terminal open, check your connection, then try again.') }
  if (!response.ok) {
    const copy = response.status >= 500 ? response.clone?.() : undefined
    const body = await response.json().catch(() => null)
    // The page's own server answers with an empty error while the backend is not up.
    if (!body && copy && !(await copy.text())) throw new Error('Veyra is still starting, or its server has stopped. Wait a few seconds and try again. If it stays like this, check the launcher terminal.')
    const fallback = response.status >= 500 ? 'The server could not complete this request. Check the launcher terminal and try again.' : 'Invalid request. Check the selected sources and relationship fields, words or phrases, question length, or date inputs.'
    throw new Error(typeof body?.detail === 'string' && body.detail ? body.detail : fallback)
  }
  try { return await response.json() as T }
  catch { throw new Error('VEYRA returned an unreadable response. Check that the frontend is connected to the VEYRA backend, then retry.') }
}

export const api = {
  health: () => request<Health>('/api/health'),
  context: () => request<DatasetContext>('/api/context'),
  saveContext: ({ database, fingerprint, version, terms, notes, dates, mappings, metrics, dimensions, segments }: DatasetContext) => request<DatasetContext>('/api/context', {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ database, fingerprint, version, terms, notes, dates, mappings, metrics, dimensions, segments }),
  }),
  schema: () => request<SchemaResponse>('/api/schema'),
  activityMetrics: (start?: string, end?: string) => {
    const params = new URLSearchParams()
    if (start) params.set('start', start)
    if (end) params.set('end', end)
    const suffix = params.size ? `?${params}` : ''
    return request<ActivityMetrics>(`/api/metrics/activity${suffix}`)
  },
  dashboardFilters: () => request<{ filters: string[]; warnings: string[] }>('/api/metrics/filters'),
  columnValues: (table: string, column: string) => request<{ values: { value: string | null; rows: number }[]; too_many: boolean }>(`/api/values?${new URLSearchParams({ table, column })}`),
  eventNames: () => request<{ events: string[] }>('/api/metrics/events'),
  metricDefinitions: () => request<MetricDefinition[]>('/api/metrics/definitions'),
  databases: () => request<{ databases: DatabaseInfo[] }>('/api/databases'),
  sourceSchema: (name: string) => request<SourceSchema>(`/api/databases/schema?${new URLSearchParams({ name })}`),
  combineDatabases: (configuration: CombineRequest) => request<CombinedDatabase>('/api/databases/combine', {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(configuration),
  }),
  snapshotProvenance: (name: string) => request<{ provenance: SnapshotProvenance; provenance_sha256: string }>(`/api/databases/provenance?${new URLSearchParams({ name })}`),
  activateDatabase: (name: string) => request<DatabaseInfo>('/api/databases/activate', {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ name }),
  }),
  deleteDatabase: (name: string) => request<{ databases: DatabaseInfo[] }>('/api/databases/delete', {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ name }),
  }),
  // The body is the files one after another; the list says where each one ends.
  importFiles: (files: File[], replace?: string) => {
    const params = new URLSearchParams({ files: JSON.stringify(files.map(file => ({ name: file.name, size: file.size }))) })
    if (replace) params.set('replace', replace)
    return request<ImportResult>(`/api/databases/import?${params}`, { method: 'POST', headers: { 'Content-Type': 'application/octet-stream' }, body: new Blob(files) })
  },
  starters: () => request<{ questions: string[] }>('/api/questions/starters'),
  savedQuestions: () => request<{ questions: SavedQuestion[] }>('/api/saved'),
  saveQuestion: (question: string) => request<{ questions: SavedQuestion[] }>('/api/saved', {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ question }),
  }),
  removeQuestion: (id: string) => request<{ questions: SavedQuestion[] }>('/api/saved/delete', {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ id }),
  }),
  ask: (question: string, applyFilters = true, conversation: Conversation | null = null) => request<QueryResult | Clarification>('/api/query', {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ question, apply_filters: applyFilters, conversation }),
  }),
}

