import { useEffect, useState } from 'react'
import { api } from '../services/api'

/** Says which rows a dashboard leaves out, so filtered numbers are never mistaken for totals. */
export function AppliedFilters() {
  const [filters, setFilters] = useState<string[]>([])
  const [warnings, setWarnings] = useState<string[]>([])
  useEffect(() => { api.dashboardFilters().then(result => { setFilters(result.filters); setWarnings(result.warnings) }).catch(() => { setFilters([]); setWarnings([]) }) }, [])
  return <>{warnings.length > 0 && <p role="status" className="mt-4 rounded-lg border border-amber-400/20 bg-amber-400/[0.05] px-3 py-2 text-xs leading-5 text-amber-200">{warnings.join(' ')} Correct the dates in your data to include those rows.</p>}
  {filters.length > 0 && <p className="mt-4 rounded-lg border border-accent/20 bg-accent/[0.05] px-3 py-2 text-xs leading-5 text-slate-300">Filtered: {filters.join(' · ')}. <a href="#schema-explorer" className="text-accent underline">Change</a></p>}</>
}
