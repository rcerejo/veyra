import { useMemo } from 'react'
import ReactECharts from 'echarts-for-react'
import type { QueryResult } from '../types/api'
import { ResultTable } from './ResultTable'
import { chartFor, format, heading } from '../services/results'

/** The answer itself: a figure for one row of numbers, otherwise a chart and the rows. */
export function Answer({ result, compact = false }: { result: QueryResult; compact?: boolean }) {
  const chart = useMemo(() => chartFor(result), [result])
  const [row] = result.rows
  if (result.rows.length === 1 && result.columns.length <= 3 && result.columns.every(column => row[column] == null || typeof row[column] === 'number')) {
    const [first, ...rest] = result.columns
    return <div><div className={`${compact ? 'text-3xl' : 'text-5xl'} font-semibold tracking-tight text-slate-50`}>{row[first] == null ? 'No data' : format(row[first]) + (first === 'percentage' ? '%' : '')}</div>
      <div className="mt-2 text-sm text-slate-400">{heading(first, result.labels)}</div>
      {rest.length > 0 && <div className="mt-3 flex flex-wrap gap-x-6 gap-y-1 text-xs text-slate-300">{rest.map(column => <span key={column}>{heading(column, result.labels)}: {format(row[column])}</span>)}</div>}</div>
  }
  return <>{chart && <div role="img" aria-label={`Chart of ${result.question}. The same numbers are in the table.`}><ReactECharts option={chart} style={{ height: compact ? 210 : 290 }}/></div>}
    {(!compact || !chart) && <div className={chart ? 'mt-4' : ''}><ResultTable columns={result.columns} rows={compact ? result.rows.slice(0, 5) : result.rows} labels={result.labels}/></div>}</>
}
