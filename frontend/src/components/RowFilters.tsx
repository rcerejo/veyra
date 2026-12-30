import { useEffect, useState } from 'react'
import { Trash2 } from 'lucide-react'
import { api } from '../services/api'
import type { RowFilter, SchemaTable } from '../types/api'

const control = 'rounded-lg border border-white/10 bg-ink px-3 py-2 text-sm text-slate-100 focus-visible:outline focus-visible:outline-2 focus-visible:outline-accent'

// Columns people usually filter on, most likely first. Only a starting point for the menu.
const LIKELY = ['status', 'test', 'internal', 'deleted', 'state', 'active']

function ValueChoices({ table, filter, onChange }: { table: string; filter: RowFilter; onChange: (values: RowFilter['values']) => void }) {
  const [found, setFound] = useState<{ value: string | null; rows: number }[] | null>(null)
  const [problem, setProblem] = useState('')
  useEffect(() => {
    let current = true
    setFound(null); setProblem('')
    api.columnValues(table, filter.column).then(result => {
      if (!current) return
      setFound(result.values)
      if (result.too_many) setProblem('This column has more than 50 different values. Choose one with a short list, such as a status.')
    }).catch(cause => { if (current) setProblem(cause instanceof Error ? cause.message : 'Unable to load values') })
    return () => { current = false }
  }, [table, filter.column])
  if (problem) return <p className="mt-2 text-xs text-amber-200">{problem}</p>
  if (!found) return <p className="mt-2 text-xs text-slate-400">Loading values…</p>
  // A saved value stays visible even when no row holds it any more.
  const gone = filter.values.filter(value => !found.some(item => item.value === value)).map(value => ({ value, rows: 0 }))
  return <div className="mt-2 flex max-h-48 flex-wrap gap-x-4 gap-y-2 overflow-auto">{[...found, ...gone].map(({ value, rows }) => <label key={value ?? '\0'} className="inline-flex items-center gap-2 text-xs text-slate-200"><input type="checkbox" checked={filter.values.includes(value)} onChange={event => onChange(event.target.checked ? [...filter.values, value] : filter.values.filter(item => item !== value))}/><span className="font-mono">{value === null ? '(empty)' : value === '' ? '(blank text)' : value}</span><span className="text-slate-400">{rows.toLocaleString()}</span></label>)}</div>
}

export function RowFilters({ table, people, filters, onChange }: { table: SchemaTable; people: boolean; filters: RowFilter[]; onChange: (filters: RowFilter[]) => void }) {
  const replace = (index: number, next: RowFilter) => onChange(filters.map((item, i) => i === index ? next : item))
  const unused = table.columns.filter(column => !filters.some(item => item.column === column.name))
  return <fieldset className="mt-4 border-t border-white/10 pt-3"><legend className="sr-only">Rows to use</legend>
    <p className="text-xs text-slate-200">Rows to use</p>
    <p className="mt-1 text-xs leading-5 text-slate-400">{people ? 'Leave out people such as test accounts. Their activity, sessions and orders are left out too.' : 'All rows count unless you add a filter, such as only paid orders.'}</p>
    {filters.map((filter, index) => <div key={filter.column} className="mt-3 rounded-lg bg-white/[0.025] p-3"><div className="flex flex-wrap items-center gap-2">
      <select aria-label="Use or leave out" className={control} value={filter.keep} onChange={event => replace(index, { ...filter, keep: event.target.value as RowFilter['keep'] })}><option value="only">Use only rows where</option><option value="except">Leave out rows where</option></select>
      <select aria-label="Filter column" className={control} value={filter.column} onChange={event => replace(index, { ...filter, column: event.target.value, values: [] })}>{table.columns.filter(column => column.name === filter.column || unused.includes(column)).map(column => <option key={column.name}>{column.name}</option>)}</select><span className="text-xs text-slate-400">is</span>
      <button type="button" aria-label={`Remove filter on ${filter.column}`} className="ml-auto p-1.5 text-slate-400 hover:text-red-200" onClick={() => onChange(filters.filter((_, i) => i !== index))}><Trash2 size={15}/></button></div>
      <ValueChoices table={table.name} filter={filter} onChange={values => replace(index, { ...filter, values })}/></div>)}
    {filters.length < 5 && unused.length > 0 && <button type="button" className="mt-3 text-xs text-accent hover:underline" onClick={() => onChange([...filters, { column: (LIKELY.map(word => unused.find(column => column.name.toLowerCase().includes(word))).find(Boolean) ?? unused[0]).name, keep: 'only', values: [] }])}>+ Add a filter</button>}
  </fieldset>
}
