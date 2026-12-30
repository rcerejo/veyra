import { useState } from 'react'
import { LayoutDashboard } from 'lucide-react'
import type { DashboardRole, DatasetContext, SchemaTable } from '../types/api'
import { RowFilters } from './RowFilters'
import { startingMapping, withMapping } from './mappingDraft'

type Save = (next: DatasetContext) => Promise<boolean>
const control = 'mt-1 w-full rounded-lg border border-white/10 bg-ink px-3 py-2 text-sm text-slate-100 focus-visible:outline focus-visible:outline-2 focus-visible:outline-accent disabled:opacity-40'
const STATUS = { found: 'Found automatically', mapped: 'Using your choice', missing: 'Not found yet' }

function RoleForm({ role, tables, context, busy, onSave, onClose }: { role: DashboardRole; tables: SchemaTable[]; context: DatasetContext; busy: boolean; onSave: Save; onClose: () => void }) {
  const start = startingMapping(role, context)
  const [table, setTable] = useState(start.table)
  const [columns, setColumns] = useState(start.columns)
  const [filters, setFilters] = useState(start.filters)
  const source = tables.find(item => item.name === table)
  const available = source?.columns ?? []
  const incomplete = !table || role.fields.some(field => field.required && !columns[field.name]) || filters.some(filter => filter.values.length === 0)
  return <form className="mt-3 rounded-xl border border-white/10 p-4" onSubmit={event => { event.preventDefault(); void onSave(withMapping(context, { role: role.role, table, columns, filters })).then(saved => { if (saved) onClose() }) }}>
    {start.guessed && <p className="mb-3 text-xs text-amber-200">Suggested from the names only. Check each choice before saving.</p>}
    <label className="block text-xs text-slate-400">Table<select className={control} value={table} onChange={event => { setTable(event.target.value); setColumns({}); setFilters([]) }}><option value="">Choose a table</option>{tables.map(item => <option key={item.name}>{item.name}</option>)}</select></label>
    {table && <div className="mt-3 grid gap-3 sm:grid-cols-2">{role.fields.map(field => <label key={field.name} className="block text-xs text-slate-400">{field.label}{field.required ? '' : ` (optional${field.used_for ? `, for ${field.used_for}` : ''})`}<select required={field.required} className={control} value={columns[field.name] ?? ''} onChange={event => { const { [field.name]: _previous, ...rest } = columns; void _previous; setColumns(event.target.value ? { ...rest, [field.name]: event.target.value } : rest) }}><option value="">{field.required ? 'Choose a column' : 'Not available'}</option>{available.map(column => <option key={column.name}>{column.name}</option>)}</select></label>)}</div>}
    {source && <RowFilters table={source} people={role.role === 'users'} filters={filters} onChange={setFilters}/>}
    <div className="mt-4 flex items-center gap-2"><button type="submit" disabled={busy || incomplete} className="rounded-lg bg-accent px-4 py-2 text-xs font-semibold text-ink disabled:opacity-40">{busy ? 'Checking…' : 'Check and save'}</button><button type="button" className="px-3 text-xs text-slate-400" onClick={onClose}>Cancel</button>{filters.some(filter => filter.values.length === 0) && <span className="text-xs text-slate-400">Choose at least one value for each filter.</span>}</div>
  </form>
}

export function DashboardData({ tables, context, busy, error, onSave }: { tables: SchemaTable[]; context: DatasetContext; busy: boolean; error?: string; onSave: Save }) {
  const [open, setOpen] = useState('')
  return <section id="dashboard-data" className="mb-6 rounded-2xl border border-white/10 bg-panel p-5">
    <div className="flex items-center gap-2"><LayoutDashboard size={17} className="text-accent"/><h2 className="font-medium text-slate-100">Dashboard data</h2></div>
    <p className="mt-2 max-w-3xl text-xs leading-5 text-slate-400">Overview, Product Analytics, Experimentation Lab and Investigations need to know which tables hold your users, activity and orders. Choose them once here. Your database is not changed. Ask Veyra keeps using your own names and does not apply these filters.</p>
    <ul className="mt-3 divide-y divide-white/[0.07]">{context.roles.map(role => {
      const mapping = context.mappings.find(item => item.role === role.role)
      return <li key={role.role} className="py-3"><div className="flex flex-wrap items-center gap-x-3 gap-y-1"><span className="text-sm text-slate-100">{role.label}</span><span className={`text-xs ${role.status === 'missing' ? 'text-amber-200' : 'text-emerald-300'}`}>{STATUS[role.status]}</span>{mapping && <span className="font-mono text-xs text-slate-400">{mapping.table}{mapping.filters.length > 0 && ` · ${mapping.filters.length} filter${mapping.filters.length === 1 ? '' : 's'}`}</span>}
        <span className="ml-auto flex gap-3 text-xs">{mapping && <button type="button" disabled={busy} className="text-slate-400 hover:underline disabled:opacity-40" onClick={() => { setOpen(''); void onSave({ ...context, mappings: context.mappings.filter(item => item !== mapping) }) }}>Remove</button>}{open !== role.role && <button type="button" disabled={busy} aria-label={`${mapping || role.status === 'found' ? 'Change' : 'Choose'} table for ${role.label}`} className="text-accent hover:underline disabled:opacity-40" onClick={() => setOpen(role.role)}>{mapping || role.status === 'found' ? 'Change' : 'Choose table'}</button>}</span></div>
        <p className="mt-0.5 text-xs text-slate-400">Used for: {role.used_for}</p>
        {open === role.role && <><RoleForm role={role} tables={tables} context={context} busy={busy} onSave={onSave} onClose={() => setOpen('')}/>{error && <p role="alert" className="mt-3 text-xs text-red-200">{error}</p>}</>}</li>
    })}</ul>
  </section>
}
