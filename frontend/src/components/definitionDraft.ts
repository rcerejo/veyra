import type { DatasetContext, MetricContract, SchemaTable } from '../types/api'

export interface Draft { name: string; calculation: 'count' | 'sum' | 'average' | 'count_distinct'; table: string; column: string; date: string; called: string; skipColumn: string; skipValues: string }
export const emptyDraft: Draft = { name: '', calculation: 'sum', table: '', column: '', date: '', called: '', skipColumn: '', skipValues: '' }
export const CALCULATIONS = { sum: 'Add up', average: 'Average of', count: 'Count rows', count_distinct: 'Count different' } as const
const list = (text: string) => text.split(',').map(part => part.trim()).filter(Boolean)

/** The definition a filled-in form describes, or null while something is missing. The server checks it against the data. */
export function buildMetric(draft: Draft, tables: SchemaTable[], taken: string[]): MetricContract | null {
  const name = draft.name.trim()
  if (name.length < 2 || !tables.some(table => table.name === draft.table) || draft.calculation !== 'count' && !draft.column || Boolean(draft.skipColumn) !== list(draft.skipValues).length > 0) return null
  const base = name.toLowerCase().replace(/[^a-z0-9]+/g, '_').replace(/^_|_$/g, '') || 'metric'
  let id = base
  for (let n = 2; taken.includes(id); n++) id = `${base}_${n}`
  const metric: MetricContract = { id, name, kind: draft.calculation, table: draft.table, also_called: list(draft.called) }
  if (draft.calculation !== 'count') metric.column = draft.column
  if (draft.date) metric.date = draft.date
  if (draft.skipColumn) metric.only = [{ table: draft.table, column: draft.skipColumn, keep: 'except', values: list(draft.skipValues) }]
  metric.description = describeMetric(metric, [])
  return metric
}

/** How a metric is worked out, in words. */
export function describeMetric(metric: MetricContract, all: MetricContract[]): string {
  const named = (id?: string | null) => all.find(item => item.id === id)?.name.toLowerCase() ?? id ?? ''
  const place = `${metric.table}.${metric.column}`
  const text = metric.kind === 'ratio' ? `${named(metric.of)} divided by ${named(metric.by)}` : metric.kind === 'difference' ? `${named(metric.of)} less ${named(metric.minus)}`
    : metric.kind === 'count' ? `rows of ${metric.table}` : metric.kind === 'count_distinct' ? `different ${place}` : metric.kind === 'sum' ? `${place} added up`
    : metric.kind === 'returning' ? `share of ${place} that come back within ${metric.days} days` : metric.kind === 'repeat' ? `share of ${place} with more than one row`
    : metric.kind === 'elapsed' ? `${metric.summary ?? 'average'} days from ${metric.date} to ${!metric.first ? '' : metric.pick === 'next' ? 'the next ' : `the ${metric.pick ?? 'first'} `}${place}` : `${metric.kind} of ${place}`
  const rules = (metric.only ?? []).map(rule => `${rule.keep === 'except' ? 'without' : 'only'} ${rule.column} = ${rule.values.map(value => value ?? 'empty').join(' or ')}`)
  const sentence = [text, ...rules].join(', ') + (metric.date && metric.kind !== 'elapsed' ? `, dated by ${metric.date}` : '') + '.'
  return sentence[0].toUpperCase() + sentence.slice(1)
}

/** Definitions from a file, in place of the ones there now. Anything unexpected in the file is refused. */
export function readDefinitions(text: string, context: DatasetContext): DatasetContext {
  let found: unknown
  try { found = JSON.parse(text) } catch { throw new Error('This file is not valid JSON.') }
  if (typeof found !== 'object' || found === null || Array.isArray(found)) throw new Error('This file should hold "metrics", "dimensions" and "segments".')
  const { metrics = [], dimensions = [], segments = [] } = found as Partial<Pick<DatasetContext, 'metrics' | 'dimensions' | 'segments'>>
  if (![metrics, dimensions, segments].every(Array.isArray) || metrics.length + dimensions.length + segments.length === 0) throw new Error('This file should hold "metrics", "dimensions" and "segments".')
  return { ...context, metrics, dimensions, segments }
}
