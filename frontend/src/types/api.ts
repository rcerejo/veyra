export interface Health {
  status: 'ok' | 'degraded'
  database: { connected: boolean; name: string }
  ollama: { available: boolean; model: string }
}

export interface DatabaseInfo {
  name: string
  size_bytes: number
  active: boolean
}

export interface CombinedSource { name: string; alias: string }
export interface CombinedRelationship {
  child_source: string; child_table: string; child_columns: string[]
  parent_source: string; parent_table: string; parent_columns: string[]
}
export interface CombineRequest { name: string; sources: CombinedSource[]; relationships: CombinedRelationship[] }
export interface SourceSchema { name: string; tables: (SchemaTable & { unique_keys: string[][] })[]; ignored_objects: string[]; note: string }
export interface SnapshotProvenance {
  version: number; mode: 'combined_snapshot'; name: string; created_utc: string; dataset_sha256: string
  sources: { alias: string; name: string; snapshot_sha256: string; captured_utc: string; ignored_objects: string[] }[]
  table_mapping: { source: string; table: string; combined_table: string }[]
  relationships: CombinedRelationship[]; row_counts: Record<string, number>; limitations: string[]
}
export interface CombinedDatabase { database: DatabaseInfo; provenance: SnapshotProvenance; provenance_sha256: string }

export interface SchemaColumn {
  name: string
  data_type: string
  nullable: boolean
  primary_key: boolean
}

export interface SchemaTable {
  name: string
  columns: SchemaColumn[]
  foreign_keys: { column: string; target_table: string; target_column: string | null; constraint_id?: number; sequence?: number }[]
  sample_values: Record<string, unknown[]>
}

export interface SchemaResponse { tables: SchemaTable[] }

export interface PlanField { table: string; column: string }
export interface CompositionalPlan {
  version: 1
  entity: string
  measure: { function: 'count' | 'sum' | 'average' | 'max' | 'min'; field: PlanField | null; distinct: boolean } | null
  filters: { field: PlanField; operator: string; value: string | number | null }[]
  groupings: { field: PlanField; grain: 'day' | 'week' | 'month' | 'year' | null }[]
  dates: { field: PlanField; start: string | null; end: string | null; start_inclusive?: boolean; end_inclusive?: boolean; normalized?: boolean; resolution?: string | null }[]
  joins: { left_table: string; right_table: string; equalities: [PlanField, PlanField][]; constraint_id: number }[]
  existence?: { entity: string; correlations: [PlanField, PlanField][]; joins: CompositionalPlan['joins']; filters: CompositionalPlan['filters']; negated: boolean; dates?: CompositionalPlan['dates']; timestamps?: { left: PlanField; right: PlanField; operator: string; null_policy: 'exclude_missing_anchors' }[] }[]
  activity?: { source: string; identity: PlanField; entity_table: string; definition: string; timezone: 'UTC' } | null
  distinct: boolean
  ranking: { field: PlanField | null; descending: boolean }[]
  limit: number
  requested_operations: string[]
  unresolved_operations: string[]
}

export interface QueryResult {
  question: string
  plan: { intent: string; metric: string | null; dimensions: string[]; filters: Record<string, string | number | boolean>; time_range: string | null; relevant_tables: string[]; composition?: CompositionalPlan | null; analysis?: unknown }
  sql: string
  columns: string[]
  rows: Record<string, unknown>[]
  metadata: { source: 'deterministic' | 'semantic' | 'ollama'; duration_ms: number; row_count: number; truncated: boolean; model: string | null; correction_attempts: number }
  explanation: string
  interpretations: Interpretation[]
  labels: Record<string, string>
  filters_applied: string[]
  answer: string | null
  /** How the question was read, and what in it the query does not show. */
  reading: { text: string; doubts: string[] } | null
  definitions: { id: string; name: string; description: string }[]
  scope: string[]
  conversation: Conversation | null
  continued: boolean
}

/** The plan of an answer, sent back unchanged with a follow-up question. */
export interface Conversation { database: string; fingerprint: string; analysis: unknown }

export interface MetricContract {
  id: string; name: string; also_called?: string[]; description?: string; kind: string; table?: string | null; column?: string | null; date?: string | null
  only?: { table: string; column: string; keep?: 'only' | 'except'; values: (string | number | null)[] }[]
  of?: string | null; by?: string | null; minus?: string | null; days?: number | null; first?: boolean; pick?: string; since?: boolean; start?: string | null; summary?: string
}
export interface DimensionContract { name: string; also_called?: string[]; columns: string[] }
export interface SegmentContract { name: string; also_called?: string[]; dimension: string; values: string[] }

export interface SavedQuestion { id: string; title: string; question: string }
export interface ImportResult { database: DatabaseInfo; notes: string[] }

export interface Interpretation { phrase: string; meaning: string; source: 'workspace' | 'built_in' | 'model' }
export interface ContextTerm { phrase: string; table: string; column: string | null; value: string | null }
export interface ContextNote { table: string; column: string | null; text: string }
export interface TableMapping { role: string; table: string; columns: Record<string, string>; filters: RowFilter[] }
export interface RowFilter { column: string; keep: 'only' | 'except'; values: (string | null)[] }
export interface DashboardRole { role: string; label: string; used_for: string; status: 'found' | 'mapped' | 'missing'; suggestion: { table: string; columns: Record<string, string> } | null; fields: { name: string; label: string; required: boolean; used_for: string }[] }
export interface DatasetContext { mappings: TableMapping[]; roles: DashboardRole[]; database: string; fingerprint: string; version: number; stale: boolean; terms: ContextTerm[]; notes: ContextNote[]; dates: { table: string; column: string }[]; date_choices: { table: string; columns: string[] }[]; database_notes: ContextNote[]; review: { table: string; column: string; reason: string }[]; metrics: MetricContract[]; dimensions: DimensionContract[]; segments: SegmentContract[] }

export interface Clarification {
  status: 'clarification_required'
  question: string
  message: string
  suggestions: string[]
  interpretations: Interpretation[]
  unknown_words: string[]
  kind: 'unclear' | 'unsupported'
  conversation: Conversation | null
  page: string | null
}

export interface ActivityPoint { period: string; active_users: number }

export interface ActivityMetrics {
  start: string
  end: string
  data_start: string
  data_through: string
  timezone: string
  daily: ActivityPoint[]
  weekly: ActivityPoint[]
  monthly: ActivityPoint[]
  summary: {
    latest_dau: number
    latest_wau: number
    latest_mau: number
    dau_mau_ratio: number | null
    sessions_per_user: number | null
    average_session_duration_seconds: number | null
  }
}

export interface MetricDefinition {
  key: string
  name: string
  description: string
  formula: string
  required_fields: string[]
}

