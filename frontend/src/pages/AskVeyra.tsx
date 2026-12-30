import { useCallback, useEffect, useRef, useState } from 'react'
import { ArrowUp, Bookmark, Check, Code2, Copy, CornerDownRight, Sparkles } from 'lucide-react'
import { api } from '../services/api'
import type { Clarification, Conversation, QueryResult, SchemaTable } from '../types/api'
import { Answer } from '../components/Answer'
import { GettingStarted } from '../components/GettingStarted'
import { Readings, TeachWord } from '../components/Vocabulary'
import { recentQuestions, rememberQuestion } from '../services/onboarding'

const PAGES: Record<string, string> = { 'product-analytics': 'Product Analytics', investigations: 'Investigations', 'experimentation-lab': 'Experimentation Lab' }
const chip = 'rounded-full border border-white/10 px-3 py-1.5 text-left text-xs text-slate-300 hover:border-accent/40 hover:text-slate-100'

export function AskVeyra({ database, onNavigate }: { database: string; onNavigate: (page: string) => void }) {
  const [tables, setTables] = useState<SchemaTable[]>([])
  const [examples, setExamples] = useState<string[]>([])
  const [recent, setRecent] = useState<string[]>([])
  useEffect(() => {
    let current = true
    setRecent(recentQuestions(database))
    api.starters().then(found => { if (current) setExamples(found.questions) }).catch(() => { /* Examples are optional. */ })
    api.schema().then(schema => { if (current) setTables(schema.tables) }).catch(() => { /* The schema explorer provides a retryable error view. */ })
    return () => { current = false }
  }, [database])
  // Kept for this browser tab only, so visiting another page does not lose it.
  const [question, setQuestion] = useState(() => sessionStorage.getItem('veyra-question') ?? '')
  useEffect(() => { sessionStorage.setItem('veyra-question', question) }, [question])
  const [result, setResult] = useState<QueryResult | null>(null)
  const [clarification, setClarification] = useState<Clarification | null>(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')
  const [allRows, setAllRows] = useState(false)
  // What the last answer was about. A follow-up changes it; the question box above starts anew.
  const [conversation, setConversation] = useState<Conversation | null>(null)
  const [asked, setAsked] = useState<{ base: Conversation | null; trail: string[] }>({ base: null, trail: [] })
  const busy = useRef(false)
  const box = useRef<HTMLTextAreaElement>(null)
  // Readings someone said were right, so that the same question does not ask twice.
  const [agreed, setAgreed] = useState<string[]>([])

  const submit = useCallback(async (value: string, everything = false, base: Conversation | null = null, trail: string[] = []) => {
    const clean = value.trim(); if (clean.length < 3 || busy.current) return
    if (clean.length > 1000) { setError('Keep questions within 1,000 characters. Start with one measure and a clear filter.'); return }
    busy.current = true
    if (!base) setQuestion(clean)
    setAsked({ base, trail }); setLoading(true); setError(''); setResult(null); setClarification(null); setAllRows(everything)
    try {
      const response = await api.ask(clean, !everything, base)
      setConversation(response.conversation)
      if ('status' in response) setClarification(response)
      else {
        setResult(response); if (!response.continued) setRecent(rememberQuestion(database, clean))
        setAsked({ base, trail: response.continued ? [...trail, clean] : [clean] })
      }
    } catch (cause) { setError(cause instanceof Error ? cause.message : 'Unable to reach VEYRA') }
    finally { busy.current = false; setLoading(false) }
  }, [database])

  const pick = useCallback((value: string) => submit(value), [submit])
  const startFresh = () => { setConversation(null); setResult(null); setClarification(null); setQuestion(''); setAsked({ base: null, trail: [] }) }
  const idle = !result && !clarification && !loading && !error
  const doubtful = result?.reading && result.reading.doubts.length > 0 && !agreed.includes(readingKey(result)) ? result.reading : null
  // A follow-up that was misread is asked again from the answer before it.
  const rewording = Boolean(doubtful && result?.continued)
  const page = clarification?.page ? PAGES[clarification.page] : undefined
  return <main className="mx-auto max-w-6xl px-6 py-10 lg:px-10">
    <section className="mb-6 max-w-3xl"><div className="mb-3 flex items-center gap-2 text-xs font-semibold uppercase tracking-[0.18em] text-accent"><Sparkles size={14}/> Ask Veyra</div>
      <h1 className="text-3xl font-semibold tracking-tight text-slate-50">What would you like to know?</h1>
      <p className="mt-3 text-sm leading-6 text-slate-400">Ask in your own words. Veyra shows how it read your question, and asks when something is unclear instead of guessing.</p>
    </section>
    <section className="rounded-2xl border border-white/10 bg-panel/90 p-3 shadow-2xl shadow-black/20">
      <textarea ref={box} aria-label="Question" maxLength={1000} rows={2} className="w-full resize-y rounded-lg bg-transparent px-3 py-3 text-[15px] leading-6 text-slate-100 outline-none placeholder:text-slate-400 focus-visible:ring-2 focus-visible:ring-accent" placeholder={examples[0] ? `For example: ${examples[0]}` : 'How many, how much, by what, and when?'} value={question} onChange={event => setQuestion(event.target.value)} onKeyDown={event => { if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing) { event.preventDefault(); void submit(question) } }}/>
      <div className="flex items-center justify-between border-t border-white/[0.07] px-2 pt-3"><span className="text-xs text-slate-400">Enter to ask, Shift + Enter for a new line</span><button onClick={() => void submit(question)} disabled={loading || question.trim().length < 3} className="inline-flex items-center gap-2 rounded-lg bg-accent px-4 py-2 text-sm font-semibold text-ink transition-colors hover:bg-[#a8baff] disabled:cursor-not-allowed disabled:opacity-40">{loading ? <span className="h-4 w-4 animate-spin rounded-full border-2 border-ink/30 border-t-ink"/> : <ArrowUp size={16}/>} {loading ? 'Working' : 'Ask'}</button></div>
    </section>
    {idle && <><Chips title="Try one of these" items={examples} onPick={pick}/><Chips title="Asked recently" items={recent} onPick={pick}/><div className="mt-8"><GettingStarted onNavigate={onNavigate}/></div></>}
    {error && <div role="alert" className="mt-6 rounded-xl border border-red-400/20 bg-red-400/[0.06] p-4 text-sm text-red-200">{error}</div>}
    {clarification && <div role="status" className="mt-6 rounded-xl border border-amber-400/20 bg-amber-400/[0.05] p-5"><h2 className="font-medium text-amber-200">{page ? 'Another page answers this' : 'Veyra needs a little more'}</h2><p className="mt-2 text-sm leading-6 text-slate-300">{clarification.message}</p>{page && <button onClick={() => onNavigate(page)} className="mt-4 rounded-lg bg-accent px-4 py-2 text-sm font-semibold text-ink">Open {page}</button>}<Readings items={clarification.interpretations}/>{clarification.unknown_words.length > 0 && tables.length > 0 && <TeachWord key={clarification.question + clarification.unknown_words.join()} words={clarification.unknown_words} tables={tables} onSaved={() => void submit(clarification.question, allRows, asked.base, asked.trail)}/>}<Chips title="Questions Veyra can answer" items={clarification.suggestions} onPick={value => submit(value, allRows, asked.base, asked.trail)}/></div>}
    {result && doubtful && <CheckReading reading={doubtful} question={result.question} trail={asked.trail} onAgree={() => { setAgreed(list => [...list, readingKey(result)]); setTimeout(() => document.getElementById('answer')?.focus()) }} onReword={() => { if (result.continued) document.getElementById('follow-up')?.focus(); else box.current?.focus() }}/>}
    {result && !doubtful && <Result key={result.question + String(allRows)} result={result} allRows={allRows} onRows={everything => void submit(result.question, everything, asked.base, asked.trail.slice(0, -1))} trail={asked.trail}/>}
    {(result || clarification) && !loading && conversation && (!doubtful || rewording) && <FollowUp key={`follow-up ${asked.trail.length} ${Boolean(clarification)} ${rewording}`} busy={loading} initial={rewording ? asked.trail.at(-1) : ''} onAsk={value => rewording ? submit(value, allRows, asked.base, asked.trail.slice(0, -1)) : submit(value, allRows, conversation, asked.trail)} onFresh={startFresh}/>}
  </main>
}

