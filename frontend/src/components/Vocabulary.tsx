import { useEffect, useId, useState } from 'react'
import { BookOpen, Trash2 } from 'lucide-react'
import { api } from '../services/api'
import type { ContextTerm, DatasetContext, Interpretation, SchemaTable } from '../types/api'
import { buildTerm, describeTerm, targetOptions, withTerm } from './vocabularyTerms'

const field = 'mt-1 w-full rounded-lg border border-white/10 bg-ink px-3 py-2 text-sm text-slate-100 focus-visible:outline focus-visible:outline-2 focus-visible:outline-accent'

export function Readings({ items }: { items: Interpretation[] }) {
  if (items.length === 0) return null
  return <p className="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-xs leading-5 text-slate-300">{items.map(item => <span key={item.phrase + item.meaning}>Read “{item.phrase}” as <span className="font-mono text-accent">{item.meaning}</span> ({item.source === 'workspace' ? 'your definition' : 'common synonym'})</span>)}</p>
}

function TermForm({ tables, words, busy, action, onSubmit }: { tables: SchemaTable[]; words?: string[]; busy: boolean; action: string; onSubmit: (term: ContextTerm) => Promise<boolean> }) {
  const id = useId()
  const [phrase, setPhrase] = useState(words?.[0] ?? '')
  const [target, setTarget] = useState('')
  const [value, setValue] = useState('')
  const term = buildTerm(tables, phrase, target, value)
  const samples = term?.column ? tables.find(table => table.name === term.table)?.sample_values[term.column] ?? [] : []
  const onColumn = target.includes(':')
  return <form className="mt-3 grid items-end gap-3 sm:grid-cols-[1fr_1.4fr_1fr_auto]" onSubmit={event => { event.preventDefault(); if (term && !busy) void onSubmit(term).then(saved => { if (saved) { setPhrase(''); setTarget(''); setValue('') } }) }}>
    <label className="text-xs text-slate-400">Your word or phrase<input className={field} value={phrase} maxLength={60} list={words ? `${id}-words` : undefined} onChange={event => setPhrase(event.target.value)}/>{words && <datalist id={`${id}-words`}>{words.map(word => <option key={word} value={word}/>)}</datalist>}</label>
    <label className="text-xs text-slate-400">Means<select className={field} value={target} onChange={event => { setTarget(event.target.value); setValue('') }}><option value="">Choose a table or column</option>{targetOptions(tables).map(group => <optgroup key={group.table} label={group.table}>{group.options.map(option => <option key={option.id} value={option.id}>{option.label}</option>)}</optgroup>)}</select></label>
    <label className={`text-xs text-slate-400 ${onColumn ? '' : 'opacity-50'}`}>Only this value (optional)<input className={field} value={value} disabled={!onColumn} maxLength={80} list={`${id}-values`} onChange={event => setValue(event.target.value)}/><datalist id={`${id}-values`}>{samples.map(sample => <option key={String(sample)} value={String(sample)}/>)}</datalist></label>
    <button type="submit" disabled={!term || busy} className="rounded-lg bg-accent px-4 py-2 text-sm font-semibold text-ink hover:bg-[#a8baff] disabled:cursor-not-allowed disabled:opacity-40">{busy ? 'Saving…' : action}</button>
  </form>
}

/** Shown when a question used a word this database does not contain. */
export function TeachWord({ words, tables, onSaved }: { words: string[]; tables: SchemaTable[]; onSaved: () => void }) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  async function save(term: ContextTerm) {
    setBusy(true); setError('')
    try { await api.saveContext(withTerm(await api.context(), term)); onSaved(); return true }
    catch (cause) { setError(cause instanceof Error ? cause.message : 'Unable to save this word'); return false }
    finally { setBusy(false) }
  }
  return <div className="mt-4 rounded-lg border border-white/10 bg-panel p-4"><h3 className="text-sm font-medium text-slate-100">Not found in this database: {words.map(word => `“${word}”`).join(', ')}</h3><p className="mt-1 text-xs leading-5 text-slate-400">If a word is your name for something here, say what it means. Veyra saves it for this database and asks your question again.</p>
    <TermForm tables={tables} words={words} busy={busy} action="Save and ask again" onSubmit={save}/>
    {error && <p role="alert" className="mt-3 text-xs text-red-200">{error}</p>}
  </div>
}

export function VocabularyPanel({ tables }: { tables: SchemaTable[] }) {
  const [context, setContext] = useState<DatasetContext | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  useEffect(() => {
    let current = true
    api.context().then(loaded => { if (current) setContext(loaded) }).catch(cause => { if (current) setError(cause instanceof Error ? cause.message : 'Unable to load your words') })
    return () => { current = false }
  }, [])
  async function save(next: DatasetContext) {
    setBusy(true); setError('')
    try { setContext(await api.saveContext(next)); return true }
    catch (cause) { setError(cause instanceof Error ? cause.message : 'Unable to save your words'); return false }
    finally { setBusy(false) }
  }
  return <section className="mb-6 rounded-2xl border border-white/10 bg-panel p-5"><div className="flex items-center gap-2"><BookOpen size={17} className="text-accent"/><h2 className="font-medium text-slate-100">Your words for this data</h2></div>
    <p className="mt-2 max-w-3xl text-xs leading-5 text-slate-400">Tell Veyra what your team calls things, such as “shoppers” for a customers table or “the States” for country = US. Anyone using this workspace gets the same meanings, and every answer shows which ones it used. The database itself is not changed.</p>
    {context?.stale && <div role="status" className="mt-3 rounded-lg border border-amber-400/20 bg-amber-400/[0.05] p-3 text-xs leading-5 text-amber-200">The database structure changed, so these words are paused. Remove any that no longer fit, then <button type="button" disabled={busy} className="underline" onClick={() => void save(context)}>use the rest again</button>.</div>}
    {context && context.terms.length > 0 && <ul className="mt-3 divide-y divide-white/[0.07]">{context.terms.map((term, index) => <li key={term.phrase} className="flex items-center gap-3 py-2 text-sm"><span className="text-slate-100">{term.phrase}</span><span className="font-mono text-xs text-slate-400">{describeTerm(term)}</span><button type="button" disabled={busy} aria-label={`Remove ${term.phrase}`} className="ml-auto rounded p-1.5 text-slate-400 hover:bg-white/[0.05] hover:text-red-200" onClick={() => { const next = { ...context, terms: context.terms.filter((_, position) => position !== index) }; if (context.stale) setContext(next); else void save(next) }}><Trash2 size={14}/></button></li>)}</ul>}
    {context && !context.stale && <TermForm tables={tables} busy={busy} action="Add" onSubmit={term => save(withTerm(context, term))}/>}
    {error && <p role="alert" className="mt-3 text-xs text-red-200">{error}</p>}
  </section>
}
