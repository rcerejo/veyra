import { lazy, Suspense, useCallback, useEffect, useState } from 'react'
import { Activity, BarChart3, Beaker, Bookmark, Bot, FlaskConical, LayoutDashboard, Network, Search, Settings, ShieldCheck } from 'lucide-react'
const AskVeyra = lazy(() => import('./pages/AskVeyra').then(module => ({ default: module.AskVeyra })))
const SchemaExplorer = lazy(() => import('./pages/SchemaExplorer').then(module => ({ default: module.SchemaExplorer })))
const SettingsPage = lazy(() => import('./pages/SettingsPage').then(module => ({ default: module.SettingsPage })))
const ProductAnalytics = lazy(() => import('./pages/ProductAnalytics').then(module => ({ default: module.ProductAnalytics })))
const ExperimentationLab = lazy(() => import('./pages/ExperimentationLab').then(module => ({ default: module.ExperimentationLab })))
const Investigations = lazy(() => import('./pages/Investigations').then(module => ({ default: module.Investigations })))
const Saved = lazy(() => import('./pages/Saved').then(module => ({ default: module.Saved })))
const Overview = lazy(() => import('./pages/Overview').then(module => ({ default: module.Overview })))
const Evaluation = lazy(() => import('./pages/Evaluation').then(module => ({ default: module.Evaluation })))
import { api } from './services/api'
import type { Health } from './types/api'
import { StatusPill } from './components/StatusPill'
import { WorkspaceBoundary } from './components/WorkspaceBoundary'

const navigation = [
  ['Overview', LayoutDashboard], ['Ask Veyra', Bot], ['Saved', Bookmark], ['Product Analytics', BarChart3], ['Experimentation Lab', FlaskConical],
  ['Investigations', Search], ['Schema Explorer', Network], ['Evaluation', Beaker], ['Settings', Settings],
] as const

const slug = (label: string) => label.toLowerCase().replaceAll(' ', '-')
function pageFromAddress(): string { return navigation.find(([label]) => `#${slug(label)}` === window.location.hash)?.[0] ?? 'Ask Veyra' }

