import type { DashboardRole, DatasetContext, TableMapping } from '../types/api'

/** What the form opens with: the saved choice, else a guess marked as one, else nothing. */
export function startingMapping(role: DashboardRole, context: DatasetContext) {
  const saved = context.mappings.find(item => item.role === role.role)
  const from = saved ?? role.suggestion
  return { table: from?.table ?? '', columns: { ...from?.columns }, filters: saved?.filters ?? [], guessed: !saved && role.status === 'missing' && Boolean(role.suggestion) }
}

/** Replace one table's mapping and keep the others. */
export function withMapping(context: DatasetContext, { role, table, columns, filters }: TableMapping): DatasetContext {
  return { ...context, mappings: [...context.mappings.filter(item => item.role !== role), { role, table, columns, filters }] }
}
