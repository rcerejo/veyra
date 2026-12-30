import { useEffect, useState } from 'react'
import { Trash2 } from 'lucide-react'
import { api } from '../services/api'
import type { Clarification, QueryResult, SavedQuestion } from '../types/api'
import { Answer } from '../components/Answer'

export function Saved({ onNavigate }: { onNavigate: (page: string) => void }) {
  const [questions, setQuestions] = useState<SavedQuestion[] | null>(null)
  const [error, setError] = useState('')
  useEffect(() => { api.savedQuestions().then(result => setQuestions(result.questions)).catch(cause => setError(cause instanceof Error ? cause.message : 'Unable to load saved questions')) }, [])
  async function remove(item: SavedQuestion) {
    try { setQuestions((await api.removeQuestion(item.id)).questions); setError('') }
    catch (cause) { setError(cause instanceof Error ? cause.message : 'Unable to remove the question') }
  }
  return <main className="mx-auto max-w-7xl px-6 py-10 lg:px-10">
    <h1 className="text-3xl font-semibold tracking-tight">Saved questions</h1>
    <p className="mt-3 max-w-2xl text-sm leading-6 text-slate-400">Your own dashboard for the connected database. Each question is asked again when you open this page, so the numbers follow your data.</p>
    {error && <p role="alert" className="mt-5 text-sm text-red-200">{error}</p>}
    {!questions && !error && <p role="status" className="mt-6 text-sm text-slate-400">Loading saved questions…</p>}
    {questions?.length === 0 && <div className="mt-8 rounded-2xl border border-white/10 bg-panel p-6 text-sm text-slate-400">Nothing saved yet. Ask a question, then choose Save on its answer.<button onClick={() => onNavigate('Ask Veyra')} className="ml-3 rounded-lg bg-accent px-3 py-2 text-xs font-semibold text-ink">Ask a question</button></div>}
    <div className="mt-8 grid gap-4 lg:grid-cols-2">{questions?.map(item => <Card key={item.id} item={item} onRemove={() => void remove(item)} onOpen={() => { sessionStorage.setItem('veyra-question', item.question); onNavigate('Ask Veyra') }}/>)}</div>
  </main>
}

function Card({ item, onRemove, onOpen }: { item: SavedQuestion; onRemove: () => void; onOpen: () => void }) {
  const [answer, setAnswer] = useState<QueryResult | Clarification | null>(null)
  const [error, setError] = useState('')
  useEffect(() => {
    let current = true
    api.ask(item.question).then(result => { if (current) setAnswer(result) }).catch(cause => { if (current) setError(cause instanceof Error ? cause.message : 'Unable to answer') })
    return () => { current = false }
  }, [item.question])
  return <section className="min-w-0 rounded-2xl border border-white/10 bg-panel p-5">
    <div className="mb-4 flex items-start justify-between gap-3"><h2 className="text-sm font-medium text-slate-200">{item.title}</h2><div className="flex shrink-0 gap-2"><button onClick={onOpen} aria-label={`Open ${item.title}`} className="text-xs text-accent">Open</button><button onClick={onRemove} aria-label={`Remove ${item.title}`} className="text-slate-400 hover:text-red-200"><Trash2 size={15}/></button></div></div>
    {error && <p role="alert" className="text-sm text-red-200">{error}</p>}
    {!answer && !error && <p className="text-sm text-slate-400">Working…</p>}
    {answer && 'status' in answer && <p className="text-sm text-amber-200">{answer.message}</p>}
    {answer && !('status' in answer) && <><Answer result={answer} compact/>{answer.definitions.length > 0 && answer.answer && <p className="mt-3 text-xs leading-5 text-slate-300">{answer.answer}</p>}{answer.filters_applied.length > 0 && <p className="mt-3 text-xs text-slate-400">Filtered: {answer.filters_applied.join(' · ')}</p>}</>}
  </section>
}
