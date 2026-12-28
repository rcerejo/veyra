import { useEffect, useRef, useState } from 'react'
import { Check, Database, HardDriveUpload, LoaderCircle, Trash2 } from 'lucide-react'
import { api } from '../services/api'
import type { DatabaseInfo, SnapshotProvenance } from '../types/api'
import { CombineDatabasesPanel } from '../components/CombineDatabasesPanel'
import { uploadProblem } from '../services/onboarding'

interface Props { onDatabaseChanged: () => void; onReview?: () => void }

export function SettingsPage({ onDatabaseChanged, onReview }: Props) {
  const [databases, setDatabases] = useState<DatabaseInfo[]>([])
  const [loading, setLoading] = useState(true)
  const [busy, setBusy] = useState('')
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [snapshot, setSnapshot] = useState<{ name: string; provenance: SnapshotProvenance } | null>(null)
  const [review, setReview] = useState(false)
  const [details, setDetails] = useState<string[]>([])
  const input = useRef<HTMLInputElement>(null)
  const replacing = useRef<string | undefined>(undefined)

  async function refresh() {
    setLoading(true)
    try { setDatabases((await api.databases()).databases); setError('') }
    catch (cause) { setError(cause instanceof Error ? cause.message : 'Unable to load databases') }
    finally { setLoading(false) }
  }

  useEffect(() => { void refresh() }, [])

  async function activate(name: string) {
    setBusy(name); setError(''); setNotice(''); setReview(false)
    try { await api.activateDatabase(name); await refresh(); onDatabaseChanged(); 
      const unclear = await api.context().then(context => context.review.length).catch(() => 0)
      setNotice(`Connected to ${name}. ${unclear ? `${unclear} column${unclear === 1 ? ' needs' : 's need'} explaining before questions can use ${unclear === 1 ? 'it' : 'them'} reliably.` : 'Attach documentation, or review the schema, before asking questions.'}`); setReview(true) }
    catch (cause) { setError(cause instanceof Error ? cause.message : 'Unable to activate database') }
    finally { setBusy('') }
  }

  async function remove(name: string) {
    if (!window.confirm(`Delete ${name} from this computer? Its descriptions, words and default dates are deleted too. This cannot be undone.`)) return
    setBusy(name); setError(''); setNotice(''); setReview(false)
    try { setDatabases((await api.deleteDatabase(name)).databases); if (snapshot?.name === name) setSnapshot(null); setNotice(`Deleted ${name}.`) }
    catch (cause) { setError(cause instanceof Error ? cause.message : 'Unable to delete database') }
    finally { setBusy('') }
  }

  function pick(replace?: string) { replacing.current = replace; input.current?.click() }

  async function upload(files: File[]) {
    const replace = replacing.current
    if (files.length === 0) return
    const problem = uploadProblem(files)
    if (problem) { setError(problem); if (input.current) input.current.value = ''; return }
    if (replace && !window.confirm(`Replace the data in ${replace} with ${files.map(file => file.name).join(', ')}? The old copy is removed. Your words, descriptions, filters and saved questions are kept.`)) { if (input.current) input.current.value = ''; return }
    setBusy('upload'); setError(''); setNotice(''); setReview(false); setDetails([])
    try { const { database, notes } = await api.importFiles(files, replace); await refresh(); onDatabaseChanged(); setDetails(notes); setNotice(replace ? `Replaced the data in ${database.name}.` : `Uploaded ${database.name}. Select Connect to use it.`) }
    catch (cause) { setError(cause instanceof Error ? cause.message : 'Unable to upload') }
    finally { setBusy(''); if (input.current) input.current.value = '' }
  }

  async function inspectSnapshot(name: string) {
    setBusy('provenance'); setError('')
    try { setSnapshot({ name, provenance: (await api.snapshotProvenance(name)).provenance }) }
    catch (cause) { setError(cause instanceof Error ? cause.message : 'Unable to verify snapshot provenance') }
    finally { setBusy('') }
  }

  return <main className="mx-auto max-w-5xl px-6 py-10 lg:px-10">
    <div className="mb-8"><div className="text-xs font-semibold uppercase tracking-[0.18em] text-accent">Workspace settings</div><h1 className="mt-3 text-3xl font-semibold tracking-tight">Connected database</h1><p className="mt-3 max-w-2xl text-sm leading-6 text-slate-400">Upload CSV, Excel or SQLite files, and switch between them. Files are checked and stored inside VEYRA’s local datasets directory.</p></div>
    <section aria-label="Import checklist" className="mb-5 rounded-2xl border border-white/10 bg-panel p-5 text-sm leading-6 text-slate-400"><h2 className="font-medium text-slate-100">Before you upload</h2><ul className="mt-3 list-inside list-disc space-y-2"><li>Spreadsheets need column names in the first row. Choose related files together, such as customers and orders, so questions can combine them.</li><li>For SQLite, use a backup/export, not a live database with unsaved WAL changes. Keep your original backup.</li><li>Remove secrets and sensitive identifiers unless you have permission to analyze them. Uploads remain on disk until you delete them below.</li><li>Questions, schema and bounded sample values may be sent to your configured Ollama endpoint. It is local by default; check your configuration before using private data.</li><li>Uploading does not define activation, retention or revenue. Inspect columns and agree on business definitions first.</li></ul><p className="mt-3 text-xs">Multiple sources? Upload them separately, then explicitly map keys below. Combining creates a static snapshot, not live synchronization.</p></section>
    <section className="rounded-2xl border border-white/10 bg-panel p-5">
      <div className="flex items-center justify-between gap-4"><div><h2 className="font-medium">Databases</h2><p className="mt-1 text-xs text-slate-400">CSV, Excel or SQLite, up to 100 MB</p></div><button onClick={() => pick()} disabled={Boolean(busy)} className="inline-flex items-center gap-2 rounded-lg bg-accent px-4 py-2 text-sm font-semibold text-ink disabled:opacity-40"><HardDriveUpload size={16}/>{busy === 'upload' ? 'Uploading…' : 'Upload data'}</button><input ref={input} className="hidden" type="file" multiple aria-label="Data files" accept=".csv,.tsv,.txt,.xlsx,.xlsm,.db,.sqlite,.sqlite3" onChange={event => void upload([...(event.target.files ?? [])])}/></div>
      {error && <div role="alert" className="mt-4 rounded-lg border border-red-400/20 bg-red-400/[0.06] p-3 text-sm text-red-200">{error}</div>}
      {notice && <p role="status" className="mt-4 rounded-lg border border-emerald-400/20 p-3 text-sm text-emerald-200">{notice}{review && onReview && <button type="button" className="ml-2 underline" onClick={onReview}>Open Schema Explorer</button>}</p>}
      {details.length > 0 && <ul className="mt-3 list-inside list-disc space-y-1 text-xs leading-5 text-slate-300">{details.map(note => <li key={note}>{note}</li>)}</ul>}
      <button onClick={() => void refresh()} disabled={Boolean(busy) || loading} className="mt-4 text-xs text-accent disabled:opacity-40">Refresh database list</button>
      <div className="mt-5 divide-y divide-white/[0.07] rounded-xl border border-white/[0.08]">
        {loading ? <div className="flex items-center gap-2 p-4 text-sm text-slate-400"><LoaderCircle className="animate-spin" size={16}/>Loading databases…</div> : databases.length === 0 ? <div className="p-5 text-sm text-slate-400">No databases yet. Upload a CSV, Excel or SQLite file.</div> : databases.map(database => <div key={database.name} className="flex flex-wrap items-center justify-between gap-4 p-4"><div className="flex min-w-0 items-center gap-3"><span className="grid h-9 w-9 shrink-0 place-items-center rounded-lg bg-white/[0.04] text-accent"><Database size={17}/></span><div className="min-w-0"><div className="truncate text-sm text-slate-200">{database.name}</div><div className="mt-0.5 text-xs text-slate-400">{formatBytes(database.size_bytes)}</div></div></div><div className="flex shrink-0 items-center gap-3">{database.name.startsWith('combined/') && <button disabled={Boolean(busy)} onClick={() => void inspectSnapshot(database.name)} className="text-xs text-accent disabled:opacity-40">Snapshot details</button>}{database.active ? <span className="inline-flex items-center gap-1.5 text-xs text-emerald-400"><Check size={14}/>Connected</span> : <button onClick={() => void activate(database.name)} disabled={Boolean(busy)} className="rounded-lg border border-white/10 px-3 py-1.5 text-xs text-slate-300 hover:bg-white/[0.04] disabled:opacity-40">{busy === database.name ? 'Working…' : 'Connect'}</button>}{database.name.startsWith('uploads/') && <button type="button" aria-label={`Replace the data in ${database.name}`} disabled={Boolean(busy)} onClick={() => pick(database.name)} className="rounded-lg border border-white/10 px-3 py-1.5 text-xs text-slate-300 hover:bg-white/[0.04] disabled:opacity-40">Replace</button>}{!database.active && /^(uploads|combined)\//.test(database.name) && <button type="button" aria-label={`Delete ${database.name}`} disabled={Boolean(busy)} onClick={() => void remove(database.name)} className="rounded-lg p-1.5 text-slate-400 hover:text-red-200 disabled:opacity-40"><Trash2 size={15}/></button>}</div></div>)}
      </div>
      {snapshot && <div className="mt-4 rounded-xl border border-white/10 p-4"><div className="flex items-center justify-between gap-3"><h3 className="break-all text-sm text-slate-300">Verified snapshot: {snapshot.name}</h3><button className="text-xs text-accent" onClick={() => setSnapshot(null)}>Close details</button></div><pre className="mt-3 max-h-72 overflow-auto whitespace-pre-wrap break-all text-xs text-slate-400">{JSON.stringify(snapshot.provenance, null, 2)}</pre></div>}
    </section>
    <CombineDatabasesPanel databases={databases} disabled={Boolean(busy) || loading} onCreated={refresh} onWorkingChange={working => setBusy(working ? 'combine' : '')} onActivate={async name => { await api.activateDatabase(name); await refresh(); onDatabaseChanged() }}/>
  </main>
}

function formatBytes(bytes: number) {
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`
}