function Chips({ title, items, onPick }: { title: string; items: string[]; onPick: (question: string) => Promise<void> }) {
  if (items.length === 0) return null
  return <div className="mt-5"><p className="text-xs text-slate-400">{title}</p><div className="mt-2 flex flex-wrap gap-2">{items.map(item => <button className={chip} onClick={() => void onPick(item)} key={item}>{item}</button>)}</div></div>
}

function FollowUp({ busy, initial = '', onAsk, onFresh }: { busy: boolean; initial?: string; onAsk: (question: string) => Promise<void>; onFresh: () => void }) {
  const [text, setText] = useState(initial)
  return <form className="mt-4 flex flex-wrap items-center gap-3 rounded-2xl border border-white/10 bg-panel p-3" onSubmit={event => { event.preventDefault(); if (text.trim().length > 2 && !busy) void onAsk(text) }}>
    <CornerDownRight size={16} className="ml-2 shrink-0 text-accent"/>
    <input id="follow-up" aria-label="Follow-up question" maxLength={1000} placeholder="Change this answer: by month, only one region, compared with last year" className="min-w-0 flex-1 basis-56 rounded-lg bg-transparent px-2 py-2 text-sm text-slate-100 outline-none placeholder:text-slate-400 focus-visible:ring-2 focus-visible:ring-accent" value={text} onChange={event => setText(event.target.value)}/>
    <button type="submit" disabled={busy || text.trim().length < 3} className="rounded-lg bg-accent px-4 py-2 text-sm font-semibold text-ink disabled:opacity-40">Follow up</button><button type="button" className="px-2 text-xs text-slate-300 underline" onClick={onFresh}>Start fresh</button>
  </form>
}

