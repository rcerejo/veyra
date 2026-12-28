import { useRef, useState } from 'react'
import { CalendarDays, Download, FileText, Upload } from 'lucide-react'
import type { DatasetContext, SchemaTable } from '../types/api'
import { MAX_FILE_BYTES, documentationTemplate, mergeDocumentation, withNote } from './documentationFile'

type Save = (next: DatasetContext) => Promise<boolean>
const button = 'inline-flex items-center gap-2 rounded-lg border border-white/15 px-3 py-2 text-xs text-slate-200 hover:bg-white/[0.04] disabled:opacity-40'

export function Description({ context, table, column, busy, onSave }: { context: DatasetContext; table: string; column: string | null; busy: boolean; onSave: Save }) {
  const same = (note: { table: string; column: string | null }) => note.table === table && note.column === column
  const own = context.notes.find(same)
  const text = own?.text ?? context.database_notes.find(same)?.text ?? ''
  const [draft, setDraft] = useState<string | null>(null)
  const name = column ? `${table}.${column}` : table
  if (draft === null) return <div className="mt-1.5 flex items-start gap-2 text-xs leading-5"><p className="min-w-0 break-words text-slate-400">{text}{text && !own && <span className="text-slate-400"> (from the database)</span>}</p>{!context.stale && <button type="button" aria-label={`${text ? 'Edit' : 'Add'} description for ${name}`} className="ml-auto shrink-0 text-accent hover:underline" onClick={() => setDraft(own?.text ?? '')}>{text ? 'Edit' : 'Describe'}</button>}</div>
  return <form className="mt-2 flex flex-wrap gap-2" onSubmit={event => { event.preventDefault(); void onSave(withNote(context, table, column, draft)).then(saved => { if (saved) setDraft(null) }) }}>
    <input autoFocus aria-label={`Description for ${name}`} maxLength={500} placeholder={column ? 'What it means, its unit, what the values stand for' : 'What one row represents'} className="min-w-0 flex-1 basis-48 rounded-lg border border-white/10 bg-ink px-3 py-1.5 text-xs text-slate-100 focus-visible:outline focus-visible:outline-2 focus-visible:outline-accent" value={draft} onChange={event => setDraft(event.target.value)}/>
    <button type="submit" disabled={busy} className="rounded-lg bg-accent px-3 py-1.5 text-xs font-semibold text-ink disabled:opacity-40">Save</button><button type="button" className="px-2 text-xs text-slate-400" onClick={() => setDraft(null)}>Cancel</button>
  </form>
}

export function DateDefaults({ context, busy, onSave }: { context: DatasetContext; busy: boolean; onSave: Save }) {
  if (context.date_choices.length === 0) return null
  return <section className="mb-6 rounded-2xl border border-white/10 bg-panel p-5">
    <div className="flex items-center gap-2"><CalendarDays size={17} className="text-accent"/><h2 className="font-medium text-slate-100">Default dates</h2></div>
    <p className="mt-2 max-w-3xl text-xs leading-5 text-slate-400">Choose which date a question such as “orders in March” means. A date named in the question, such as “shipped in March”, is always used instead.</p>
    <div className="mt-4 grid gap-3 sm:grid-cols-2">{context.date_choices.map(({ table, columns }) => <label key={table} className="block text-xs text-slate-400"><span className="font-mono text-slate-200">{table}</span>
      <select disabled={busy || context.stale} className="mt-1 w-full rounded-lg border border-white/10 bg-ink px-3 py-2 text-sm text-slate-100 focus-visible:outline focus-visible:outline-2 focus-visible:outline-accent disabled:opacity-40" value={context.dates.find(item => item.table === table)?.column ?? ''} onChange={event => { const column = event.target.value; void onSave({ ...context, dates: [...context.dates.filter(item => item.table !== table), ...(column ? [{ table, column }] : [])] }) }}><option value="">Ask me each time</option>{columns.map(column => <option key={column} value={column}>{column}</option>)}</select></label>)}</div>
  </section>
}

export function DocumentationPanel({ tables, context, busy, onSave }: { tables: SchemaTable[]; context: DatasetContext; busy: boolean; onSave: Save }) {
  const input = useRef<HTMLInputElement>(null)
  const [message, setMessage] = useState('')
  const [problem, setProblem] = useState('')
  const [all, setAll] = useState(false)
  const shown = all ? context.review : context.review.slice(0, 5)

  function download() {
    const url = URL.createObjectURL(new Blob(['\uFEFF' + documentationTemplate(tables, context)], { type: 'text/csv;charset=utf-8' }))
    const link = document.createElement('a')
    link.href = url; link.download = `${context.database.split('/').pop()?.replace(/\.[^.]+$/, '')}-documentation.csv`; link.click()
    setTimeout(() => URL.revokeObjectURL(url), 1000)
  }
  async function attach(file?: File) {
    if (!file) return
    setMessage(''); setProblem('')
    try {
      if (file.size > MAX_FILE_BYTES) throw new Error('This file is too large. Keep documentation under 900 KB.')
      const merged = mergeDocumentation(await file.text(), tables, context)
      if (merged.described + merged.named === 0) setMessage('This file adds nothing new.')
      else if (await onSave(merged.context)) setMessage(`Added ${merged.described} description${merged.described === 1 ? '' : 's'} and ${merged.named} name${merged.named === 1 ? '' : 's'}.`)
    } catch (cause) { setProblem(cause instanceof Error ? cause.message : 'Unable to read this file') }
    finally { if (input.current) input.current.value = '' }
  }

  return <section className="mb-6 rounded-2xl border border-white/10 bg-panel p-5">
    <div className="flex flex-wrap items-center gap-3"><FileText size={17} className="text-accent"/><h2 className="font-medium text-slate-100">Documentation</h2><div className="ml-auto flex flex-wrap gap-2"><button type="button" className={button} onClick={download}><Download size={14}/>Download template</button><button type="button" disabled={busy || context.stale} className={button} onClick={() => input.current?.click()}><Upload size={14}/>Attach documentation</button><input ref={input} type="file" accept=".csv,text/csv" aria-label="Documentation file" className="hidden" onChange={event => void attach(event.target.files?.[0])}/></div></div>
    <p className="mt-2 max-w-3xl text-xs leading-5 text-slate-400">Say what each table and column means so questions can find the right one. Fill in the template in any spreadsheet app and attach it as CSV, or describe columns below. Comments already written in the database are picked up automatically.</p>
    {message && <p role="status" className="mt-3 text-xs text-emerald-300">{message}</p>}
    {problem && <p role="alert" className="mt-3 text-xs text-red-200">{problem}</p>}
    {context.review.length > 0 ? <div className="mt-4"><h3 className="text-sm text-amber-200">{context.review.length === 1 ? '1 column needs' : `${context.review.length} columns need`} explaining</h3><ul className="mt-1 divide-y divide-white/[0.07]">{shown.map(item => <li key={`${item.table}\n${item.column}`} className="py-2.5"><p className="text-xs leading-5 text-slate-400"><span className="mr-2 font-mono text-slate-100">{item.table}.{item.column}</span>{item.reason}</p><Description context={context} table={item.table} column={item.column} busy={busy} onSave={onSave}/></li>)}</ul>{context.review.length > 5 && <button type="button" className="mt-1 text-xs text-accent hover:underline" onClick={() => setAll(!all)}>{all ? 'Show fewer' : `Show all ${context.review.length}`}</button>}</div>
      : <p className="mt-3 text-xs text-slate-300">No unclear column names found.</p>}
  </section>
}
