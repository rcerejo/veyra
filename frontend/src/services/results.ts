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
  if (result.plan.analysis) return definedChart(result, result.plan.analysis as { metrics: string[]; compare?: { label?: string } | null; window?: { label?: string } | null; show?: string })
  const numeric = result.columns.filter(column => result.rows.some(row => typeof row[column] === 'number') && result.rows.every(row => row[column] == null || typeof row[column] === 'number'))
  // A combined answer lists its amount first; a grouped one has a single measure last.
  const measure = result.columns.includes('amount') ? 'amount' : result.columns[result.columns.length - 1]
  if (!numeric.includes(measure)) return null
  const dimensions = result.columns.slice(0, result.columns.indexOf(measure))
  if (dimensions.length === 0) return null
  const names = result.rows.map(row => dimensions.map(name => String(row[name] ?? 'None')).join(' · '))
  const overTime = dimensions.length === 1 && names.every(name => DATED.test(name))
  return drawn(names, [{ name: heading(measure, result.labels), data: result.rows.map(row => row[measure]) }], overTime)
}

/** The answer from a definition: its groups come first, then the measure, and beside it the period it is compared with. */
function definedChart(result: QueryResult, plan: { metrics: string[]; compare?: { label?: string } | null; window?: { label?: string } | null; show?: string }) {
  const own = plan.metrics[0]
  const measure = plan.show === 'share' ? 'share_percent' : plan.show === 'running' ? 'running_total' : own
  if (!result.columns.includes(measure)) return null
  const measures = new Set([...plan.metrics.flatMap(id => [id, `${id}_before`, `${id}_of_all`]), 'change', 'change_percent', 'share_percent', 'running_total'])
  const groups = result.columns.slice(0, result.columns.findIndex(column => measures.has(column)))
  if (groups.length === 0) return null
  const named = (columns: string[]) => result.rows.map(row => columns.map(column => String(row[column] ?? 'None')).join(' · '))
  // An ID beside a name is only needed when two things share the name.
  const words = groups.filter(column => !result.rows.every(row => typeof row[column] === 'number'))
  const short = named(words)
  const names = words.length > 0 && new Set(short).size === short.length ? short : named(groups)
  const series = [{ name: plan.compare && plan.window?.label || heading(measure, result.labels), data: result.rows.map(row => row[measure]) }]
  if (plan.compare && result.columns.includes(`${own}_before`)) series.push({ name: plan.compare.label || heading(`${own}_before`, result.labels), data: result.rows.map(row => row[`${own}_before`]) })
  return drawn(names, series, groups.length === 1 && names.every(name => DATED.test(name)))
}

function drawn(names: string[], series: { name: string; data: unknown[] }[], overTime: boolean) {
  const colors = ['#8EA8FF', '#64748b']
  return { backgroundColor: 'transparent', grid: { left: 12, right: 16, top: series.length > 1 ? 40 : 16, bottom: 12, containLabel: true },
    xAxis: { type: 'category', data: names, axisLabel: { color: '#94a3b8', rotate: names.length > 10 ? 35 : 0 }, axisLine: { lineStyle: { color: '#334155' } } },
    yAxis: { type: 'value', axisLabel: { color: '#94a3b8' }, splitLine: { lineStyle: { color: '#ffffff0b' } } },
    tooltip: { trigger: 'axis', valueFormatter: format },
    ...(series.length > 1 ? { legend: { top: 0, left: 0, textStyle: { color: '#cbd5e1' } } } : {}),
    series: series.map((item, index) => ({ ...item, type: overTime ? 'line' : 'bar', showSymbol: names.length < 40, itemStyle: { color: colors[index], borderRadius: overTime ? 0 : [5, 5, 0, 0] } })) }
}