const readingKey = (result: QueryResult) => `${result.question}\n${result.reading?.text ?? ''}`

/** Shown before the figure when part of the question left no trace in the query. */
function CheckReading({ reading, question, trail, onAgree, onReword }: { reading: { text: string; doubts: string[] }; question: string; trail: string[]; onAgree: () => void; onReword: () => void }) {
  return <section role="status" aria-label="Check how this was read" className="mt-6 rounded-2xl border border-amber-400/20 bg-amber-400/[0.05] p-6">
    <h2 className="font-medium text-amber-200">Check how this was read</h2>
    <p className="mt-2 break-words text-sm text-slate-300">{question}</p>
    {trail.length > 1 && <p className="mt-1 text-xs leading-5 text-slate-400">Builds on: {trail.slice(0, -1).join(' → ')}</p>}
    <p className="mt-4 text-xs text-slate-400">Veyra read it as</p>
    <p className="mt-1 text-[15px] leading-7 text-slate-100">{reading.text}</p>
    <ul className="mt-3 list-disc space-y-1 pl-5 text-sm leading-6 text-amber-100">{reading.doubts.map(line => <li key={line}>{line}</li>)}</ul>
    <div className="mt-5 flex flex-wrap items-center gap-3"><button onClick={onAgree} className="rounded-lg bg-accent px-4 py-2 text-sm font-semibold text-ink">That is right, show the answer</button><button onClick={onReword} className="rounded-lg border border-white/15 px-4 py-2 text-sm text-slate-200 hover:bg-white/[0.04]">Reword it</button></div>
  </section>
}

