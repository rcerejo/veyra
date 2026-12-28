import type { QueryResult } from '../types/api'

/** A readable heading for a result column. */
export function heading(column: string, labels: Record<string, string> = {}) {
  const text = labels[column] ?? column.replaceAll('_', ' ')
  return text.charAt(0).toUpperCase() + text.slice(1)
}

const DATED = /^\d{4}(-\d{2}){0,2}$/
export const format = (value: unknown) => typeof value === 'number' ? new Intl.NumberFormat(undefined, { maximumFractionDigits: 2 }).format(value) : String(value ?? '—')

/** What to draw for a result: nothing, unless there is one measure to compare across rows. */
export function chartFor(result: QueryResult) {
  if (result.rows.length < 2 || result.columns.length < 2) return null
  const composition = result.plan.composition
  if (composition && !composition.measure) return null // Rows of a table: a second column is often an ID, not a measure.
  const numeric = result.columns.filter(column => result.rows.some(row => typeof row[column] === 'number') && result.rows.every(row => row[column] == null || typeof row[column] === 'number'))
  // A combined answer lists its amount first; a grouped one has a single measure last.
  const measure = result.columns.includes('amount') ? 'amount' : result.columns[result.columns.length - 1]
  if (!numeric.includes(measure)) return null
  const dimensions = result.columns.slice(0, result.columns.indexOf(measure))
  if (dimensions.length === 0) return null
  const names = result.rows.map(row => dimensions.map(name => String(row[name] ?? 'None')).join(' · '))
  const overTime = dimensions.length === 1 && names.every(name => DATED.test(name))
  return { backgroundColor: 'transparent', grid: { left: 12, right: 16, top: 16, bottom: 12, containLabel: true },
    xAxis: { type: 'category', data: names, axisLabel: { color: '#94a3b8', rotate: names.length > 10 ? 35 : 0 }, axisLine: { lineStyle: { color: '#334155' } } },
    yAxis: { type: 'value', axisLabel: { color: '#94a3b8' }, splitLine: { lineStyle: { color: '#ffffff0b' } } },
    tooltip: { trigger: 'axis', valueFormatter: format },
    series: [{ name: heading(measure, result.labels), type: overTime ? 'line' : 'bar', showSymbol: names.length < 40, data: result.rows.map(row => row[measure]), itemStyle: { color: '#8EA8FF', borderRadius: overTime ? 0 : [5, 5, 0, 0] } }] }
}
