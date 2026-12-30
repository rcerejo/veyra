import { useRef, useState } from 'react'
import { Download, Sigma, Trash2, Upload } from 'lucide-react'
import type { DatasetContext, SchemaTable } from '../types/api'
import { CALCULATIONS, buildMetric, describeMetric, emptyDraft, readDefinitions, type Draft } from './definitionDraft'

const field = 'mt-1 w-full rounded-lg border border-white/10 bg-ink px-3 py-2 text-sm text-slate-100 focus-visible:outline focus-visible:outline-2 focus-visible:outline-accent disabled:opacity-40'
const button = 'inline-flex items-center gap-2 rounded-lg border border-white/15 px-3 py-2 text-xs text-slate-200 hover:bg-white/[0.04] disabled:opacity-40'

export function DefinitionsPanel({ tables, context, busy, onSave }: { tables: SchemaTable[]; context: DatasetContext; busy: boolean; onSave: (next: DatasetContext) => Promise<boolean> }) {
  const input = useRef<HTMLInputElement>(null)
  const [draft, setDraft] = useState<Draft | null>(null)
  const [problem, setProblem] = useState('')
  const table = tables.find(item => item.name === draft?.table)
  const metric = draft && buildMetric(draft, tables, context.metrics.map(item => item.id))
  const change = (next: Partial<Draft>) => setDraft(now => now && { ...now, ...next })
  const locked = busy || context.stale

  function download() {
    const { metrics, dimensions, segments } = context
    const url = URL.createObjectURL(new Blob([JSON.stringify({ metrics, dimensions, segments }, null, 2)], { type: 'application/json' }))
    const link = document.createElement('a')
    link.href = url; link.download = `${context.database.split('/').pop()?.replace(/\.[^.]+$/, '')}-definitions.json`; link.click()
    setTimeout(() => URL.revokeObjectURL(url), 1000)
  }
  async function load(file?: File) {
    if (!file) return
    setProblem('')
    try {
      const next = readDefinitions(await file.text(), context)
      if (context.metrics.length === 0 || window.confirm(`Replace the ${context.metrics.length} saved metrics with the ${next.metrics.length} in this file?`)) await onSave(next)
    } catch (cause) { setProblem(cause instanceof Error ? cause.message : 'Unable to read this file') }
    finally { if (input.current) input.current.value = '' }
  }
  const choose = (label: string, value: string, options: string[], set: (value: string) => void, none: string) => <label className="text-xs text-slate-400">{label}<select className={field} disabled={!draft?.table && label !== 'Table'} value={value} onChange={event => set(event.target.value)}><option value="">{none}</option>{options.map(option => <option key={option} value={option}>{option}</option>)}</select></label>

  return <section className="mb-6 rounded-2xl border border-white/10 bg-panel p-5">
    <div className="flex flex-wrap items-center gap-3"><Sigma size={17} className="text-accent"/><h2 className="font-medium text-slate-100">Business definitions</h2><div className="ml-auto flex flex-wrap gap-2">
      {!draft && <button type="button" disabled={locked} className={button} onClick={() => setDraft(emptyDraft)}>Define a metric</button>}
      {context.metrics.length + context.dimensions.length > 0 && <button type="button" className={button} onClick={download}><Download size={14}/>Download</button>}
      <button type="button" disabled={locked} className={button} onClick={() => input.current?.click()}><Upload size={14}/>Load from file</button><input ref={input} type="file" accept=".json,application/json" aria-label="Definitions file" className="hidden" onChange={event => void load(event.target.files?.[0])}/></div></div>
    <p className="mt-2 max-w-3xl text-xs leading-5 text-slate-400">Say once what “revenue” or “active customer” means here. Every answer that uses the word follows the definition and shows it. Rates, dimensions and named groups can be loaded from a file.</p>
    {problem && <p role="alert" className="mt-3 text-xs text-red-200">{problem}</p>}
    {draft && <form className="mt-4 rounded-xl border border-white/10 p-4" onSubmit={event => { event.preventDefault(); if (metric && !busy) void onSave({ ...context, metrics: [...context.metrics, metric] }).then(saved => { if (saved) setDraft(null) }) }}>
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <label className="text-xs text-slate-400">Name<input autoFocus className={field} maxLength={120} value={draft.name} placeholder="Net sales" onChange={event => change({ name: event.target.value })}/></label>
        <label className="text-xs text-slate-400">Calculation<select className={field} value={draft.calculation} onChange={event => change({ calculation: event.target.value as Draft['calculation'] })}>{Object.entries(CALCULATIONS).map(([value, label]) => <option key={value} value={value}>{label}</option>)}</select></label>
        {choose('Table', draft.table, tables.map(item => item.name), value => change({ table: value, column: '', date: '', skipColumn: '' }), 'Choose a table')}
        {draft.calculation !== 'count' && choose('Column', draft.column, table?.columns.map(item => item.name) ?? [], value => change({ column: value }), 'Choose a column')}
        {choose('Date used for periods', draft.date, table?.columns.map(item => item.name) ?? [], value => change({ date: value }), 'None')}
        {choose('Leave out rows where', draft.skipColumn, table?.columns.map(item => item.name) ?? [], value => change({ skipColumn: value }), 'Keep every row')}
        <label className="text-xs text-slate-400">is one of (comma between)<input className={field} disabled={!draft.skipColumn} value={draft.skipValues} placeholder="cancelled, refunded" onChange={event => change({ skipValues: event.target.value })}/></label>
        <label className="text-xs text-slate-400">Also called (optional)<input className={field} value={draft.called} placeholder="sales, turnover" onChange={event => change({ called: event.target.value })}/></label>
      </div>
      {metric && <p className="mt-3 text-xs leading-5 text-slate-300">{metric.description}</p>}
      <div className="mt-3 flex gap-3"><button type="submit" disabled={!metric || busy} className="rounded-lg bg-accent px-4 py-2 text-sm font-semibold text-ink disabled:opacity-40">{busy ? 'Saving…' : 'Save metric'}</button><button type="button" className="text-xs text-slate-400" onClick={() => setDraft(null)}>Cancel</button></div>
    </form>}
    {context.metrics.length > 0 && <ul className="mt-3 divide-y divide-white/[0.07]">{context.metrics.map(item => <li key={item.id} className="flex items-start gap-3 py-2.5"><div className="min-w-0 text-xs leading-5 text-slate-400"><span className="mr-2 text-sm text-slate-100">{item.name}</span>{item.description || describeMetric(item, context.metrics)}{(item.also_called?.length ?? 0) > 0 && <span className="block">Also called: {item.also_called?.join(', ')}</span>}</div>
      <button type="button" disabled={locked} aria-label={`Remove ${item.name}`} className="ml-auto rounded p-1.5 text-slate-400 hover:bg-white/[0.05] hover:text-red-200" onClick={() => void onSave({ ...context, metrics: context.metrics.filter(other => other.id !== item.id) })}><Trash2 size={14}/></button></li>)}</ul>}
    {context.dimensions.length > 0 && <p className="mt-3 text-xs leading-5 text-slate-400">Ways to split: {context.dimensions.map(item => item.name).join(', ')}.{context.segments.length > 0 && ` Named groups: ${context.segments.map(item => item.name).join(', ')}.`}</p>}
  </section>
}
