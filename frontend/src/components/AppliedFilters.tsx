import { useEffect, useState } from 'react'
import { api } from '../services/api'

/** Says which rows a dashboard leaves out, so filtered numbers are never mistaken for totals. */
export function AppliedFilters() {
  const [filters, setFilters] = useState<string[]>([])
  useEffect(() => { api.dashboardFilters().then(result => setFilters(result.filters)).catch(() => setFilters([])) }, [])
  if (filters.length === 0) return null
  return <p className="mt-4 rounded-lg border border-accent/20 bg-accent/[0.05] px-3 py-2 text-xs leading-5 text-slate-300">Filtered: {filters.join(' · ')}. <a href="#schema-explorer" className="text-accent underline">Change</a></p>
}
