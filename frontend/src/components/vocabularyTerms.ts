import type { ContextTerm, DatasetContext, SchemaTable } from '../types/api'

/** Targets are addressed by position, so any legal table or column name is safe in the form. */
export function targetOptions(tables: SchemaTable[]) {
  return tables.map((table, t) => ({
    table: table.name,
    options: [{ id: `${t}`, label: `${table.name} (the whole table)` }, ...table.columns.map((column, c) => ({ id: `${t}:${c}`, label: `${table.name}.${column.name}` }))],
  }))
}

export function buildTerm(tables: SchemaTable[], phrase: string, target: string, value: string): ContextTerm | null {
  const [t, c] = target.split(':')
  const table = target === '' ? undefined : tables[Number(t)]
  if (!table || phrase.trim().length < 2) return null
  const column = c === undefined ? null : table.columns[Number(c)]?.name ?? null
  return { phrase: phrase.trim(), table: table.name, column, value: column && value.trim() ? value.trim() : null }
}

export function describeTerm(term: ContextTerm) {
  if (term.value !== null) return `${term.table}.${term.column} = ${term.value}`
  return term.column === null ? `the ${term.table} table` : `${term.table}.${term.column}`
}

/** Teaching one word must not silently re-approve a list that needs review. */
export function withTerm(context: DatasetContext, term: ContextTerm): DatasetContext {
  if (context.stale) throw new Error('The database structure changed since your words were saved. Review them in Schema Explorer first.')
  return { ...context, terms: [...context.terms, term] }
}