function Result({ result, allRows, onRows, trail }: { result: QueryResult; allRows: boolean; onRows: (everything: boolean) => void; trail: string[] }) {
  const [saved, setSaved] = useState('')
  const [copied, setCopied] = useState('')
  async function save() {
    try { await api.saveQuestion(result.question); setSaved('Saved') }
    catch (cause) { setSaved(cause instanceof Error ? cause.message : 'Could not save') }
  }
  async function copy() {
    try { await navigator.clipboard.writeText(result.sql); setCopied('Copied') }
    catch { setCopied('Select the text to copy it') }
  }
  const { metadata, plan } = result
  return <section id="answer" tabIndex={-1} aria-label="Answer" className="mt-6 space-y-4 outline-none">
    <div className="rounded-2xl border border-white/10 bg-panel p-6">
      <div className="mb-5 flex flex-wrap items-start justify-between gap-3"><h2 className="min-w-0 break-words text-sm text-slate-300">{result.question}</h2><div className="flex items-center gap-3">{saved && <span role="status" className="text-xs text-slate-300">{saved}</span>}{saved !== 'Saved' && !result.continued && <button onClick={() => void save()} className="inline-flex items-center gap-2 rounded-lg border border-white/10 px-3 py-1.5 text-xs text-slate-300 hover:bg-white/[0.04]"><Bookmark size={14}/> Save</button>}</div></div>
      {trail.length > 1 && <p className="-mt-3 mb-4 text-xs leading-5 text-slate-400">Builds on: {trail.slice(0, -1).join(' → ')}</p>}
      {result.reading ? <p className="mb-4 text-sm leading-6 text-slate-300"><span className="text-slate-400">Read as: </span>{result.reading.text}</p> : <p className="mb-4 text-xs text-amber-200">Veyra could not restate how it read this question. Check the query below.</p>}
      {result.answer && plan.analysis != null && <p className="mb-5 text-[15px] leading-7 text-slate-100">{result.answer}</p>}
      <Answer result={result}/>
      {metadata.truncated && <p className="mt-3 text-xs text-amber-200">Only the first {metadata.row_count.toLocaleString()} rows are shown, and the CSV holds only these.</p>}
      {metadata.source === 'ollama' && <p className="mt-3 text-xs text-amber-200">The AI model wrote this query. It is read-only, but Veyra could not check it against every part of your question.</p>}
      <div className="mt-4 border-t border-white/[0.07] pt-3">{result.definitions.length > 0 && <dl className="mt-2 space-y-1 text-xs leading-5">{result.definitions.map(item => <div key={item.id}><dt className="inline text-slate-200">{item.name}: </dt><dd className="inline text-slate-400">{item.description}</dd></div>)}</dl>}<Readings items={result.interpretations}/><p className="mt-2 text-xs leading-5 text-slate-400">{result.explanation}</p>
        {(result.filters_applied.length > 0 || allRows) && <p className="mt-2 text-xs leading-5 text-slate-300">{allRows ? 'Your saved filters are off for this answer.' : `Filtered like your dashboards: ${result.filters_applied.join(' · ')}.`}<button onClick={() => onRows(!allRows)} className="ml-2 text-accent underline">{allRows ? 'Use my filters' : 'Use all rows'}</button></p>}</div>
    </div>
    <details className="rounded-2xl border border-white/10 bg-panel p-5 text-xs text-slate-300"><summary className="cursor-pointer"><Code2 size={14} className="mr-2 inline"/>How this was worked out</summary>
      <p className="mt-3 leading-5 text-slate-400">Used {plan.relevant_tables.join(', ') || 'your data'} · {metadata.row_count} rows · {metadata.duration_ms} ms · {metadata.source}{metadata.correction_attempts > 0 && ` · corrected ${metadata.correction_attempts}×`}. The query can only read data. Check filters and dates before acting on the result.</p>
      <button aria-label="Copy SQL" className="mt-3 inline-flex items-center gap-2 text-xs text-slate-300" onClick={() => void copy()}>{copied === 'Copied' ? <Check size={15}/> : <Copy size={15}/>} {copied || 'Copy SQL'}</button>
      <pre tabIndex={0} aria-label="Generated SQL" className="mt-2 max-h-72 overflow-auto whitespace-pre-wrap break-words rounded-xl bg-ink p-4 font-mono"><code>{result.sql}</code></pre>
      {(plan.composition ?? plan.analysis) != null && <details className="mt-3"><summary className="cursor-pointer text-slate-400">Structured query plan</summary><pre tabIndex={0} aria-label="Query plan" className="mt-3 max-h-80 overflow-auto whitespace-pre-wrap">{JSON.stringify(plan.composition ?? plan.analysis, null, 2)}</pre></details>}
    </details>
  </section>
}
