import { useCallback, useEffect, useState } from 'react'
import { AppliedFilters } from '../components/AppliedFilters'
import { MetricProblem } from '../components/MetricProblem'
import { ResultTable } from '../components/ResultTable'

interface Growth { start:string; end:string; summary: Record<string,number|null>; channels: Record<string,unknown>[]; monthly_revenue:Record<string,unknown>[]; definition:string }
interface Prediction { definition:string; users:number; train_users:number; test_users:number; models: {model:string;training_cv_roc_auc:number;roc_auc:number;pr_auc:number;precision:number;recall:number;confusion_matrix:number[][];importance:Record<string,number>}[]; segments:{cluster:number;users:number}[] }
export function Overview() {
  const [growth,setGrowth]=useState<Growth|null>(null)
  const [prediction,setPrediction]=useState<Prediction|null>(null)
  const [error,setError]=useState('')
  const [range,setRange]=useState({start:'',end:''})
  const [busy,setBusy]=useState(false)
  const load=useCallback(async (start='',end='')=>{
    if(start&&end&&start>end){setError('Choose a start date on or before the end date.');return}
    setError('')
    try {
      const params=new URLSearchParams(Object.entries({start,end}).filter(([,value])=>value))
      const response=await fetch(`/api/metrics/growth?${params}`);const body=await response.json()
      if(!response.ok)throw new Error(typeof body.detail==='string'?body.detail:'Choose valid dates.')
      setGrowth(body);setRange({start:body.start,end:body.end})
    } catch(cause){setError(cause instanceof Error ? cause.message : String(cause))}
  },[])
  useEffect(()=>{void load()},[load])
  async function train() {
    setBusy(true);setError('')
    try {const response=await fetch('/api/prediction',{method:'POST'});const body=await response.json();if(!response.ok)throw new Error(body.detail);setPrediction(body)}catch(cause){setError(cause instanceof Error ? cause.message : String(cause))}finally{setBusy(false)}
  }
  return <main className="mx-auto max-w-6xl px-6 py-10"><h1 className="text-3xl font-semibold">Product overview</h1><p className="mt-3 text-sm text-slate-400">{growth?`Growth summary · ${growth.start} to ${growth.end}`:'Growth summary'}</p><form className="mt-4 flex flex-wrap items-end gap-3" onSubmit={event=>{event.preventDefault();void load(range.start,range.end)}}>{(['start','end'] as const).map(key=><label key={key} className="text-xs text-slate-400">{key==='start'?'From':'To'}<input type="date" value={range[key]} onChange={event=>setRange({...range,[key]:event.target.value})} className="mt-1 block rounded-lg border border-white/10 bg-panel px-3 py-2 text-sm text-slate-200 [color-scheme:dark]"/></label>)}<button className="rounded-lg bg-accent px-4 py-2 text-sm font-semibold text-ink">Apply</button></form><AppliedFilters/>{error&&<MetricProblem message={error}/>}{growth&&<><div className="mt-6 grid gap-3 sm:grid-cols-3">{Object.entries(growth.summary).map(([key,value])=><div key={key} className="rounded-xl border border-white/10 bg-panel p-4"><div className="text-xs capitalize text-slate-400">{key.replaceAll('_',' ')}</div><div className="mt-2 text-2xl">{value==null?'—':new Intl.NumberFormat(undefined,{maximumFractionDigits:2}).format(value)}</div></div>)}</div><p className="mt-4 text-xs leading-5 text-slate-400">{growth.definition}</p>{growth.channels.length>0&&<section className="mt-6 rounded-xl bg-panel p-5"><h2 className="mb-3">Acquisition channel revenue</h2><ResultTable columns={['channel','users','revenue']} rows={growth.channels}/></section>}<section className="mt-5 rounded-xl bg-panel p-5"><h2 className="mb-3">Monthly revenue</h2><ResultTable columns={['month','revenue','growth_rate']} rows={growth.monthly_revenue.map(row=>({...row,growth_rate:typeof row.growth_rate==='number'?`${(row.growth_rate*100).toFixed(1)}%`:null}))}/></section></>}
    <section className="mt-6 rounded-xl border border-white/10 bg-panel p-5"><h2 className="font-medium">Predictive analytics</h2><p className="mt-2 text-xs text-slate-400">Historical churn holdout evaluation and engagement clustering. Runs locally on demand.</p><button disabled={busy} onClick={()=>void train()} className="mt-4 rounded bg-accent px-4 py-2 text-ink disabled:opacity-40">{busy?'Training…':'Evaluate churn models'}</button>{prediction&&<><p className="mt-4 text-xs leading-5 text-slate-400">{prediction.definition}</p><p className="mt-2 text-xs text-slate-400">{prediction.users} users · {prediction.train_users} train · {prediction.test_users} holdout</p>{prediction.models.map(model=><div key={model.model} className="mt-4 rounded bg-ink p-4"><h3>{model.model.replaceAll('_',' ')}</h3><p className="mt-2 text-sm text-slate-400">Training CV AUC {model.training_cv_roc_auc.toFixed(3)} · Holdout ROC-AUC {model.roc_auc.toFixed(3)} · PR-AUC {model.pr_auc.toFixed(3)} · Precision {model.precision.toFixed(3)} · Recall {model.recall.toFixed(3)}</p><p className="mt-2 text-xs text-slate-400">Confusion matrix [TN, FP; FN, TP]: {JSON.stringify(model.confusion_matrix)}</p><p className="mt-2 text-xs text-slate-400">{model.model==='logistic_regression'?'Standardized coefficients':'Feature importance'}: {Object.entries(model.importance).map(([key,value])=>`${key} ${value.toFixed(3)}`).join(' · ')}</p></div>)}<p className="mt-4 text-sm text-slate-400">K-means segments: {prediction.segments.map(s=>`cluster ${s.cluster}: ${s.users} users`).join(' · ')}</p></>}</section>
  </main>
}
