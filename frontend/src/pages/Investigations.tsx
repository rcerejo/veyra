import { useEffect, useState } from 'react'
import ReactECharts from 'echarts-for-react'
import { EventOptions } from '../components/EventNames'
import { useEventNames } from '../services/eventNames'
import { AppliedFilters } from '../components/AppliedFilters'
import { MetricProblem } from '../components/MetricProblem'
import { api } from '../services/api'

function daysBefore(day: string, count: number) { return new Date(Date.parse(`${day}T00:00:00Z`) - count * 86400000).toISOString().slice(0, 10) }

interface Segment { segment: string; baseline_users: number; current_users: number; within_contribution: number; composition_contribution: number; total_contribution: number; small_sample: boolean }
interface Report { metric:string; explanation: string; baseline_rate: number; current_rate: number; absolute_change: number; baseline_users: number; current_users: number; warnings: string[]; breakdowns: { dimension: string; segments: Segment[] }[] }

export function Investigations() {
  const [dates, setDates] = useState({ baseline_start: '', baseline_end: '', current_start: '', current_end: '' })
  const [event, setEvent] = useState('purchase')
  const eventNames = useEventNames()
  const [metric,setMetric]=useState('conversion')
  const [question,setQuestion]=useState('Why did conversion change?')
  const [report, setReport] = useState<Report | null>(null)
  const [dimension, setDimension] = useState('')
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')
  // Start from the last two weeks that hold data, whatever database is connected.
  useEffect(() => { api.activityMetrics().then(({ data_through: end }) => setDates(current => current.current_end ? current : { baseline_start: daysBefore(end, 13), baseline_end: daysBefore(end, 7), current_start: daysBefore(end, 6), current_end: end })).catch(() => undefined) }, [])
  async function investigate(natural=false) {
    setLoading(true); setError(''); setReport(null)
    try {
      const response = await fetch(natural?'/api/investigations/ask':'/api/investigations', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(natural?{question}:{ ...dates, conversion_event: event, metric }) })
      const body = await response.json()
      if (!response.ok) throw new Error(typeof body.detail === 'string' ? body.detail : 'Use equal-length, ordered, non-overlapping periods')
      setReport(body); setDimension(body.breakdowns[0]?.dimension ?? '')
      if(natural) {
        const p=body.periods
        setDates({baseline_start:p.baseline_start,baseline_end:p.baseline_end,current_start:p.current_start,current_end:p.current_end})
        setMetric(body.metric==='active_user_conversion'?'conversion':body.metric)
      }
    } catch (cause) { setError(cause instanceof Error ? cause.message : String(cause)) }
    finally { setLoading(false) }
  }
  const selected = report?.breakdowns.find(item => item.dimension === dimension)
  const chart = { tooltip: { trigger: 'axis' }, legend: { top: 0, textStyle: { color: '#94a3b8' } }, grid: { left: 120, right: 30, top: 44, bottom: 56 }, xAxis: { type: 'value', splitLine: { lineStyle: { color: '#ffffff14' } }, name: report?.metric === 'active_user_conversion' ? 'percentage points' : 'metric units', nameLocation: 'middle', nameGap: 32, nameTextStyle: { color: '#94a3b8' }, axisLabel: { color: '#94a3b8' } }, yAxis: { type: 'category', data: selected?.segments.map(s => s.segment), axisLabel: { color: '#94a3b8' } }, series: [{ name: 'Within-segment rate', type: 'bar', stack: 'change', data: selected?.segments.map(s => +(s.within_contribution*(report?.metric==='active_user_conversion'?100:1)).toFixed(3)), itemStyle: { color: '#8ea8ff' } }, { name: 'Population composition', type: 'bar', stack: 'change', data: selected?.segments.map(s => +(s.composition_contribution*(report?.metric==='active_user_conversion'?100:1)).toFixed(3)), itemStyle: { color: '#34d399' } }] }
  return <main className="mx-auto max-w-6xl px-6 py-10 lg:px-10"><div className="text-xs uppercase tracking-widest text-accent">Automated investigations</div><h1 className="mt-3 text-3xl font-semibold">What contributed to the metric change?</h1><p className="mt-3 text-sm text-slate-400">Compare equal-length UTC periods. Select conversion, revenue, or active users. Conversion is the share of active users with the selected event.</p><AppliedFilters/><form className="mt-5 flex gap-3" onSubmit={e=>{e.preventDefault();void investigate(true)}}><input aria-label="Investigation question" required minLength={3} maxLength={1000} value={question} onChange={e=>setQuestion(e.target.value)} className="flex-1 rounded border border-white/10 bg-panel p-3" placeholder="Why did revenue change?"/><button disabled={loading} className="rounded bg-accent px-4 text-ink">Ask</button></form><p className="mt-2 text-xs text-slate-400">Without dates, compares the latest seven observed dates with the preceding seven. Include four ISO dates for explicit periods; calendar-relative phrases require exact dates below.</p><form onSubmit={e => { e.preventDefault(); void investigate() }} className="mt-6 flex flex-wrap items-end gap-3">{Object.entries(dates).map(([key,value]) => <label key={key} className="text-xs capitalize text-slate-400">{key.replaceAll('_',' ')}<input required type="date" value={value} onChange={e => setDates({ ...dates, [key]: e.target.value })} className="mt-1 block rounded border border-white/10 bg-panel p-2"/></label>)}<label className="text-xs text-slate-400">Metric<select value={metric} onChange={e=>setMetric(e.target.value)} className="mt-1 block rounded border border-white/10 bg-panel p-2"><option value="conversion">Conversion</option><option value="revenue">Revenue</option><option value="active_users">Active users</option></select></label><label className="text-xs text-slate-400">Conversion event<EventOptions id="investigation-events" names={eventNames}/><input required list="investigation-events" value={event} onChange={e => setEvent(e.target.value)} className="mt-1 block rounded border border-white/10 bg-panel p-2"/></label><button disabled={loading} className="rounded bg-accent px-4 py-2 text-ink">{loading ? 'Investigating…' : 'Investigate'}</button></form>{error && <MetricProblem message={error} className="mt-5 text-amber-200"/>}{report && <><section className="mt-6 rounded-xl border border-white/10 bg-panel p-5"><h2 className="font-medium">Evidence summary</h2><p className="mt-3 text-sm leading-6 text-slate-300">{report.explanation}</p><p className="mt-2 text-xs text-slate-400">Baseline: {report.baseline_users} active users · Current: {report.current_users} active users</p></section><label className="mt-5 block text-sm text-slate-400">Segment by<select value={dimension} onChange={e => setDimension(e.target.value)} className="ml-3 rounded bg-panel p-2">{report.breakdowns.map(item => <option key={item.dimension}>{item.dimension}</option>)}</select></label>{selected && <section className="mt-4 rounded-xl border border-white/10 bg-panel p-5"><ReactECharts option={chart} style={{ height: Math.max(300,selected.segments.length*35) }}/><div className="overflow-auto"><table className="w-full text-left text-xs"><thead><tr>{['Segment','Before users','After users','Within contribution','Population contribution','Total contribution'].map(h => <th key={h} className="p-2 text-slate-400">{h}</th>)}</tr></thead><tbody>{selected.segments.map(s => <tr key={s.segment} className="border-t border-white/5"><td className="p-2">{s.segment}{s.small_sample && ' · small sample'}</td><td className="p-2">{s.baseline_users}</td><td className="p-2">{s.current_users}</td>{[s.within_contribution,s.composition_contribution,s.total_contribution].map((v,i) => <td key={i} className="p-2">{(v*(report.metric==='active_user_conversion'?100:1)).toFixed(3)}</td>)}</tr>)}</tbody></table></div></section>}<ul className="mt-5 space-y-2 text-xs leading-5 text-slate-400">{report.warnings.map(w => <li key={w}>{w}</li>)}</ul></>}</main>
}