export default function App() {
  // The page lives in the address, so refresh keeps it and Back returns to the previous one.
  const [active, setPage] = useState(pageFromAddress)
  const setActive = useCallback((label: string) => { setPage(label); if (pageFromAddress() !== label) window.location.hash = slug(label) }, [])
  useEffect(() => {
    const follow = () => setPage(pageFromAddress())
    window.addEventListener('hashchange', follow)
    return () => window.removeEventListener('hashchange', follow)
  }, [])
  useEffect(() => { document.title = `${active} · Veyra` }, [active])
  const [health, setHealth] = useState<Health | null>(null)
  const [failures, setFailures] = useState(0)
  const [restored, setRestored] = useState(0)
  const refreshHealth = useCallback(() => { api.health().then(setHealth).catch(() => { setHealth(null); setFailures(count => count + 1) }) }, [])
  useEffect(() => { refreshHealth() }, [refreshHealth])
  // The page can open before the backend is up. Keep looking, then load again what failed.
  useEffect(() => {
    if (!failures) return
    if (health) { setFailures(0); setRestored(count => count + 1); return }
    const timer = window.setTimeout(refreshHealth, 2000)
    return () => window.clearTimeout(timer)
  }, [failures, health, refreshHealth])
  return <div className="min-h-screen bg-ink text-slate-100">
    <nav className="flex gap-2 overflow-x-auto border-b border-white/10 p-3 md:hidden" aria-label="Workspace navigation">{navigation.map(([label])=><button key={label} aria-current={active===label?'page':undefined} onClick={()=>setActive(label)} className={`whitespace-nowrap rounded px-3 py-2 text-xs ${active===label?'bg-accent/10 text-accent':'text-slate-400'}`}>{label}</button>)}</nav>
    <aside className="fixed inset-y-0 left-0 hidden w-64 border-r border-white/[0.07] bg-[#0d1526] md:flex md:flex-col">
      <div className="border-b border-white/[0.07] px-6 py-6"><div className="text-2xl font-bold tracking-[-0.05em] text-white">veyra<span className="text-accent">.</span></div><div className="mt-1 text-[10px] uppercase tracking-[0.18em] text-slate-400">Intelligence behind every decision</div></div>
      <nav className="flex-1 space-y-1 px-3 py-5">{navigation.map(([label, Icon]) => <button key={label} aria-current={active === label ? 'page' : undefined} onClick={() => setActive(label)} className={`flex w-full items-center gap-3 rounded-lg px-3 py-2.5 text-sm transition ${active === label ? 'bg-accent/10 text-accent' : 'text-slate-400 hover:bg-white/[0.035] hover:text-slate-200'}`}><Icon size={17}/>{label}</button>)}</nav>
      <div className="m-3 rounded-xl border border-white/[0.07] bg-white/[0.02] p-3 text-xs text-slate-400"><div className="mb-2 flex items-center gap-2 text-slate-300"><ShieldCheck size={15} className="text-emerald-400"/> Local workspace · preview</div>Files are stored locally. Model requests use your configured endpoint. Do not expose this app publicly.</div>
    </aside>
    <div className="md:pl-64"><header className="sticky top-0 z-10 flex min-h-16 flex-wrap items-center justify-between gap-3 border-b border-white/[0.07] bg-ink/90 px-6 py-3 backdrop-blur lg:px-10"><div className="flex items-center gap-2 text-sm text-slate-300"><span className="grid h-7 w-7 place-items-center rounded-md bg-accent/15 text-xs font-bold text-accent">V</span> {active}</div><div className="flex flex-wrap items-center gap-2"><StatusPill active={health?.database.connected ?? false} label={health?.database.name ?? 'Database unavailable'}/><StatusPill active={health?.ollama.available ?? false} label={health?.ollama.available ? health.ollama.model : 'AI model off'}/><button onClick={refreshHealth} className="text-xs text-accent">Refresh status</button></div></header>
      {!health && <div role="status" className="border-b border-amber-400/20 px-6 py-3 text-sm text-amber-200">{failures ? 'Veyra is still starting, or its server has stopped. This page keeps trying. If it stays like this, check the launcher terminal.' : 'Connecting to Veyra…'}</div>}
      <WorkspaceBoundary key={active}>
      <Suspense key={active === 'Ask Veyra' ? 'ask' : restored} fallback={<p role="status" className="p-10 text-slate-400">Loading workspace…</p>}>{active === 'Overview' ? <Overview/> : active === 'Evaluation' ? <Evaluation/> : active === 'Investigations' ? <Investigations/> : active === 'Experimentation Lab' ? <ExperimentationLab/> : active === 'Ask Veyra' ? <AskVeyra database={health?.database.name ?? ''} onNavigate={setActive}/> : active === 'Saved' ? <Saved onNavigate={setActive}/> : active === 'Product Analytics' ? <ProductAnalytics/> : active === 'Schema Explorer' ? <SchemaExplorer/> : active === 'Settings' ? <SettingsPage onDatabaseChanged={refreshHealth} onReview={() => setActive('Schema Explorer')}/> : <Empty title={active} description="This workspace is intentionally reserved for a later VEYRA phase." icon={<Activity/>}/>}</Suspense>
      </WorkspaceBoundary>
    </div>
  </div>
}

function Empty({title, description, icon}: {title: string; description: string; icon: React.ReactNode}) {
  return <main className="grid min-h-[calc(100vh-4rem)] place-items-center p-8"><div className="max-w-md text-center"><div className="mx-auto mb-4 grid h-12 w-12 place-items-center rounded-xl border border-white/10 bg-white/[0.035] text-accent">{icon}</div><h1 className="text-xl font-semibold">{title}</h1><p className="mt-2 text-sm leading-6 text-slate-400">{description}</p></div></main>
}

